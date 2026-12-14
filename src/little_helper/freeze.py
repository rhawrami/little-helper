"""Freezes: analyses read the canonical tables as of one fixed instant (docs/data_collection_plan.md §7.4).

Collection has no end date: each project holds whatever existed when its clone or crawl ran, and those
runs are spread over weeks. A freeze truncates every table at one instant, so every project covers the
same span and a later refresh never changes published numbers. Every repo must have been collected after
that instant (`lh status` lists any that are not). The study's freeze is `freeze` in config/study.yaml.

    from little_helper import freeze
    t = freeze.read_project("curl", {"commits": ["sha", "author_time", "author_is_bot"],
                                     "change_proposals": None})   # None: every column
    t["commits"], t["change_proposals"]

What "as of the freeze" means, table by table (`at` is the freeze instant):
- commits, policy_files: committed before `at` (committer_time, else author_time). commit_files, trailers
  and commit ai_markers follow their commit. Branch membership (on_default, first_parent) is as observed at
  collection, so a commit made before `at` but merged to the default branch later still counts as on it
  unless the merge rewrote it (rebase, squash), which gives it a new committer time.
- refs: dated before `at` (tags created later are dropped). trees: snapshots dated before `at`.
- change_proposals, issues: created before `at`. One merged or closed at or after `at` is put back to
  OPEN with merged_at / closed_at (and an issue's state_reason) cleared. A reopen-and-close history is
  not replayed: the item shows its last close only, as GitHub reports it.
- reviews, comments, events, PR commits: created before `at`, on an item that is kept.
- cp_files, cp_labels, issue_labels: as observed at collection, on an item that is kept.
- gh_ai_markers: on a kept item; a review- or comment-author marker only if that review or comment is kept.
- gh_repo_facts: unchanged (one snapshot of the repository).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import polars as pl

from . import config, objects, paths

# Columns each table needs for truncation (added to any column selection, dropped again afterwards).
_NEEDS: dict[str, list[str]] = {
    "commits": ["sha", "committer_time", "author_time"],
    "commit_files": ["sha"], "trailers": ["sha"], "ai_markers": ["object", "id"],
    "policy_files": ["committer_time", "author_time"],
    "refs": ["time"], "trees": ["snapshot"],
    "change_proposals": ["id", "created_at", "state", "merged_at", "closed_at", "updated_at"],
    "issues": ["id", "created_at", "state", "state_reason", "closed_at", "updated_at"],
    "cp_reviews": ["parent_id", "id", "submitted_at"],
    "cp_comments": ["parent_id", "id", "created_at"], "issue_comments": ["parent_id", "id", "created_at"],
    "cp_events": ["parent_id", "created_at"], "issue_events": ["parent_id", "created_at"],
    "cp_commits": ["parent_id", "committed_date"],
    "cp_files": ["parent_id"], "cp_labels": ["parent_id"], "issue_labels": ["parent_id"],
    "gh_ai_markers": ["object", "id", "parent_id"],
    "gh_repo_facts": [],
}
# Tables whose truncation depends on other tables.
_DEPENDS: dict[str, list[str]] = {
    "commit_files": ["commits"], "trailers": ["commits"], "ai_markers": ["commits"],
    **{t: ["change_proposals"] for t in ("cp_reviews", "cp_comments", "cp_commits", "cp_files", "cp_events",
                                          "cp_labels")},
    **{t: ["issues"] for t in ("issue_comments", "issue_events", "issue_labels")},
    "gh_ai_markers": ["change_proposals", "issues", "cp_reviews", "cp_comments", "issue_comments"],
}


@dataclass(frozen=True)
class Freeze:
    name: str
    at: datetime  # UTC; everything at or after this instant is dropped


def study_freeze() -> Freeze:
    f = config.study().get("freeze")
    if not f:
        raise SystemExit("no freeze set: add `freeze: {name, at}` to config/study.yaml")
    at = datetime.fromisoformat(str(f["at"]).replace("Z", "+00:00")).astimezone(timezone.utc)
    return Freeze(str(f["name"]), at)


def _before(col: str, at: datetime, keep_null: bool = True) -> pl.Expr:
    e = pl.col(col) < pl.lit(at)
    return e.fill_null(keep_null)


def _ids(df: pl.DataFrame | None, col: str = "id") -> pl.Series:
    return df[col] if df is not None and df.height and col in df.columns else pl.Series(col, [], pl.String)


def apply(tables: dict[str, pl.DataFrame], at: datetime) -> dict[str, pl.DataFrame]:
    """Truncate one project's tables at `at`. Tables a given table depends on (_DEPENDS) must be present."""
    for t in tables:
        missing = [d for d in _DEPENDS.get(t, []) if d not in tables]
        if missing:
            raise ValueError(f"freezing {t} needs {', '.join(missing)}")
    out: dict[str, pl.DataFrame] = {}

    def has(t):
        return t in tables and tables[t].height > 0

    # Parents first.
    if "commits" in tables:
        c = tables["commits"]
        out["commits"] = c.filter(pl.coalesce("committer_time", "author_time").lt(pl.lit(at)).fill_null(True)) \
            if c.height else c
    if "policy_files" in tables:
        p = tables["policy_files"]
        out["policy_files"] = p.filter(pl.coalesce("committer_time", "author_time").lt(pl.lit(at)).fill_null(True)) \
            if p.height else p
    if has("refs"):
        out["refs"] = tables["refs"].filter(_before("time", at))
    if has("trees"):
        out["trees"] = tables["trees"].filter(pl.col("snapshot") < at.date().isoformat())
    if has("change_proposals"):
        cp = tables["change_proposals"].filter(_before("created_at", at, keep_null=False))
        reopened = (pl.col("merged_at") >= at).fill_null(False) | (pl.col("closed_at") >= at).fill_null(False)
        out["change_proposals"] = cp.with_columns(
            pl.when(reopened).then(pl.lit("OPEN")).otherwise(pl.col("state")).alias("state"),
            pl.when((pl.col("merged_at") >= at).fill_null(False)).then(None).otherwise(pl.col("merged_at"))
            .alias("merged_at"),
            pl.when((pl.col("closed_at") >= at).fill_null(False)).then(None).otherwise(pl.col("closed_at"))
            .alias("closed_at"),
            pl.when((pl.col("updated_at") >= at).fill_null(False)).then(None).otherwise(pl.col("updated_at"))
            .alias("updated_at"))
    if has("issues"):
        iss = tables["issues"].filter(_before("created_at", at, keep_null=False))
        later = (pl.col("closed_at") >= at).fill_null(False)
        out["issues"] = iss.with_columns(
            pl.when(later).then(pl.lit("OPEN")).otherwise(pl.col("state")).alias("state"),
            pl.when(later).then(None).otherwise(pl.col("state_reason")).alias("state_reason"),
            pl.when(later).then(None).otherwise(pl.col("closed_at")).alias("closed_at"),
            pl.when((pl.col("updated_at") >= at).fill_null(False)).then(None).otherwise(pl.col("updated_at"))
            .alias("updated_at"))

    shas = _ids(out.get("commits"), "sha")
    cps, iss_ids = _ids(out.get("change_proposals")), _ids(out.get("issues"))
    for t in ("commit_files", "trailers"):
        if t in tables:
            out[t] = tables[t].filter(pl.col("sha").is_in(shas.implode())) if tables[t].height else tables[t]
    if "ai_markers" in tables:
        m = tables["ai_markers"]
        out["ai_markers"] = m.filter((pl.col("object") != "commit") | pl.col("id").is_in(shas.implode())) if m.height else m

    timed = {"cp_reviews": ("submitted_at", False), "cp_comments": ("created_at", True),
             "cp_events": ("created_at", True), "cp_commits": ("committed_date", True),
             "issue_comments": ("created_at", True), "issue_events": ("created_at", True)}
    for t in ("cp_reviews", "cp_comments", "cp_commits", "cp_files", "cp_events", "cp_labels",
              "issue_comments", "issue_events", "issue_labels"):
        if t not in tables:
            continue
        df = tables[t]
        if df.height:
            parents = cps if t.startswith("cp_") else iss_ids
            df = df.filter(pl.col("parent_id").is_in(parents.implode()))
            if t in timed:
                df = df.filter(_before(timed[t][0], at, keep_null=timed[t][1]))
        out[t] = df

    if "gh_ai_markers" in tables:
        m = tables["gh_ai_markers"]
        if m.height:
            reviews = _ids(out.get("cp_reviews"))
            comments = pl.concat([_ids(out.get("cp_comments")), _ids(out.get("issue_comments"))])
            items = pl.concat([cps, iss_ids])
            m = m.filter(pl.col("parent_id").is_in(items.implode())
                         & pl.when(pl.col("object") == "review_author").then(pl.col("id").is_in(reviews.implode()))
                         .when(pl.col("object") == "comment_author").then(pl.col("id").is_in(comments.implode()))
                         .otherwise(True))
        out["gh_ai_markers"] = m
    for t, df in tables.items():  # empty tables and gh_repo_facts pass through unchanged
        out.setdefault(t, df)
    return out


def _read(table: str, project: str, columns: list[str] | None) -> pl.DataFrame:
    files = objects.list_files(paths.canonical_dir(table, f"project={project}"), "part-0.parquet")
    if not files:
        return pl.DataFrame()
    with objects.local_copies(files) as fs:
        if columns is None:
            return pl.read_parquet(fs)
        have = pl.read_parquet_schema(fs[0])
        return pl.read_parquet(fs, columns=[c for c in columns if c in have])


def read_project(project: str, tables: dict[str, list[str] | None] | list[str],
                 freeze: Freeze | None = None) -> dict[str, pl.DataFrame]:
    """Read one project's tables truncated at the freeze (the study's, unless given).

    `tables` maps table -> columns wanted (None for all), or is a list of tables (all columns).
    Only the requested tables and columns are returned; dependencies are read as needed.
    """
    fr = freeze or study_freeze()
    want = dict.fromkeys(tables) if isinstance(tables, list) else dict(tables)
    need: dict[str, list[str] | None] = {}

    def add(t, cols):
        base = None if cols is None else list(dict.fromkeys([*cols, *_NEEDS[t]]))
        if t in need:
            need[t] = None if need[t] is None or base is None else list(dict.fromkeys([*need[t], *base]))
        else:
            need[t] = base
        for d in _DEPENDS.get(t, []):
            add(d, [])

    for t, cols in want.items():
        if t not in _NEEDS:
            raise ValueError(f"unknown table {t!r}")
        add(t, cols)
    raw = {t: _read(t, project, cols) for t, cols in need.items()}
    raw = {t: (df if df.width else pl.DataFrame(schema={c: pl.String for c in _NEEDS[t]}))
           for t, df in raw.items()}
    frozen = apply(_typed_empty(raw), fr.at)
    res = {}
    for t, cols in want.items():
        df = frozen[t]
        res[t] = df if cols is None else df.select([c for c in cols if c in df.columns])
    return res


_TIME = {"committer_time", "author_time", "time", "created_at", "merged_at", "closed_at", "updated_at",
         "submitted_at", "committed_date"}


def _typed_empty(tables: dict[str, pl.DataFrame]) -> dict[str, pl.DataFrame]:
    """Give placeholder (empty) tables datetime columns where the truncation compares times."""
    out = {}
    for t, df in tables.items():
        if df.height == 0:
            df = df.with_columns([pl.col(c).cast(pl.Datetime("us", "UTC")) for c in df.columns if c in _TIME])
        out[t] = df
    return out
