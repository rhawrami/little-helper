"""Build publication-safe PR size and type summaries from the frozen panels."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import polars as pl

from aggregate import Census, START, add_set_options, projects_for, write_atomic
from little_helper import freeze

TABLES = ("change_proposals", "cp_files", "gh_ai_markers")
FIELDS = ("id", "title", "labels", "body_len", "author", "author_type", "author_is_bot",
          "created_at", "updated_at", "additions", "deletions", "changed_files")
SOURCE_EXT = (
    r"(?i)\.(?:c|h|cc|cpp|cxx|hpp|hxx|inc|s|asm|rs|go|java|kt|kts|scala|clj|cljs|"
    r"py|pyi|pyx|pxd|rb|php|js|jsx|ts|tsx|mjs|cjs|mts|cts|vue|svelte|swift|m|mm|cs|fs|fsx|"
    r"ex|exs|erl|hrl|hs|lhs|ml|mli|dart|lua|pl|pm|jl|r|f|f90|f95|f03|for|cob|pas|nim|zig|"
    r"v|sv|vhdl|sql|sh|bash|zsh|fish|ps1|el|tcl|sol|html|css|scss|less|proto)$"
)
LOCKFILE = r"(?i)(?:^|/)(?:package-lock\.json|npm-shrinkwrap\.json|[\w.-]+\.lockb?|go\.sum|Pipfile\.lock|renovate\.json|dependabot\.ya?ml)$"
TYPES = {
    "bug": "Bug fix", "fix": "Bug fix", "bugfix": "Bug fix", "bug fix": "Bug fix",
    "defect": "Bug fix", "regression": "Bug fix",
    "feature": "Feature", "feat": "Feature", "enhancement": "Feature", "new feature": "Feature",
    "docs": "Documentation", "doc": "Documentation", "documentation": "Documentation",
    "test": "Tests", "tests": "Tests", "testing": "Tests",
    "deps": "Dependencies", "dep": "Dependencies", "dependency": "Dependencies", "dependencies": "Dependencies",
    "refactor": "Refactor", "refactoring": "Refactor",
    "perf": "Performance", "performance": "Performance", "optimization": "Performance",
    "ci": "Build and CI", "build": "Build and CI", "continuous integration": "Build and CI",
    "revert": "Other maintenance", "chore": "Other maintenance", "style": "Other maintenance",
    "cleanup": "Other maintenance", "maintenance": "Other maintenance",
}
CONVENTIONAL = re.compile(r"^\s*([a-z][a-z-]*)(?:\([^()]+\))?!?\s*:", re.I)
BRACKETED = re.compile(r"^\s*\[([a-z -]+)\]", re.I)
LABEL_PREFIX = re.compile(r"^(?:(?:type|kind|category|pr|area)\s*[:/_-]\s*)+", re.I)
TITLE_HINTS = (
    ("Documentation", re.compile(r"^\s*(?:docs?\b|readme\b|(?:update|improve|fix|add)\s+(?:the\s+)?(?:readme|documentation|docs)\b)", re.I)),
    ("Dependencies", re.compile(r"^\s*(?:bump|update dependency|upgrade dependency|deps?\s*:)", re.I)),
    ("Tests", re.compile(r"^\s*(?:tests?\s*:|(?:add|update|fix|remove)\s+(?:the\s+)?(?:tests?|test coverage)\b)", re.I)),
    ("Bug fix", re.compile(r"^\s*(?:fix(?:es|ed)?\b|resolve\b.*\b(?:bug|crash|regression)\b|(?:prevent|avoid)\b.*\b(?:crash|deadlock)\b)", re.I)),
    ("Feature", re.compile(r"^\s*(?:add support for\b|implement\b|introduce\b|add new\b|new feature\b)", re.I)),
    ("Refactor", re.compile(r"^\s*refactor\b", re.I)),
    ("Performance", re.compile(r"^\s*(?:optimi[sz]e\b|speed up\b|improve performance\b)", re.I)),
    ("Other maintenance", re.compile(r"^\s*(?:revert\b|clean up\b)", re.I)),
)
# Comparisons use whole months; a mid-month freeze only extends the charts.
_UNTIL = freeze.study_freeze().at.date().replace(day=1)
# The two years being compared, counted back from the study freeze.
COMPARE_STARTS = (_UNTIL.replace(year=_UNTIL.year - 2), _UNTIL.replace(year=_UNTIL.year - 1))
AUTHOR_COHORTS = {"First PR": "first_pr", "Returning": "returning"}
YEARLY_SIZE_METRICS = ("body_chars", "diff_churn", "source_churn", "files_changed")
MIN_COHORT_OBSERVATIONS = 20
MEASURES = ("body_chars", "title_chars", "files_changed", "diff_added", "diff_deleted", "diff_churn",
            "diff_net", "source_added", "source_deleted", "source_churn", "source_net")


def classify(title, labels, path_hint=None):
    """One primary type, with conflicting explicit labels preserved as mixed."""
    title = title or ""
    marked = {
        TYPES[key] for label in labels or ()
        if (key := LABEL_PREFIX.sub("", label.strip().lower()).replace("_", " ").replace("-", " ")) in TYPES
    }
    explicit = CONVENTIONAL.match(title) or BRACKETED.match(title)
    conventional = TYPES.get(explicit.group(1).lower()) if explicit else None
    if conventional:
        marked.add(conventional)
    if len(marked)>1:
        return "Mixed signals", "Conflicting metadata"
    if marked:
        return next(iter(marked)), "Explicit label or title"
    if path_hint:
        return path_hint, "Paths only"
    for group, pattern in TITLE_HINTS:
        if pattern.search(title):
            return group, "Title heuristic"
    return "Unclassified", "No signal"


def file_summary(files):
    known = lambda name: pl.col(name).cast(pl.Boolean).fill_null(False)
    source = (pl.col("path").str.contains(SOURCE_EXT) & ~pl.any_horizontal(
        known("is_test"),known("is_docs"),known("is_build"),known("is_ci"),
        known("is_vendored"),known("is_generated")))
    path_group = (
        pl.when(pl.col("path").str.contains(LOCKFILE)).then(pl.lit("Dependencies"))
        .when(known("is_build") | known("is_ci")).then(pl.lit("Build and CI"))
        .when(known("is_test")).then(pl.lit("Tests"))
        .when(known("is_docs")).then(pl.lit("Documentation"))
        .otherwise(pl.lit("Other path"))
    )
    return (
        files.unique(["parent_id","path"]).with_columns(
            path_group.alias("category"), source.alias("source"),
            pl.col("additions","deletions").cast(pl.Int64),
        ).group_by("parent_id").agg(
            pl.len().alias("observed_files"),
            (pl.col("additions").is_not_null() & pl.col("deletions").is_not_null()).sum().alias("files_with_sizes"),
            pl.col("additions").sum().alias("observed_added"),
            pl.col("deletions").sum().alias("observed_deleted"),
            pl.col("additions").filter("source").sum().alias("source_added"),
            pl.col("deletions").filter("source").sum().alias("source_deleted"),
            pl.col("category").n_unique().alias("categories"),
            pl.col("category").first().alias("single_category"),
        ).rename({"parent_id":"id"})
    )


def analyze(census, pid, at):
    with TemporaryDirectory(prefix="lh-pr-shape-") as temp:
        folder = Path(temp)
        pr = census.read(pid, "change_proposals", list(FIELDS), folder)
        if pr.is_empty():
            raise ValueError("missing canonical PR partition")
        pr = (
            pr.with_columns(
                pl.col("created_at","updated_at").cast(pl.Datetime("us","UTC")),
                pl.col("additions","deletions","changed_files","body_len").cast(pl.Int64),
                pl.col("title").cast(pl.String),
                pl.col("labels").cast(pl.List(pl.String)),
                pl.when(pl.col("author_type")=="User").then(pl.col("author").str.to_lowercase())
                .otherwise(None).alias("account"),
            ).filter(pl.col("created_at") < at)
            .with_columns(pl.col("id").first().over("account",order_by=["created_at","id"]).alias("first_pr"))
            .filter(pl.col("created_at").dt.date() >= START)
            .with_columns(
                pl.when(pl.col("author_is_bot").fill_null(False) | (pl.col("author_type")=="Bot"))
                .then(pl.lit("Bot")).when(pl.col("account").is_null()).then(pl.lit("Unknown"))
                .when(pl.col("id")==pl.col("first_pr")).then(pl.lit("First PR")).otherwise(pl.lit("Returning")).alias("segment"),
                pl.col("created_at").dt.truncate("1q").cast(pl.Date).alias("quarter"),
                pl.col("created_at").dt.date().alias("opened"),
                (pl.col("updated_at")>=at).fill_null(False).alias("updated_after_cutoff"),
                pl.col("title").str.len_chars().cast(pl.Int64).alias("title_chars"),
            ).rename({"body_len":"body_chars","changed_files":"files_changed","additions":"diff_added","deletions":"diff_deleted"})
        )
        files = census.read(pid,"cp_files",["parent_id","path","additions","deletions","is_vendored",
                                            "is_generated","is_docs","is_test","is_build","is_ci"],folder)
        markers = census.read(pid,"gh_ai_markers",["id"],folder,pl.col("object").str.starts_with("pr_"))
    if files.height:
        pr = pr.join(file_summary(files),on="id",how="left")
    else:
        pr = pr.with_columns(
            *[pl.lit(None,dtype=pl.Int64).alias(key) for key in
              ("observed_files","files_with_sizes","observed_added","observed_deleted","source_added","source_deleted","categories")],
            pl.lit(None,dtype=pl.String).alias("single_category"),
        )
    pr = pr.with_columns(
        (pl.col("files_changed") == pl.col("observed_files").fill_null(0)).fill_null(False).alias("paths_complete"),
        (
            (pl.col("files_changed") == pl.col("files_with_sizes").fill_null(0)) &
            (pl.col("diff_added") == pl.col("observed_added").fill_null(0)) &
            (pl.col("diff_deleted") == pl.col("observed_deleted").fill_null(0))
        ).fill_null(False).alias("source_complete"),
        (pl.col("diff_added")+pl.col("diff_deleted")).alias("diff_churn"),
        (pl.col("diff_added")-pl.col("diff_deleted")).alias("diff_net"),
        pl.col("id").is_in(markers["id"].unique().implode() if markers.height else []).alias("visible_ai"),
    ).with_columns(
        pl.when(pl.col("paths_complete") & (pl.col("categories")==1) & (pl.col("single_category")!="Other path"))
        .then(pl.col("single_category")).otherwise(None).alias("path_hint"),
        *[pl.when("source_complete").then(pl.col(k).fill_null(0)).otherwise(None).alias(k)
          for k in ("source_added","source_deleted")],
    ).with_columns(
        (pl.col("source_added")+pl.col("source_deleted")).alias("source_churn"),
        (pl.col("source_added")-pl.col("source_deleted")).alias("source_net"),
    )
    classes = [classify(title, labels, hint) for title, labels, hint in pr.select("title","labels","path_hint").iter_rows()]
    return pr.select("quarter","opened","segment","visible_ai","updated_after_cutoff","paths_complete","source_complete",
                     *MEASURES).with_columns(
                         pl.Series("type",[x[0] for x in classes],dtype=pl.String),
                         pl.Series("type_evidence",[x[1] for x in classes],dtype=pl.String),
                         pl.lit(pid).alias("project"),
                     )


def summaries(view, keys):
    shape = [
        pl.len().alias("prs"),
        pl.col("body_chars").count().alias("descriptions_observed"),
        pl.col("diff_churn").count().alias("diffs_observed"),
        pl.col("paths_complete").sum().alias("complete_file_lists"),
        pl.col("source_complete").sum().alias("reconciled_source_diffs"),
        pl.col("visible_ai").sum().alias("prs_visible_ai"),
        pl.col("updated_after_cutoff").sum().alias("updated_after_cutoff"),
        (pl.col("body_chars")==0).sum().alias("empty_descriptions"),
        (pl.col("diff_churn")>=1000).sum().alias("diffs_1000_plus"),
        (pl.col("type_evidence")=="Explicit label or title").sum().alias("explicit_types"),
        (pl.col("type_evidence")=="Paths only").sum().alias("path_types"),
        (pl.col("type")=="Unclassified").sum().alias("unclassified"),
    ]
    for key in MEASURES:
        for pct, quantile in (("p50",.5),("p90",.9)):
            shape.append(
                pl.when(pl.col(key).count()>=5).then(pl.col(key).quantile(quantile, interpolation="linear"))
                .otherwise(None).alias(f"{key}_{pct}")
            )
        if key.startswith(("diff_","source_")):
            shape.append(pl.when(pl.col(key).count()>=5).then(pl.col(key).sum()).otherwise(None).alias(f"{key}_sum"))
    all_types = view.group_by(keys).agg(*shape).with_columns(pl.lit("All types").alias("type"))
    by_type = view.group_by([*keys,"type"]).agg(*shape)
    return pl.concat((all_types,by_type),how="diagonal").sort(*keys,"type")


def annual_pr_size_by_author_cohort(view):
    keys = ("project", "window_start", "author_cohort")
    return (
        view.filter(pl.col("segment").is_in(list(AUTHOR_COHORTS)), pl.col("opened") >= COMPARE_STARTS[0])
        .with_columns(
            pl.when(pl.col("opened") >= COMPARE_STARTS[1])
            .then(pl.lit(COMPARE_STARTS[1])).otherwise(pl.lit(COMPARE_STARTS[0])).alias("window_start"),
            pl.col("segment").replace_strict(AUTHOR_COHORTS).alias("author_cohort"),
        )
        .filter(pl.col("opened") < pl.col("window_start").dt.offset_by("1y"))
        .group_by(*keys).agg(
            pl.len().alias("prs"),
            pl.col("visible_ai").sum().alias("prs_with_recorded_ai_marker"),
            pl.col("updated_after_cutoff").sum().alias("pr_snapshots_updated_after_freeze"),
            *[pl.col(metric).count().alias(f"{metric}_observed") for metric in YEARLY_SIZE_METRICS],
            *[pl.when(pl.col(metric).count() >= MIN_COHORT_OBSERVATIONS)
              .then(pl.col(metric).quantile(quantile, interpolation="linear"))
              .alias(f"{metric}_{label}")
              for metric in YEARLY_SIZE_METRICS for label, quantile in (("p50", .5), ("p90", .9))],
        )
        .with_columns(pl.col("window_start").dt.offset_by("1y").alias("window_end_exclusive"))
        .sort(keys)
        .collect()
    )


def outputs(paths,base,out):
    project = pl.read_parquet(base/"projects.parquet")
    # Combined figures use the supplement's main groups only; single-project figures cover every group.
    main = pl.col("panel")=="Main groups" if "panel" in project.columns else pl.lit(True)
    project = project.select("project","fixed_cohort","age_at_baseline","stack","genre",main.alias("main"))
    full = pl.scan_parquet(paths).join(project.lazy(),on="project")
    known = full.filter(pl.col("segment").is_in(list(AUTHOR_COHORTS))).with_columns(pl.lit("Known non-bot").alias("segment"))
    first_return_bot = full.filter(pl.col("segment")!="Unknown")
    project_quarter = summaries(known,["project","quarter"]).collect()
    census = pl.concat([known,first_return_bot],how="vertical").filter("main")
    census = pl.concat((census.with_columns(pl.lit("Census").alias("cohort")),
                        census.filter("fixed_cohort").with_columns(pl.lit("Established before Dec 2022").alias("cohort"))))
    census_quarter = summaries(census,["cohort","segment","quarter"]).collect()
    window = census.filter(pl.col("opened")>=COMPARE_STARTS[0]).with_columns(
        pl.when(pl.col("opened")>=COMPARE_STARTS[1]).then(pl.lit("Latest twelve months"))
        .otherwise(pl.lit("Previous twelve months")).alias("window"),
        pl.when("visible_ai").then(pl.lit("Recorded marker")).otherwise(pl.lit("No recorded marker")).alias("marker"),
    )
    comparison = summaries(
        pl.concat((window,window.with_columns(pl.lit("All").alias("marker")))),
        ["cohort","segment","window","marker"],
    ).collect()
    project_year = (
        window.filter(pl.col("cohort")=="Established before Dec 2022", pl.col("segment")=="Known non-bot")
        .group_by("project","window").agg(
            pl.len().alias("prs"),
            *[pl.when(pl.col(k).count()>=5).then(pl.col(k).median()).otherwise(None).alias(f"{k}_p50")
              for k in YEARLY_SIZE_METRICS],
        ).sort("project","window").collect()
    )
    project_year_by_cohort = annual_pr_size_by_author_cohort(full)
    for name, data in (("pr_shape_project_quarter",project_quarter),("pr_shape_census_quarter",census_quarter),
                       ("pr_shape_comparison",comparison),("pr_shape_project_year",project_year),
                       ("pr_size_project_year_by_cohort",project_year_by_cohort)):
        write_atomic(data,out/f"{name}.parquet")
        print(f"{name}: {data.height:,} rows",flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch",type=Path)
    parser.add_argument("--base",type=Path,default=Path("data/analysis"))
    parser.add_argument("--workers",type=int,default=10)
    parser.add_argument("--projects",nargs="+")
    add_set_options(parser)
    args = parser.parse_args()
    checkpoints = args.scratch/"pr-shape-checkpoints"
    checkpoints.mkdir(parents=True,exist_ok=True)
    at=freeze.study_freeze().at
    projects=projects_for(args)
    ids=[p for p in projects if projects[p].wants("github_prs")]
    dest={p:checkpoints/f"{p}.parquet" for p in ids}
    pending=[p for p in ids if not dest[p].exists()]
    if pending:
        census=Census(args.workers,TABLES)

        def process(pid):
            write_atomic(analyze(census,pid,at),dest[pid])

        failures=[]
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures={pool.submit(process,p):p for p in pending}
            for i,future in enumerate(as_completed(futures),1):
                try:
                    future.result()
                except Exception as exc:
                    failures.append(futures[future])
                    detail=str(exc).splitlines()[0][:140] if isinstance(exc,pl.exceptions.PolarsError) else ""
                    print(f"Failed {futures[future]}: {type(exc).__name__}: {detail}",flush=True)
                if i%50==0 or i==len(pending):
                    print(f"PR shape {i:,}/{len(pending):,} processed ({len(failures)} failures)",flush=True)
        if failures:
            raise SystemExit(f"{len(failures)} projects failed. Rerun to retry.")
    outputs(list(dest.values()),args.base,args.scratch)


if __name__=="__main__":
    main()
