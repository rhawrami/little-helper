"""Git extracts -> canonical commits, commit_files, trailers, refs, trees, policy_files, ai_markers.

Uses the latest successful extract of each repository. Classification flags come from
classify.paths with the project's overrides; they are first-pass rules.
"""

from __future__ import annotations

import json
from contextlib import ExitStack

import polars as pl

from .. import config, objects
from ..classify import ai_markers, bots, trailers
from ..classify import paths as path_rules
from ..collect.git import BATCH_POLICY_VERSIONS, successful_runs
from . import ts, tz_minutes, write_partition

_MARKER_PREFILTER = "|".join(f"(?:{rx})" for mid, _t, fld, rx in ai_markers.RULES if fld == "message")


def _read(run, pattern: str) -> pl.DataFrame:
    files = objects.list_files(run, pattern)  # local, or downloaded from object storage while read
    if not files:
        return pl.DataFrame()
    with objects.local_copies(files) as fs:
        return pl.read_parquet(fs)


def _write(project: config.Project, name: str, frames: list[pl.DataFrame]) -> int:
    df = pl.concat(frames, how="diagonal_relaxed") if frames else None
    frames.clear()  # drop the per-repo frames before the next table is built
    return write_partition(name, project.id, df)


def normalize_project(project: config.Project) -> dict:
    """Write each table as soon as it is built, one table at a time.

    A big repository's tables do not fit in memory together (WebKit: commits with messages ~560 MB,
    file rows ~960 MB, tree listings ~750 MB, against a 2 GB cap), so each is built across the
    project's repos, written and dropped before the next one is read.
    """
    used, runs = [], {}
    for repo in project.repos:
        rs = successful_runs(repo.key)
        if rs:
            meta = json.loads((rs[-1] / "meta.json").read_text())
            used.append({"repo": repo.key, "run_id": meta["run_id"], "commits": meta["commits"]})
            runs[repo.key] = (rs[-1], [pl.lit(repo.key).alias("repo"), pl.lit(meta["run_id"]).alias("git_run")])
    counts: dict[str, int] = {}

    # Commits, and what comes from their messages. Only a slim copy is kept, for policy_files.
    commits, trailer_frames, marker_frames, slim = [], [], [], {}
    for key, (run, lit) in runs.items():
        c = _read(run, "commits-*.parquet")
        if not c.height:
            continue
        c = c.with_columns(
            *lit,
            pl.col("parents").list.len().alias("n_parents"),
            ts("author_date").alias("author_time"), tz_minutes("author_date").alias("author_tz"),
            ts("committer_date").alias("committer_time"), tz_minutes("committer_date").alias("committer_tz"),
            pl.col("message").str.split("\n").list.first().alias("subject"),
            pl.col("message").str.len_chars().alias("message_len"),
            (pl.col("author_email").str.contains(bots.EMAIL_PATTERN).fill_null(False)
             | pl.col("author_name").str.contains(bots.NAME_PATTERN).fill_null(False)).alias("author_is_bot"),
        ).with_columns((pl.col("n_parents") > 1).alias("is_merge")).drop("author_date", "committer_date")
        commits.append(c)
        slim[key] = c.select("sha", "author_time", "committer_time", "on_default")

        msgs = c.select("sha", "message")
        t_rows = [{"sha": sha, "key": k, "value": v}
                  for sha, m in msgs.iter_rows() for k, v in trailers.parse(m)]
        if t_rows:
            trailer_frames.append(pl.DataFrame(t_rows).with_columns(*lit))
        cand = msgs.filter(pl.col("message").str.contains(_MARKER_PREFILTER))
        m_rows = [{"object": "commit", "id": sha, **hit}
                  for sha, m in cand.iter_rows() for hit in ai_markers.find("message", m)]
        if m_rows:
            marker_frames.append(pl.DataFrame(m_rows).with_columns(*lit))
        del c, msgs, cand, t_rows
    counts["commits"] = _write(project, "commits", commits)
    counts["trailers"] = _write(project, "trailers", trailer_frames)
    counts["ai_markers"] = _write(project, "ai_markers", marker_frames)

    files = []
    for run, lit in runs.values():
        f = _read(run, "files-*.parquet")
        if f.height:
            files.append(path_rules.add_flags(f, overrides=project.paths).with_columns(
                *lit, pl.col("added").is_null().alias("is_binary")))
    counts["commit_files"] = _write(project, "commit_files", files)

    refs = []
    for run, lit in runs.values():
        r = _read(run, "refs.parquet")
        if r.height:
            refs.append(r.with_columns(
                *lit,
                pl.when(pl.col("ref").str.starts_with("refs/tags/")).then(pl.lit("tag"))
                .when(pl.col("ref").str.starts_with("refs/heads/")).then(pl.lit("branch"))
                .otherwise(pl.lit("other")).alias("kind"),
                pl.col("ref").str.replace(r"^refs/(tags|heads)/", "").alias("name"),
                pl.coalesce("peeled", "object").alias("target"),
                (pl.col("object_type") == "tag").alias("annotated"),
                ts("date").alias("time"),
            ))
    counts["refs"] = _write(project, "refs", refs)

    trees = []
    for run, lit in runs.values():
        tr = _read(run, "trees.parquet")
        if tr.height:
            trees.append(path_rules.add_flags(tr, overrides=project.paths).with_columns(*lit))
    counts["trees"] = _write(project, "trees", trees)

    with ExitStack() as copies:
        policies = []
        for key, (run, lit) in runs.items():
            policy_paths = objects.list_files(run, "policy_files.parquet")
            if policy_paths and key in slim:
                local = copies.enter_context(objects.local_copies(policy_paths))
                policies.append(pl.scan_parquet(local, low_memory=True)
                                .join(slim[key].lazy(), on="sha", how="left", maintain_order="left")
                                .with_columns(*lit))
        counts["policy_files"] = write_partition(
            "policy_files", project.id, pl.concat(policies, how="diagonal_relaxed") if policies else None,
            row_group_size=BATCH_POLICY_VERSIONS,
        )
    return {"project": project.id, "repos": used, **counts}


def run(projects: list[config.Project], log=print) -> list[dict]:
    out = []
    for p in projects:
        res = normalize_project(p)
        if res["repos"]:
            log(f"[normalize git] {p.id}: {res['commits']:,} commits, {res['commit_files']:,} file rows, "
                f"{res['trailers']:,} trailers, {res['ai_markers']:,} AI markers, {res['policy_files']} policy versions")
        else:
            log(f"[normalize git] {p.id}: no git extract yet")
        out.append(res)
    return out

