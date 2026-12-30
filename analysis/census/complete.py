"""Build public/complete.html: the original census and the supplement together.

    uv run --frozen python analysis/census/complete.py data/analysis/census-2026-12 \\
        data/analysis/supplement-2026-12 data/analysis/complete-2026-12

Reads the two sets' finished tables and checkpoints; only the supplement's contributor history, which its
own build skips, is computed here. Policy and agent-file tables exist for the original census only.
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

import polars as pl

from little_helper import config
from pr_shape import outputs
from publish import project_selection

HERE = Path(__file__).parent
PUBLIC = HERE / "public"


def both(first: Path, second: Path, out: Path, name: str):
    """One table holding both sets' rows. The sets share no project."""
    frames = [pl.read_parquet(path / f"{name}.parquet") for path in (first, second)]
    shared = set(frames[0]["project"]) & set(frames[1]["project"])
    if shared:
        raise ValueError(f"{name}: {len(shared)} projects are in both sets")
    pl.concat(frames, how="diagonal_relaxed").write_parquet(out / f"{name}.parquet")


def run(*command):
    subprocess.run([str(c) for c in command], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("census", type=Path, help="scratch directory of the census build")
    parser.add_argument("supplement", type=Path, help="scratch directory of the supplement build")
    parser.add_argument("output", type=Path)
    parser.add_argument("--libraries", type=Path, default=Path("data/analysis"))
    args = parser.parse_args()
    census, supplement, out = args.census, args.supplement, args.output
    out.mkdir(parents=True, exist_ok=True)
    followup = census / "followup"

    for name in ("project_month", "assisted_by_tool_month"):
        both(census, supplement, out, name)
    for name in ("github_account_month", "pr_issue_month", "commit_issue_month"):
        both(followup, supplement, out, name)
    both(PUBLIC, supplement, out, "issue_outcome_month")
    # "panel" is dropped so combined PR figures count every project, not only the supplement's main groups.
    pl.concat([pl.read_parquet(p / "projects.parquet") for p in (census, supplement)],
              how="diagonal_relaxed").drop("panel").write_parquet(out / "projects.parquet")
    columns = ["project", "main_gate_path", "t1_channels", "t2_channels", "default_branch_commits_before_cutoff"]
    pl.concat([project_selection(census).select(columns),
               pl.read_parquet(supplement / "project_selection.parquet").select(columns)],
              how="vertical_relaxed").write_parquet(out / "project_selection.parquet")

    for name in ("agent_file_adoption", "policy_events", "matched_policy_events", "policy_event_month",
                 "policy_event_summary", "policy_case_month"):
        shutil.copyfile(followup / f"{name}.parquet", out / f"{name}.parquet")
    shutil.copyfile(PUBLIC / "epoch_linux_comparison.parquet", out / "epoch_linux_comparison.parquet")

    shutil.copytree(followup / "git-checkpoints", out / "git-checkpoints", dirs_exist_ok=True)
    ids = [*config.set_members("census"), *config.set_members("supplement")]
    run(sys.executable, HERE / "followup_git.py", out, "--linux-mailmap", followup / "linux.mailmap",
        "--workers", 6, "--projects", *ids)

    checkpoints = [*(census / "pr-shape" / "pr-shape-checkpoints").glob("*.parquet"),
                   *(supplement / "pr-shape-checkpoints").glob("*.parquet")]
    outputs(checkpoints, out, out)
    run(sys.executable, HERE / "render.py", out, "--edition", "complete",
        "--output", PUBLIC / "complete.html", "--libraries", args.libraries)


if __name__ == "__main__":
    main()
