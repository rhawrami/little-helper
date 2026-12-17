"""GitHub raw pages -> canonical change-proposal and issue tables.

Every committed chunk of every run is read in run order. Each item (PR or issue)
keeps its most recent version; its nested rows (reviews, comments, commits, files,
events, labels) come from the same run as that version, i.e. the main page plus
that run's overflow pages, deduplicated by row identity.

Long text (PR, issue, review and comment bodies) stays in raw; canonical tables keep
lengths, titles and AI markers found in the text. Logins are kept here (local data);
published outputs must use salted hashes.

Tables (partitioned by project):
  change_proposals  cp_reviews  cp_comments  cp_commits  cp_files  cp_events  cp_labels
  issues            issue_comments  issue_events  issue_labels
  gh_ai_markers     gh_repo_facts
"""

from __future__ import annotations

import contextlib
import tempfile
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

import polars as pl

from .. import config, objects, paths, store
from ..classify import ai_markers, bots
from ..classify import paths as path_rules
from ..collect.github import CONNECTIONS, SOURCE
from . import ts, write_partition


def _login(x: dict | None) -> tuple[str | None, str | None]:
    x = x or {}
    return x.get("login"), x.get("__typename")


def _event_row(parent: str, e: dict) -> dict:
    src = e.get("source") or e.get("subject") or e.get("canonical") or {}
    closer = e.get("closer") or {}
    req = e.get("requestedReviewer") or {}
    return {
        "id": e.get("id"), "parent_id": parent, "type": e.get("__typename"), "created_at": e.get("createdAt"),
        "actor": (e.get("actor") or {}).get("login"),
        "commit_oid": (e.get("commit") or {}).get("oid"),
        "before_oid": (e.get("beforeCommit") or {}).get("oid"), "after_oid": (e.get("afterCommit") or {}).get("oid"),
        "label": (e.get("label") or {}).get("name"),
        "requested_reviewer": req.get("login") or req.get("slug"), "requested_reviewer_type": req.get("__typename"),
        "ref_type": src.get("__typename"), "ref_number": src.get("number"),
        "ref_repo": (src.get("repository") or {}).get("nameWithOwner")
        or (e.get("fromRepository") or {}).get("nameWithOwner"),
        "will_close": e.get("willCloseTarget"), "state_reason": e.get("stateReason"),
        "closer_type": closer.get("__typename"), "closer_oid": closer.get("oid"), "closer_number": closer.get("number"),
    }


class _Acc:
    """Accumulates flat rows tagged with (parent id, run) so versions can be chosen later."""

    def __init__(self):
        self.rows: dict[str, list[dict]] = defaultdict(list)

    def add(self, table: str, row: dict):
        self.rows[table].append(row)

    def frame(self, table: str) -> pl.DataFrame:
        rows = self.rows.get(table) or []
        return pl.DataFrame(rows, infer_schema_length=None) if rows else pl.DataFrame()


def _children(acc: _Acc, kind: str, parent: str, alias: str, nodes: list[dict], tag: dict):
    prefix = "cp" if kind == "prs" else "issue"
    for n in nodes or []:
        if alias == "reviews":
            who, typ = _login(n.get("author"))
            acc.add("cp_reviews", {**tag, "parent_id": parent, "id": n.get("id"), "state": n.get("state"),
                                   "submitted_at": n.get("submittedAt"), "author": who, "author_type": typ,
                                   "association": n.get("authorAssociation"),
                                   "commit_oid": (n.get("commit") or {}).get("oid"),
                                   "body_len": len(n.get("body") or "")})
            for hit in ai_markers.find("login", who):
                acc.add("gh_ai_markers", {**tag, "object": "review_author", "id": n.get("id"), "parent_id": parent, **hit})
        elif alias == "comments":
            who, typ = _login(n.get("author"))
            acc.add(f"{prefix}_comments", {**tag, "parent_id": parent, "id": n.get("id"),
                                           "created_at": n.get("createdAt"), "author": who, "author_type": typ,
                                           "association": n.get("authorAssociation"),
                                           "body_len": len(n.get("body") or "")})
            for hit in ai_markers.find("login", who):
                acc.add("gh_ai_markers", {**tag, "object": "comment_author", "id": n.get("id"), "parent_id": parent, **hit})
        elif alias == "commits":
            c = n.get("commit") or {}
            acc.add("cp_commits", {**tag, "parent_id": parent, "oid": c.get("oid"),
                                   "authored_date": c.get("authoredDate"), "committed_date": c.get("committedDate")})
        elif alias == "files":
            acc.add("cp_files", {**tag, "parent_id": parent, "path": n.get("path"), "additions": n.get("additions"),
                                 "deletions": n.get("deletions"), "change_type": n.get("changeType")})
        elif alias == "labels":
            acc.add(f"{prefix}_labels", {**tag, "parent_id": parent, "label": n.get("name")})
        elif alias == "timeline":
            acc.add(f"{prefix}_events", {**tag, **_event_row(parent, n)})


def _pr_row(n: dict, tag: dict) -> dict:
    who, typ = _login(n.get("author"))
    merger, _ = _login(n.get("mergedBy"))
    return {**tag, "id": n["id"], "number": n["number"], "title": n.get("title"), "body_len": len(n.get("body") or ""),
            "state": n.get("state"), "is_draft": n.get("isDraft"), "locked": n.get("locked"),
            "created_at": n.get("createdAt"), "updated_at": n.get("updatedAt"), "closed_at": n.get("closedAt"),
            "merged_at": n.get("mergedAt"), "author": who, "author_type": typ, "association": n.get("authorAssociation"),
            "author_is_bot": bots.is_bot_login(who, typ), "merged_by": merger,
            "merge_commit": (n.get("mergeCommit") or {}).get("oid"), "base_ref": n.get("baseRefName"),
            "head_ref": n.get("headRefName"), "head_oid": n.get("headRefOid"),
            "is_cross_repo": n.get("isCrossRepository"), "head_owner": (n.get("headRepositoryOwner") or {}).get("login"),
            "additions": n.get("additions"), "deletions": n.get("deletions"), "changed_files": n.get("changedFiles"),
            "review_decision": n.get("reviewDecision"),
            "n_review_threads": (n.get("reviewThreads") or {}).get("totalCount"),
            **{f"n_{a}": (n.get(a) or {}).get("totalCount") for a in ("labels", "reviews", "comments", "commits", "files")},
            "n_timeline_all": (n.get("timeline") or {}).get("totalCount")}


def _issue_row(n: dict, tag: dict) -> dict:
    who, typ = _login(n.get("author"))
    return {**tag, "id": n["id"], "number": n["number"], "title": n.get("title"), "body_len": len(n.get("body") or ""),
            "state": n.get("state"), "state_reason": n.get("stateReason"), "locked": n.get("locked"),
            "created_at": n.get("createdAt"), "updated_at": n.get("updatedAt"), "closed_at": n.get("closedAt"),
            "author": who, "author_type": typ, "association": n.get("authorAssociation"),
            "author_is_bot": bots.is_bot_login(who, typ),
            "n_comments": (n.get("comments") or {}).get("totalCount"),
            "n_labels": (n.get("labels") or {}).get("totalCount")}


def _ingest(acc: _Acc, rec: dict, run: str):
    kind = rec["kind"]
    tag = {"run": run, "retrieved_at": rec.get("retrieved_at")}
    data = (rec.get("response") or {}).get("data") or {}
    if kind == "repo":
        r = data.get("repository") or {}
        acc.add("gh_repo_facts", {**tag, "repo": r.get("nameWithOwner"), "created_at": r.get("createdAt"),
                                  "is_mirror": r.get("isMirror"), "is_archived": r.get("isArchived"),
                                  "has_issues": r.get("hasIssuesEnabled"), "disk_kb": r.get("diskUsage"),
                                  "default_branch": (r.get("defaultBranchRef") or {}).get("name"),
                                  **{k: (r.get(k) or {}).get("totalCount") for k in
                                     ("pullRequests", "openPRs", "mergedPRs", "closedPRs", "issues", "openIssues")}})
        return
    if kind in ("prs", "issues"):
        for n in ((data.get("repository") or {}).get("page") or {}).get("nodes") or []:
            if kind == "prs":
                acc.add("change_proposals", _pr_row(n, tag))
                for hit in ai_markers.find("message", n.get("body")):
                    acc.add("gh_ai_markers", {**tag, "object": "pr_body", "id": n["id"], "parent_id": n["id"], **hit})
                for hit in ai_markers.find("login", _login(n.get("author"))[0]):
                    acc.add("gh_ai_markers", {**tag, "object": "pr_author", "id": n["id"], "parent_id": n["id"], **hit})
                for hit in ai_markers.find("branch", n.get("headRefName")):
                    acc.add("gh_ai_markers", {**tag, "object": "pr_branch", "id": n["id"], "parent_id": n["id"], **hit})
            else:
                acc.add("issues", _issue_row(n, tag))
                for hit in ai_markers.find("message", n.get("body")):
                    acc.add("gh_ai_markers", {**tag, "object": "issue_body", "id": n["id"], "parent_id": n["id"], **hit})
            for alias in CONNECTIONS[kind]:
                _children(acc, kind, n["id"], alias, (n.get(alias) or {}).get("nodes"), tag)
    elif kind in ("prs_overflow", "issues_overflow"):
        base = kind.removesuffix("_overflow")
        conn = ((data.get("node") or {}).get("conn") or {})
        _children(acc, base, rec["parent"], rec["connection"], conn.get("nodes"), tag)


# Row identity for deduplicating nested rows within one version.
_CHILD_KEYS = {
    "cp_reviews": ["parent_id", "id"], "cp_comments": ["parent_id", "id"], "cp_commits": ["parent_id", "oid"],
    "cp_files": ["parent_id", "path"], "cp_events": ["parent_id", "id", "type", "created_at"],
    "cp_labels": ["parent_id", "label"], "issue_comments": ["parent_id", "id"],
    "issue_events": ["parent_id", "id", "type", "created_at"], "issue_labels": ["parent_id", "label"],
    "gh_ai_markers": ["parent_id", "object", "id", "marker"],
}
_TIME_COLS = ["created_at", "updated_at", "closed_at", "merged_at", "submitted_at", "authored_date", "committed_date",
              "retrieved_at"]


def _latest(df: pl.DataFrame) -> pl.DataFrame:
    """Most recent version of each item (by retrieval time, then run)."""
    return df.sort(["retrieved_at", "run"]).unique(subset=["id"], keep="last")


def _versioned_children(child: pl.DataFrame, parents: pl.DataFrame, table: str) -> pl.DataFrame:
    if child.height == 0 or parents.height == 0:
        return child
    keep = parents.select(pl.col("id").alias("parent_id"), "run")
    out = child.join(keep, on=["parent_id", "run"], how="semi")
    keys = [k for k in _CHILD_KEYS[table] if k in out.columns]
    return out.unique(subset=keys, keep="first", maintain_order=True)


# Spilled bytes (zstd Arrow) per bucket when resolving a child table: kubernetes' PR events
# (1.5M rows kept) took ~1.9 GB to filter and deduplicate in one piece on 2026-12-14.
BUCKET_BYTES = 24 * 2**20


def _load_children(tmp: Path, table: str, parents: pl.DataFrame) -> pl.DataFrame:
    """_versioned_children over a spilled table, in buckets of parent ids, so only one bucket's
    raw rows and copies are in memory at once. Rows sharing an identity share a parent, so each
    bucket deduplicates on its own; the result is put back in the order the rows were read."""
    files = sorted((tmp / table).glob("*.arrow")) if (tmp / table).exists() else []
    k = 1 + sum(f.stat().st_size for f in files) // BUCKET_BYTES
    if k == 1 or parents.height == 0:
        return _versioned_children(_load(tmp, table), parents, table)
    parts, offset, sizes = [], 0, []
    for f in files:  # row numbers in read order, to restore it at the end
        sizes.append(offset)
        offset += pl.scan_ipc(f).select(pl.len()).collect().item()
    for b in range(k):
        rows = [pl.read_ipc(f).with_row_index("_row", offset=o)
                .filter(pl.col("parent_id").hash(seed=0) % k == b) for f, o in zip(files, sizes)]
        part = pl.concat(rows, how="diagonal_relaxed")
        del rows
        parts.append(_versioned_children(part, parents, table))
        del part
    out = pl.concat(parts, how="diagonal_relaxed")
    del parts
    return out.sort("_row").drop("_row")


def _finish(df: pl.DataFrame, repo: str) -> pl.DataFrame:
    if df.height == 0:
        return df
    return df.with_columns(pl.lit(repo).alias("repo"),
                           *[ts(c).alias(c) for c in _TIME_COLS if c in df.columns and df[c].dtype == pl.Utf8])


def _spill(repo: config.Repo, tmp: Path) -> None:
    """Read a repo's raw chunks in run order. Each chunk's rows become small Arrow files under
    tmp/<table>/ before the next chunk is read: as Python dicts the rows of a big project take
    several GB (pandas: 1.4M rows, ~960 MB as dicts vs ~210 MB as tables; kubernetes, rust, pytorch
    and llvm have several times that), more than the 2 GB normalize scope."""
    base = paths.raw_dir(SOURCE, f"github.com/{repo.github}".lower())
    n = 0
    for run_dir in objects.subdirs(base):  # local and object storage
        for chunk in objects.list_files(run_dir, "*.jsonl.zst"):
            acc = _Acc()
            with objects.local_copies([chunk]):  # one chunk on disk at a time
                for rec in store.iter_records(chunk):
                    _ingest(acc, rec, run_dir.name)
            for t in acc.rows:
                (tmp / t).mkdir(parents=True, exist_ok=True)
                acc.frame(t).write_ipc(tmp / t / f"{n:06d}.arrow", compression="zstd")
            n += 1


def _load(tmp: Path, table: str) -> pl.DataFrame:
    """One table's spilled rows, in the order they were read."""
    files = sorted((tmp / table).glob("*.arrow"))
    if not files:
        return pl.DataFrame()
    return pl.concat([pl.read_ipc(f) for f in files], how="diagonal_relaxed")


# The order tables are resolved and written in: parents before their children.
ORDER = ["change_proposals", "cp_labels", "cp_reviews", "cp_comments", "cp_commits", "cp_files", "cp_events",
         "issues", "issue_comments", "issue_events", "issue_labels", "gh_ai_markers", "gh_repo_facts"]


def _tables(project: config.Project, repo: config.Repo, tmp: Path) -> Iterator[tuple[str, pl.DataFrame]]:
    """Yield a repo's finished tables one at a time, in ORDER, from its spilled rows. Each is
    dropped here once yielded; only the parents' (id, run) keys are kept for the children."""
    cps = _latest(_load(tmp, "change_proposals")) if (tmp / "change_proposals").exists() else pl.DataFrame()
    cp_keys = cps.select("id", "run") if cps.height else pl.DataFrame()
    labels_rows = _load_children(tmp, "cp_labels", cp_keys)
    if cps.height:
        # Always add `labels` (null when a PR has none), so every project's partition has the
        # same columns and the table reads across projects.
        labels = (labels_rows.group_by("parent_id").agg(pl.col("label").cast(pl.String).alias("labels"))
                  if labels_rows.height
                  else pl.DataFrame(schema={"parent_id": pl.String, "labels": pl.List(pl.String)}))
        cps = cps.join(labels.rename({"parent_id": "id"}), on="id", how="left")
        del labels
    yield "change_proposals", _finish(cps, repo.github)
    del cps
    yield "cp_labels", _finish(labels_rows, repo.github)
    del labels_rows
    for t in ("cp_reviews", "cp_comments", "cp_commits", "cp_files", "cp_events"):
        df = _load_children(tmp, t, cp_keys)
        if t == "cp_files" and df.height:
            df = path_rules.add_flags(df, overrides=project.paths)
        yield t, _finish(df, repo.github)
        del df
    iss = _latest(_load(tmp, "issues")) if (tmp / "issues").exists() else pl.DataFrame()
    iss_keys = iss.select("id", "run") if iss.height else pl.DataFrame()
    yield "issues", _finish(iss, repo.github)
    del iss
    for t in ("issue_comments", "issue_events", "issue_labels"):
        df = _load_children(tmp, t, iss_keys)
        yield t, _finish(df, repo.github)
        del df
    markers = _load(tmp, "gh_ai_markers")
    if markers.height:
        both = [x for x in (cp_keys, iss_keys) if x.height]
        if both:
            markers = markers.join(pl.concat(both).rename({"id": "parent_id"}), on=["parent_id", "run"], how="semi")
        markers = markers.unique(subset=_CHILD_KEYS["gh_ai_markers"], keep="first", maintain_order=True)
    yield "gh_ai_markers", _finish(markers, repo.github)
    del markers
    facts = _load(tmp, "gh_repo_facts")
    yield "gh_repo_facts", _finish(facts.sort("retrieved_at").tail(1) if facts.height else facts, repo.github)


def _tmpdir() -> tempfile.TemporaryDirectory:
    paths.work_dir().mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(prefix="gh-normalize-", dir=paths.work_dir())


def normalize_repo(project: config.Project, repo: config.Repo) -> dict[str, pl.DataFrame]:
    """All of one repo's tables in memory (small repos and tests; normalize_project streams)."""
    with _tmpdir() as tmp:
        _spill(repo, Path(tmp))
        return dict(_tables(project, repo, Path(tmp)))


TABLES = ["change_proposals", "cp_reviews", "cp_comments", "cp_commits", "cp_files", "cp_events", "cp_labels",
          "issues", "issue_comments", "issue_events", "issue_labels", "gh_ai_markers", "gh_repo_facts"]


def normalize_project(project: config.Project) -> dict:
    """Write each table across the project's repos before the next table is read."""
    repos = [r for r in project.repos if r.github]
    counts = {}
    with contextlib.ExitStack() as stack:
        dirs = [Path(stack.enter_context(_tmpdir())) for _ in repos]
        for r, d in zip(repos, dirs):
            _spill(r, d)
        gens = [_tables(project, r, d) for r, d in zip(repos, dirs)]
        for t in ORDER:
            frames = []
            for g in gens:
                name, df = next(g)
                assert name == t, (name, t)
                if df.height:
                    frames.append(df)
            counts[t] = write_partition(t, project.id, pl.concat(frames, how="diagonal_relaxed") if frames else None)
            del frames
    return {"project": project.id, **{t: counts[t] for t in TABLES}}


def run(projects: list[config.Project], log=print) -> list[dict]:
    out = []
    for p in projects:
        if not (p.wants("github_prs") or p.wants("github_issues")):
            continue
        res = normalize_project(p)
        log(f"[normalize github] {p.id}: {res['change_proposals']:,} PRs ({res['cp_reviews']:,} reviews, "
            f"{res['cp_events']:,} events, {res['cp_files']:,} file rows), {res['issues']:,} issues, "
            f"{res['gh_ai_markers']:,} AI markers")
        out.append(res)
    return out
