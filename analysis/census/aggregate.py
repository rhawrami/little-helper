"""Build identity-free project-month tables from the frozen Little Helper census."""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone, timedelta
import json
from pathlib import Path
import re
import tempfile

import boto3
from botocore.config import Config
import polars as pl
import yaml

from git_measurements import aliases, assisted_trailers, submodule_only_ids
from little_helper import config, freeze, objects, paths
from little_helper.classify import ai_markers, bots
from little_helper.normalize import partition_path

START = date(2016, 1, 1)
BASELINE = date(2019, 1, 1)
CHANGES = date(2022, 12, 1)
# The latest year and the one before it, counted back from the study freeze.
# Comparisons use whole months; a mid-month freeze only extends the charts.
_UNTIL = freeze.study_freeze().at.date().replace(day=1)
RECENT = _UNTIL.replace(year=_UNTIL.year - 1)
PREVIOUS = _UNTIL.replace(year=_UNTIL.year - 2)


def period_label(start, end):
    """Months from `start` up to, not including, `end`: "Dec 2022–Nov 2024"."""
    return f"{start:%b %Y}–{end - timedelta(days=1):%b %Y}"


PR_START = datetime(2016, 1, 1, tzinfo=timezone.utc)

LAYERS = {
    "kernel_os": "Operating systems", "toolchain": "Toolchains & developer tools",
    "runtime": "Language runtimes", "core_libs": "Core libraries",
    "security_net": "Networking & security", "servers_infra": "Servers & infrastructure",
    "data_stores": "Data stores", "scientific": "Scientific computing",
    "media_graphics": "Media & graphics", "app_frameworks": "Application frameworks",
    "ml": "Machine learning",
}
STACK = {
    "Operating systems": "Platform & runtime", "Language runtimes": "Platform & runtime",
    "Toolchains & developer tools": "Developer tooling", "Core libraries": "Libraries & frameworks",
    "Scientific computing": "Libraries & frameworks", "Media & graphics": "Libraries & frameworks",
    "Machine learning": "Libraries & frameworks", "Application frameworks": "Libraries & frameworks",
    "Servers & infrastructure": "Network & services", "Networking & security": "Network & services",
    "Data stores": "Network & services",
}
DESCRIPTION_RULES = {
    "Operating systems": r"\b(operating system kernel|kernel source|system and service manager|device drivers?)\b",
    "Toolchains & developer tools": r"\b(build system|static analy[sz]er|lint(er|ing)|code formatter|debugger|test runner|package manager|compiler toolchain)\b",
    "Language runtimes": r"\b(language runtime|bytecode interpreter|javascript engine|language interpreter)\b",
    "Core libraries": r"\b(compression library|standard library|serialization library|regular expression library|utility library|parsing library)\b",
    "Networking & security": r"\b(http client|dns resolver|cryptography|encryption library|ssh client|tls library|network protocol stack)\b",
    "Servers & infrastructure": r"\b(web server|reverse proxy|container runtime|container orchestration|load balancer|monitoring system|message broker)\b",
    "Data stores": r"\b(database engine|database server|key-value store|relational database|in-memory data store)\b",
    "Scientific computing": r"\b(scientific computing|numerical computing|numerical analysis|linear algebra|statistical computing|dataframes?)\b",
    "Media & graphics": r"\b(media player|image processing|graphics library|video encoder|font rendering|audio processing|data visualization)\b",
    "Application frameworks": r"\b(web framework|application framework|user interface library|ui component library|web application framework)\b",
    "Machine learning": r"\b(machine learning|deep learning|neural network framework)\b",
}
REGISTRIES = {
    "npmjs.org": "npm", "pypi.org": "PyPI", "crates.io": "Cargo", "proxy.golang.org": "Go",
    "repo1.maven.org": "Maven", "maven.org": "Maven", "rubygems.org": "RubyGems",
    "packagist.org": "Packagist", "nuget.org": "NuGet", "hex.pm": "Hex",
}
RELEASE_NAMES = {
    "linux": r"^v\d+\.\d+$",
    "curl": r"^curl-\d+_\d+_\d+$",
    "numpy": r"^v\d+\.\d+\.\d+$",
    "zlib": r"^v?\d+\.\d+\.\d+(?:\.\d+)?$",
}
METRICS = (
    "commits", "bot_commits", "first_parent_events", "new_contributors", "established_contributors",
    "new_contributor_commits", "established_contributor_commits", "unidentified_commits",
    "retention_eligible", "retained_by_6mo", "assisted_any", "assisted_ai", "visible_ai",
    "files_source", "files_test", "files_docs", "files_build_ci", "files_excluded", "lines_changed",
    "prs_opened", "prs_merged", "prs_mature_7d", "prs_mature_30d", "prs_response_7d",
    "prs_merged_30d", "prs_closed_30d", "prs_marked", "prs_marked_mature_30d", "prs_marked_merged_30d",
    "issues_opened", "release_tags", "submodule_updates",
)
PR_FIELDS = {key for key in METRICS if key.startswith("prs_")}
GIT_FIELDS = set(METRICS) - PR_FIELDS - {"release_tags", "issues_opened", "submodule_updates"}
TABLES = (
    "commits", "commit_files", "trailers", "ai_markers", "change_proposals", "cp_reviews",
    "cp_comments", "gh_ai_markers", "issues", "refs", "trees",
)


def add_set_options(parser):
    parser.add_argument("--set", default="census", dest="project_set", help="named project set (default: census)")
    parser.add_argument("--github-ready", type=Path, metavar="JSON",
                        help="treat projects not listed under github_ready as having no GitHub data yet")


def projects_for(args) -> dict[str, config.Project]:
    """The selected projects in set order. Unfinished GitHub crawls count as missing, never as zero."""
    index = config.load_projects()
    chosen = {pid: index[pid] for pid in (args.projects or config.set_members(args.project_set))}
    if args.github_ready:
        ready = set(json.loads(args.github_ready.read_text())["github_ready"])
        for pid, project in chosen.items():
            if pid not in ready:
                project.collect = {**project.collect, "github_prs": False, "github_issues": False}
    return chosen


def month(column: str) -> pl.Expr:
    return pl.col(column).dt.truncate("1mo").cast(pl.Date)


def months_between(start: date, end: date):
    while start < end:
        yield start
        start = date(start.year + (start.month == 12), start.month % 12 + 1, 1)


def write_atomic(data: pl.DataFrame, path: Path):
    tmp = path.with_suffix(".tmp")
    data.write_parquet(tmp, compression="zstd")
    tmp.replace(path)


class Census:
    """Read canonical objects into temporary files. Keep only aggregate results."""

    def __init__(self, workers: int, tables: tuple[str, ...] = TABLES):
        self.settings = objects.settings()
        if not self.settings:
            raise ValueError("Spaces configuration is required")
        self.client = boto3.Session(profile_name=self.settings.profile).client(
            "s3", endpoint_url=self.settings.endpoint, region_name=self.settings.region,
            config=Config(max_pool_connections=workers + 4, connect_timeout=8, read_timeout=30,
                          retries={"mode": "standard", "total_max_attempts": 7},
                          s3={"addressing_style": "virtual"}),
        )
        self.inventory = {}
        root = objects._root(self.settings)
        for table in tables:
            prefix = f"{root}canonical/{table}/project="
            pages = self.client.get_paginator("list_objects_v2").paginate(Bucket=self.settings.bucket, Prefix=prefix)
            self.inventory[table] = {
                item["Key"][len(prefix):-len("/part-0.parquet")]
                for page in pages for item in page.get("Contents", [])
                if item["Key"].endswith("/part-0.parquet")
            }

    def read(self, pid: str, table: str, columns: list[str], directory: Path,
             predicate: pl.Expr | None = None) -> pl.DataFrame:
        if pid not in self.inventory[table]:
            return pl.DataFrame()
        kept = partition_path(table, pid)
        local = kept if kept.exists() else directory / f"{table}.parquet"
        key = objects.key(kept)
        for attempt in range(0 if kept.exists() else 3):
            try:
                response = self.client.get_object(Bucket=self.settings.bucket, Key=key)
                body = response["Body"]
                with body, local.open("wb") as out:
                    for block in body.iter_chunks(1 << 20):
                        out.write(block)
                if local.stat().st_size != response["ContentLength"]:
                    raise OSError("incomplete download")
                break
            except Exception:
                if attempt == 2:
                    raise
        try:
            scan = pl.scan_parquet(local)
            schema = scan.collect_schema()
            if predicate is not None:
                scan = scan.filter(predicate)
            return scan.select([c if c in schema else pl.lit(None).alias(c) for c in columns]).collect()
        finally:
            if local != kept:
                local.unlink(missing_ok=True)


def type_and_ecosystem(project: config.Project, candidate: dict, curated: dict):
    entry = curated.get(candidate.get("candidate") or project.id, {})
    layer = LAYERS.get(project.raw.get("layer") or entry.get("layer"))
    description = candidate.get("description") or ""
    inferred = [label for label, pattern in DESCRIPTION_RULES.items() if re.search(pattern, description, re.I)]
    genre, source = ((layer, "Curated") if layer else
                     (inferred[0], "Description match") if len(inferred) == 1 else ("Unclassified", "Unclassified"))
    registries = set(re.findall(r"(?:^|;\s*)\w+=(\S+?):", candidate.get("evidence") or ""))
    ecosystems = sorted(REGISTRIES.get(reg, reg) for reg in registries)
    if len(ecosystems) == 1:
        ecosystem = ecosystems[0]
    elif ecosystems:
        ecosystem = "Multiple registries"
    elif re.search(r"(?:^|;\s*)distro_\w+=", candidate.get("evidence") or ""):
        ecosystem = "Distribution evidence only"
    else:
        ecosystem = "Unclassified"
    return genre, source, ecosystem


def identify(commits, mailmap=None):
    """Number each author, joining commits that share an email or a name. Missing emails stay unidentified."""
    pairs = commits.filter(pl.col("email").str.len_bytes() > 0).select("author_name", "email").unique(maintain_order=True)
    ids = pairs.with_columns(pl.Series("identity", aliases(pairs.rows(), mailmap), dtype=pl.Int64))
    return commits.join(ids, on=["author_name", "email"], nulls_equal=True, how="left")


def commit_metrics(read, at: datetime, pid: str, mailmap=None):
    c = read("commits", ["sha", "committer_time", "author_time", "author_name", "author_email", "author_is_bot",
                         "on_default", "first_parent", "is_merge"])
    if c.is_empty():
        raise ValueError("missing canonical commit rows")
    c = (c.with_columns(pl.coalesce("committer_time", "author_time").alias("clock"))
         .filter(pl.col("on_default"), pl.col("clock") < at, pl.col("clock").dt.year() >= 1980)
         .sort("clock").unique("sha", keep="first")
         .with_columns(month("clock").alias("month"),
                       pl.col("author_email").str.strip_chars().str.to_lowercase().alias("email")))
    if pid == "boost":
        updates = submodule_only_ids(read, pid)
        pointers = (c.join(updates, on="sha", how="semi").filter(~pl.col("is_merge"))
                    .group_by("month").len(name="submodule_updates"))
        c = c.join(updates, on="sha", how="anti")
    human = c.filter(~pl.col("is_merge"), ~pl.col("author_is_bot"))
    dated = c.filter(~pl.col("is_merge")).select("sha", "month")
    recent = dated.filter(pl.col("month") >= START)
    first = human["month"].min()
    if first is None:
        first = dated["month"].min()
    base = c.group_by("month").agg(
        (~pl.col("is_merge") & ~pl.col("author_is_bot")).sum().alias("commits"),
        (~pl.col("is_merge") & pl.col("author_is_bot")).sum().alias("bot_commits"),
        (pl.col("first_parent") & ~pl.col("author_is_bot")).sum().alias("first_parent_events"),
    )
    person = (identify(human, mailmap).filter(pl.col("identity").is_not_null())
              .group_by("identity", "month").agg(pl.len().alias("authored"))
              .sort("month")
              .with_columns(pl.col("month").min().over("identity").alias("first_month"),
                            pl.col("month").shift(-1).over("identity", order_by="month").alias("next_month"))
              .with_columns((pl.col("month") == pl.col("first_month")).alias("new"),
                            (pl.col("month").dt.offset_by("7mo") <= at.date()).alias("full_followup")))
    people = person.group_by("month").agg(
        pl.col("new").sum().alias("new_contributors"),
        (~pl.col("new")).sum().alias("established_contributors"),
        pl.col("authored").filter(pl.col("new")).sum().alias("new_contributor_commits"),
        pl.col("authored").filter(~pl.col("new")).sum().alias("established_contributor_commits"),
        (pl.col("new") & pl.col("full_followup")).sum().alias("retention_eligible"),
        (pl.col("new") & pl.col("full_followup") &
         (pl.col("next_month") <= pl.col("month").dt.offset_by("6mo"))).sum().alias("retained_by_6mo"),
    )
    base = base.join(people, on="month", how="left").with_columns(
        (pl.col("commits") - pl.col("new_contributor_commits").fill_null(0) -
         pl.col("established_contributor_commits").fill_null(0)).alias("unidentified_commits"),
    )
    markers = read("ai_markers", ["id", "object"], pl.col("object") == "commit")
    if not markers.is_empty():
        visible = (recent.join(markers.select(pl.col("id").alias("sha")).unique(), on="sha", how="semi")
                   .group_by("month").len(name="visible_ai"))
        base = base.join(visible, on="month", how="left")
    if pid == "boost":
        base = base.join(pointers, on="month", how="full", coalesce=True).fill_null(0)
    return base, recent, first


def assistance_metrics(read, commits, at):
    trailers = assisted_trailers(read, PR_START, at)
    assisted = pl.DataFrame()
    tools = pl.DataFrame()
    if not trailers.is_empty():
        named = trailers.join(commits, on="sha", how="inner").with_columns(
            pl.col("value").map_elements(assistance_tool, return_dtype=pl.String).alias("tool")
        )
        assisted = named.group_by("month").agg(
            pl.col("sha").n_unique().alias("assisted_any"),
            pl.col("sha").filter(pl.col("tool").is_not_null()).n_unique().alias("assisted_ai"),
        )
        tools = (named.filter(pl.col("tool").is_not_null()).group_by("month", "tool")
                 .agg(pl.col("sha").n_unique().alias("commits")))
    return assisted, tools


def file_metrics(read, commits):
    files = read("commit_files", [
        "sha", "path", "repo", "added", "deleted", "is_test", "is_docs", "is_ci", "is_build",
        "is_vendored", "is_generated",
    ])
    file_metrics = pl.DataFrame()
    if not files.is_empty():
        excluded = pl.any_horizontal("is_vendored", "is_generated").fill_null(False)
        docs = pl.col("is_docs").fill_null(False)
        tests = pl.col("is_test").fill_null(False) & ~docs
        build = pl.any_horizontal("is_ci", "is_build").fill_null(False) & ~(docs | tests)
        joined = files.join(commits, on="sha", how="inner").unique(["sha", "path"], keep="any")
        file_metrics = joined.group_by("month").agg(
            (~(excluded | docs | tests | build)).sum().alias("files_source"),
            (~excluded & tests).sum().alias("files_test"),
            (~excluded & docs).sum().alias("files_docs"),
            (~excluded & build).sum().alias("files_build_ci"),
            excluded.sum().alias("files_excluded"),
            (pl.col("added").fill_null(0) + pl.col("deleted").fill_null(0))
            .filter(~excluded).sum().alias("lines_changed"),
        )
    return file_metrics


def assistance_tool(value: str) -> str | None:
    marker = next((m for m in ai_markers.find("message", f"Assisted-by: {value.splitlines()[0]}")
                   if m["marker"] == "trailer_assisted_by"), None)
    return (marker["tool"] or "unspecified") if marker else None


def pr_metrics(read, at: datetime):
    pr = read("change_proposals", ["id", "created_at", "merged_at", "closed_at", "author"])
    if pr.is_empty():
        return []
    pr = pr.with_columns(pl.col("created_at", "merged_at", "closed_at").cast(pl.Datetime("us", "UTC")))
    pr = pr.filter(pl.col("created_at") >= PR_START, pl.col("created_at") < at)
    if pr.is_empty():
        return []
    markers = read("gh_ai_markers", ["id", "object"], pl.col("object").str.starts_with("pr_"))
    marked_ids = markers["id"].unique().to_list() if not markers.is_empty() else []
    pr = pr.with_columns(
        month("created_at").alias("month"),
        (pl.col("created_at") + pl.duration(days=7) < at).alias("mature7"),
        (pl.col("created_at") + pl.duration(days=30) < at).alias("mature30"),
        (pl.col("merged_at") - pl.col("created_at")).alias("merge_lag"),
        (pl.col("closed_at") - pl.col("created_at")).alias("close_lag"),
        pl.col("id").is_in(marked_ids).alias("marked"),
    )
    first_responses = []
    for table, timestamp in (("cp_reviews", "submitted_at"), ("cp_comments", "created_at")):
        predicate = (pl.col(timestamp) >= PR_START) & (pl.col(timestamp) < at)
        if table == "cp_reviews":
            predicate &= (pl.col("state") != "PENDING")
        response = read(table, ["parent_id", timestamp, "author", "author_type"], predicate)
        if response.is_empty():
            continue
        response = (response.filter(pl.col("author_type") == "User", pl.col("author").is_not_null(),
                                    ~pl.col("author").map_elements(lambda x: bots.is_bot_login(x, "User"),
                                                                  return_dtype=pl.Boolean))
                    .join(pr.select(pl.col("id").alias("parent_id"), "created_at",
                                    pl.col("author").alias("opener")), on="parent_id", suffix="_pr")
                    .filter(pl.col("author") != pl.col("opener")))
        opened = "created_at_pr" if timestamp == "created_at" else "created_at"
        response = response.filter((pl.col(timestamp) - pl.col(opened)).is_between(
            pl.duration(days=0), pl.duration(days=7)))
        first_responses.extend(response["parent_id"].unique().to_list())
    merged30 = pl.col("merge_lag").is_between(pl.duration(days=0), pl.duration(days=30)).fill_null(False)
    closed30 = pl.col("close_lag").is_between(pl.duration(days=0), pl.duration(days=30)).fill_null(False) & ~merged30
    cohorts = pr.group_by("month").agg(
        pl.len().alias("prs_opened"), pl.col("mature7").sum().alias("prs_mature_7d"),
        pl.col("mature30").sum().alias("prs_mature_30d"),
        (pl.col("mature7") & pl.col("id").is_in(list(set(first_responses)))).sum().alias("prs_response_7d"),
        (pl.col("mature30") & merged30).sum().alias("prs_merged_30d"),
        (pl.col("mature30") & closed30).sum().alias("prs_closed_30d"),
        pl.col("marked").sum().alias("prs_marked"),
        (pl.col("marked") & pl.col("mature30")).sum().alias("prs_marked_mature_30d"),
        (pl.col("marked") & pl.col("mature30") & merged30).sum().alias("prs_marked_merged_30d"),
    )
    integrated = (pr.filter(pl.col("merged_at") < at).with_columns(month("merged_at").alias("month"))
                  .group_by("month").len(name="prs_merged"))
    return [cohorts, integrated]


def calculate(census, project, at, mailmap=None):
    pid = project.id
    with tempfile.TemporaryDirectory(prefix="lh-census-") as tmp:
        directory = Path(tmp)

        def read(table, columns, predicate=None):
            return census.read(pid, table, columns, directory, predicate)

        base, commits, first = commit_metrics(read, at, pid, mailmap if pid == "linux" else None)
        assisted, tools = assistance_metrics(read, commits, at)
        files = file_metrics(read, commits)
        metrics = [base, assisted, files]
        if project.wants("github_prs"):
            metrics += pr_metrics(read, at)
        if project.wants("github_issues"):
            issue = read("issues", ["created_at"],
                         (pl.col("created_at") >= PR_START) & (pl.col("created_at") < at))
            if not issue.is_empty():
                metrics.append(issue.with_columns(month("created_at").alias("month"))
                               .group_by("month").len(name="issues_opened"))
        if pid in RELEASE_NAMES:
            refs = read("refs", ["ref", "time", "annotated"])
            if not refs.is_empty():
                tags = (refs.filter(pl.col("time") < at, pl.col("annotated"),
                                    pl.col("ref").str.strip_prefix("refs/tags/").str.contains(RELEASE_NAMES[pid]))
                        .with_columns(month("time").alias("month")).group_by("month").len(name="release_tags"))
                metrics.append(tags)

    frames = Counter()
    rows = {}
    for frame in metrics:
        if not frame.is_empty():
            for row in frame.iter_rows(named=True):
                when = row.pop("month")
                if when >= START:
                    rows.setdefault(when.isoformat(), {}).update(row)
    for row in base.filter(pl.col("month").is_between(BASELINE, CHANGES, closed="left")).iter_rows(named=True):
        frames["baseline"] += int(row["commits"] > 0)
        frames["baseline_commits"] += row["commits"]
    safe_rows = {key: {col: val or 0 for col, val in row.items()} for key, row in rows.items()}
    tool_rows = [
        {**row, "month": row["month"].isoformat()} for row in tools.filter(pl.col("month") >= START).to_dicts()
    ] if not tools.is_empty() else []
    return {"first": first.isoformat() if first else None, "baseline_months": frames["baseline"],
            "baseline_commits": frames["baseline_commits"], "months": safe_rows, "tools": tool_rows}


def checkpoint(census, project, at, directory, mailmap=None):
    file = directory / f"{project.id}.json"
    if not file.exists():
        result = calculate(census, project, at, mailmap)
        tmp = file.with_suffix(".tmp")
        tmp.write_text(json.dumps(result, separators=(",", ":")))
        tmp.replace(file)
    return json.loads(file.read_text())


def age_band(first: date | None):
    if not first:
        return "Unknown"
    years = (CHANGES - first).days / 365.2425
    if years < 0:
        return "After Nov 2022"
    if years < 5:
        return "Under 5 years"
    if years < 10:
        return "5–9 years"
    if years < 20:
        return "10–19 years"
    return "20+ years"


def assemble(output, selected, results, at, project_set="census"):
    candidate_rows = pl.read_csv(paths.published_dir("selection", f"{project_set}_candidates.csv"), infer_schema=False).to_dicts()
    candidates = {row["project"]: row for row in candidate_rows}
    source = yaml.safe_load((paths.config_dir() / "selection" / "candidates.yaml").read_text())
    curated = {row["id"]: row for row in source}
    all_months = list(months_between(START, at.date()))
    projects, panel, tools = [], [], []
    for project in selected:
        pid = project.id
        data = results[pid]
        first = date.fromisoformat(data["first"]) if data["first"] else None
        genre, source, ecosystem = type_and_ecosystem(project, candidates.get(pid, {}), curated)
        projects.append({"project": pid, "name": project.name, "regime": project.regime or "Unknown",
                         "genre": genre, "genre_source": source, "stack": STACK.get(genre, "Unclassified"),
                         "ecosystem": ecosystem,
                         "first_commit_month": first, "age_at_baseline": age_band(first),
                         "baseline_active_months": data["baseline_months"],
                         "baseline_commits": data["baseline_commits"],
                         "fixed_cohort": data["baseline_months"] >= 12,
                         "github_prs": project.wants("github_prs"), "github_issues": project.wants("github_issues"),
                         "release_sample": pid in RELEASE_NAMES,
                         **({"panel": candidates[pid]["panel"]} if "panel" in candidates.get(pid, {}) else {})})
        for when in all_months:
            row = data["months"].get(when.isoformat(), {})
            if (not first or when < first) and not row:
                continue
            observed = GIT_FIELDS | (PR_FIELDS if project.wants("github_prs") else set())
            if project.wants("github_issues"):
                observed = observed | {"issues_opened"}
            if pid in RELEASE_NAMES:
                observed = observed | {"release_tags"}
            if pid == "boost":
                observed = observed | {"submodule_updates"}
            panel.append({"project": pid, "month": when, **{key: row.get(key, 0) if key in observed else None
                                                            for key in METRICS}})
        tools.extend({"project": pid, **row, "month": date.fromisoformat(row["month"])} for row in data["tools"])
    project_frame = pl.DataFrame(projects, infer_schema_length=None)
    panel_frame = pl.DataFrame(panel, infer_schema_length=None).sort("project", "month")
    joined = panel_frame.join(project_frame, on="project")
    periods = joined.filter(pl.col("month") >= BASELINE, pl.col("month") < _UNTIL).with_columns(
        pl.when(pl.col("month") < CHANGES).then(pl.lit(f"2019–{CHANGES - timedelta(days=1):%b %Y}"))
        .when(pl.col("month") < PREVIOUS).then(pl.lit(period_label(CHANGES, PREVIOUS)))
        .when(pl.col("month") < RECENT).then(pl.lit(period_label(PREVIOUS, RECENT)))
        .otherwise(pl.lit(period_label(RECENT, _UNTIL))).alias("period"),
    )
    summary = []
    growth = []
    for cohort, frame in [("Census", periods), ("Established before Dec 2022", periods.filter("fixed_cohort"))]:
        for field in ("genre", "stack", "age_at_baseline", "ecosystem", "regime"):
            summary.append(frame.with_columns(pl.col(field).alias("group"))
                           .group_by("period", "group").agg(
                               pl.col("project").n_unique().alias("projects"), pl.len().alias("project_months"),
                               pl.col("project").filter(pl.col("github_prs")).n_unique().alias("github_pr_projects"),
                               pl.col("project").filter(pl.col("release_sample")).n_unique().alias("release_projects"),
                               *[pl.when(pl.col(k).count() > 0).then(pl.col(k).sum()).otherwise(None).alias(k)
                                 for k in METRICS],
                           ).with_columns(pl.lit(cohort).alias("cohort"), pl.lit(field).alias("dimension")))
            growth.append(
                frame.filter(pl.col("month") >= PREVIOUS).group_by(field, "project").agg(
                    pl.col("commits").filter(pl.col("month") < RECENT).sum().alias("prior_commits"),
                    pl.col("commits").filter(pl.col("month") >= RECENT).sum().alias("recent_commits"),
                ).filter(pl.col("prior_commits") > 0).with_columns(
                    (pl.col("recent_commits") / pl.col("prior_commits") - 1).alias("project_growth"),
                ).group_by(field).agg(
                    pl.len().alias("comparable_projects"), (pl.col("project_growth") > 0).sum().alias("growing_projects"),
                    pl.col("project_growth").median().alias("median_project_growth"),
                    pl.col("recent_commits").sum(), pl.col("prior_commits").sum(),
                ).rename({field: "group"}).with_columns(
                    pl.lit(cohort).alias("cohort"), pl.lit(field).alias("dimension"),
                    pl.lit(PREVIOUS).alias("prior_start"), pl.lit(RECENT).alias("recent_start"),
                ),
            )
    tool_schema = {"project": pl.String, "month": pl.Date, "tool": pl.String, "commits": pl.Int64}
    for name, data in [("projects", project_frame), ("project_month", panel_frame),
                       ("group_period", pl.concat(summary).sort("cohort", "dimension", "group", "period")),
                       ("group_growth", pl.concat(growth).sort("cohort", "dimension", "group")),
                       ("assisted_by_tool_month", pl.DataFrame(tools, schema=tool_schema).sort("project", "month", "tool"))]:
        write_atomic(data, output / f"{name}.parquet")
    print(f"Published {len(projects):,} projects, {len(panel):,} project-months, {len(tools):,} tool rows", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--projects", nargs="+", help="Explicit subset for development")
    add_set_options(parser)
    parser.add_argument("--assemble-only", action="store_true", help="Rebuild the tables from existing checkpoints")
    parser.add_argument("--linux-mailmap", type=Path, help="The kernel's .mailmap; required when Linux is selected")
    args = parser.parse_args()
    fr = freeze.study_freeze()
    selected = list(projects_for(args).values())
    args.output.mkdir(parents=True, exist_ok=True)
    checkpoints = args.output / f".checkpoint-{fr.name}"
    checkpoints.mkdir(exist_ok=True)
    if args.assemble_only:
        results = {p.id: json.loads((checkpoints / f"{p.id}.json").read_text()) for p in selected}
        assemble(args.output, selected, results, fr.at, args.project_set)
        return
    if any(p.id == "linux" for p in selected) and not (args.linux_mailmap and args.linux_mailmap.is_file()):
        parser.error("Linux is selected: pass --linux-mailmap")
    census = Census(args.workers)
    results, failed = {}, []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(checkpoint, census, p, fr.at, checkpoints, args.linux_mailmap): p.id for p in selected}
        for i, future in enumerate(as_completed(futures), start=1):
            pid = futures[future]
            try:
                results[pid] = future.result()
            except Exception as error:
                failed.append(pid)
                print(f"Failed {pid}: {type(error).__name__}: {str(error).splitlines()[0][:150]}", flush=True)
            if i % 50 == 0 or i == len(selected):
                print(f"Processed {i:,}/{len(selected):,} projects ({len(failed)} failed)", flush=True)
    if failed:
        raise SystemExit(f"{len(failed)} projects failed; rerun to retry their checkpoints")
    assemble(args.output, selected, results, fr.at, args.project_set)


if __name__ == "__main__":
    main()
