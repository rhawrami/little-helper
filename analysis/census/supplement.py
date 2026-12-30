"""Build the census supplement report, in progress or complete, from what has been collected so far.

    uv run --frozen python analysis/census/supplement.py data/analysis/supplement

Git histories cover the whole supplement. GitHub figures use only projects whose PR and issue crawls are
complete and began after the study freeze: a half-crawled project would look like one with few PRs. Run it
again as the crawl advances; only newly finished projects are computed. `--fresh` recomputes everything and
is the way to make the final version, because prior-issue links depend on which projects are included.

Writes supplement.html, in the format of census.html. The original census and its files are not touched.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import polars as pl

from little_helper import config, freeze, paths, store
from little_helper.collect.git import successful_runs

HERE = Path(__file__).parent
SET = "supplement"


def github_complete(project: config.Project, at: datetime) -> bool:
    """Every wanted crawl of every repository is finished and began at or after the freeze."""
    kinds = [k for k, want in (("prs", "github_prs"), ("issues", "github_issues")) if project.wants(want)]
    if not kinds:
        return False
    for repo in project.repos:
        if not repo.github:
            continue
        state = store.load_state(paths.state_dir("github", f"github.com/{repo.github}".lower() + ".json"))
        for kind in kinds:
            s = state.get(kind) or {}
            if not s.get("complete") or not s.get("watermark") or datetime.fromisoformat(s["watermark"]) < at:
                return False
    return True


def git_complete(project: config.Project, at: datetime) -> bool:
    runs = [successful_runs(r.key) for r in project.repos]
    return all(r and datetime.fromisoformat(json.loads((r[-1] / "meta.json").read_text())["cloned_at"]) >= at for r in runs)


def snapshot() -> dict:
    at = freeze.study_freeze().at
    projects = config.select(set_name=SET)
    missing = [p.id for p in projects if not git_complete(p, at)]
    if missing:
        raise SystemExit(f"{len(missing)} projects have no post-freeze Git history: {', '.join(missing[:10])}")
    return {"taken_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "projects": len(projects),
            "github_planned": sum(p.wants("github_prs") or p.wants("github_issues") for p in projects),
            "github_ready": [p.id for p in projects if github_complete(p, at)]}


def run(*command):
    print("+", " ".join(str(c) for c in command[:6]), "..." if len(command) > 6 else "", flush=True)
    subprocess.run([str(c) for c in command], check=True)


def selection_table(out: Path):
    """What the page's selection line shows for a single project."""
    pl.read_csv(paths.published_dir("selection", "supplement_candidates.csv"), infer_schema_length=None).select(
        "project", pl.col("track_label").alias("main_gate_path"), "t1_channels", "t2_channels",
        pl.col("commits_pre").alias("default_branch_commits_before_cutoff"),
    ).write_parquet(out / "project_selection.parquet")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("output", type=Path, help="scratch directory for tables and checkpoints")
    parser.add_argument("--html", type=Path, default=HERE / "public" / "supplement.html")
    parser.add_argument("--libraries", type=Path, default=Path("data/analysis"))
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--fresh", action="store_true", help="discard earlier checkpoints")
    parser.add_argument("--snapshot-only", action="store_true", help="record which projects are ready, then stop")
    args = parser.parse_args()
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    ready_file, base_checks = out / "ready.json", out / f".checkpoint-{freeze.study_freeze().name}"
    old = json.loads(ready_file.read_text()) if ready_file.exists() else {"github_ready": []}
    if args.fresh:
        for directory in (base_checks, out / "github-checkpoints", out / "pr-shape-checkpoints"):
            shutil.rmtree(directory, ignore_errors=True)
    snap = snapshot()
    new = sorted(set(snap["github_ready"]) - set(old["github_ready"]))
    for pid in new:  # computed earlier without its PRs
        (base_checks / f"{pid}.json").unlink(missing_ok=True)
    print(f"{snap['projects']} projects with Git history; GitHub complete for {len(snap['github_ready'])} of "
          f"{snap['github_planned']} ({len(new)} new)", flush=True)
    if args.snapshot_only:
        print("\n".join(snap["github_ready"]))
        return
    os.environ.setdefault("POLARS_MAX_THREADS", "3")
    lh = [sys.executable, "-m", "little_helper.cli", "normalize"]
    git_todo = [p.id for p in config.select(set_name=SET) if not paths.canonical_dir("commits", f"project={p.id}").exists()]
    github_todo = [p for p in snap["github_ready"] if p in new or
                   not paths.canonical_dir("change_proposals", f"project={p}").exists()]
    if git_todo:
        run(*lh, "git", *git_todo)
    if github_todo:
        run(*lh, "github", *github_todo)
    store.atomic_write_json(ready_file, snap)
    selection_table(out)
    common = ("--set", SET, "--github-ready", ready_file, "--workers", args.workers)
    run(sys.executable, HERE / "aggregate.py", out, *common)
    run(sys.executable, HERE / "followup_github.py", out, *common)
    run(sys.executable, HERE / "issue_activity.py", out, "--workers", args.workers)
    run(sys.executable, HERE / "pr_shape.py", out, "--base", out, *common)
    run(sys.executable, HERE / "render.py", out, "--edition", SET, "--output", args.html, "--libraries", args.libraries)


if __name__ == "__main__":
    main()
