"""Build aggregate GitHub issue outcomes at the census freeze."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
import tempfile

import polars as pl

from aggregate import Census, PR_START, month, write_atomic
from little_helper import freeze
from publish import check_public

ISSUE_FIELDS = ("created_at", "closed_at", "state_reason")
OUTCOMES = ("issues_closed", "issues_completed", "issues_not_planned", "issues_mature_30d",
            "issues_closed_30d")


def summarize_issues(issues: pl.DataFrame, at: datetime) -> pl.DataFrame:
    issues = (issues.with_columns(pl.col("created_at", "closed_at").cast(pl.Datetime("us", "UTC")),
                                  pl.col("state_reason").cast(pl.String))
              .filter(pl.col("created_at").is_between(PR_START, at, closed="left")))
    created, closed = pl.col("created_at"), pl.col("closed_at")
    valid_close = ((closed >= created) & (closed < at)).fill_null(False)
    mature = created + pl.duration(days=30) < at
    cohorts = issues.group_by(month("created_at").alias("month")).agg(
        pl.len().alias("issues_opened"),
        mature.sum().alias("issues_mature_30d"),
        (mature & valid_close & (closed <= created + pl.duration(days=30))).sum()
        .alias("issues_closed_30d"),
    )
    closures = issues.filter(valid_close).group_by(month("closed_at").alias("month")).agg(
        pl.len().alias("issues_closed"),
        (pl.col("state_reason") == "COMPLETED").sum().alias("issues_completed"),
        (pl.col("state_reason") == "NOT_PLANNED").sum().alias("issues_not_planned"),
    )
    return cohorts.join(closures, on="month", how="full", coalesce=True).fill_null(0)


def project_outcomes(census, project, panel, at):
    with tempfile.TemporaryDirectory(prefix="lh-issue-activity-") as tmp:
        issues = census.read(project, "issues", list(ISSUE_FIELDS), Path(tmp))
    summary = summarize_issues(issues, at)
    expected = panel.select("month", "issues_opened")
    actual = summary.select("month", "issues_opened")
    reconciled = expected.join(actual, on="month", how="full", coalesce=True, suffix="_archive")
    if reconciled.filter(pl.col("issues_opened").fill_null(0) != pl.col("issues_opened_archive").fill_null(0)).height:
        raise ValueError(f"{project}: issue openings differ from the frozen census")
    return panel.select("project", "month").join(summary.select("month", *OUTCOMES), on="month", how="left").fill_null(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, help="Directory containing the frozen project-month Parquet")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--workers", type=int, default=12)
    args = parser.parse_args()
    at = freeze.study_freeze().at
    panel = pl.read_parquet(args.data / "project_month.parquet", columns=["project", "month", "issues_opened"])
    observed = panel.filter(pl.col("issues_opened").is_not_null()).partition_by("project", as_dict=True)
    census = Census(args.workers, tables=("issues",))
    available = census.inventory["issues"]
    missing = [p for (p,), rows in observed.items() if p not in available and rows["issues_opened"].sum() > 0]
    if missing:
        raise ValueError(f"{len(missing)} projects have issue openings but no archived partition")
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        tasks = [pool.submit(project_outcomes, census, p, rows, at)
                 for (p,), rows in observed.items() if p in available]
        results = []
        for i, task in enumerate(as_completed(tasks), 1):
            results.append(task.result())
            if i % 200 == 0:
                print(f"Reconciled {i:,} of {len(tasks):,} issue partitions", flush=True)
    data = pl.concat(results).sort("project", "month")
    check_public(data, "issue_outcome_month")
    output = args.output or args.data / "issue_outcome_month.parquet"
    write_atomic(data, output)
    print(f"Wrote {len(results):,} projects and {data.height:,} project-months")


if __name__ == "__main__":
    main()
