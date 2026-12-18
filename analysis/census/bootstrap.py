"""Run a paired project bootstrap using local census aggregates."""

from __future__ import annotations

import argparse
from pathlib import Path
from random import Random
from statistics import mean, median, quantiles

import polars as pl

from aggregate import write_atomic

PERIODS = (2025, 2026)
RESAMPLES = 2_000
SEED = 20261217
LARGEST = 10
MIN_PRS = 30


def pair_periods(frame, projects, columns):
    paired = projects
    for period in PERIODS:
        values = frame.filter(pl.col("period") == period).select(
            "project", *[pl.col(name).alias(f"{name}_{period}") for name in columns],
        )
        paired = paired.join(values, on="project", how="left", validate="1:1")
    return paired


def newcomer_growth(rows):
    previous, latest = map(sum, zip(*rows))
    return 100 * (latest / previous - 1) if previous else None


def pooled_open_change(rows):
    open_previous, total_previous, open_latest, total_latest = map(sum, zip(*rows))
    if not total_previous or not total_latest:
        return None
    return 100 * (open_latest / total_latest - open_previous / total_previous)


def established_projects(public):
    metadata = pl.read_parquet(public / "projects.parquet", columns=["project", "fixed_cohort", "github_prs"])
    selection = pl.read_parquet(
        public / "project_selection.parquet", columns=["project", "pre_cutoff_debian_dependency_signal"],
    ).with_columns(pl.col("pre_cutoff_debian_dependency_signal").is_in(["high", "dominant"]).alias("debian"))
    return metadata.filter("fixed_cohort").join(
        selection.select("project", "debian"), on="project", validate="1:1",
    )


def git_samples(public, projects):
    authors = pl.read_parquet(
        public / "git_contributor_month.parquet", columns=["project", "month", "new_alias"],
    ).with_columns(pl.col("month").dt.offset_by("1mo").dt.year().alias("period"))
    counts = (
        authors.filter(pl.col("period").is_in(PERIODS))
        .group_by("project", "period").agg(pl.col("new_alias").sum())
    )
    prior_commits = (
        pl.read_parquet(public / "project_month.parquet", columns=["project", "month", "commits"])
        .filter(pl.col("month").dt.offset_by("1mo").dt.year() == PERIODS[0])
        .group_by("project").agg(pl.col("commits").sum().alias("baseline_volume"))
    )
    return pair_periods(counts, projects, ["new_alias"]).join(
        prior_commits, on="project", how="left", validate="1:1",
    ).fill_null(0)


def pr_samples(analysis, projects):
    columns = ["dec_aug_prs", "dec_aug_open_90d"]
    outcome = pl.read_parquet(analysis / "pr_outcomes_project_period.parquet", columns=["project", "period", *columns])
    return pair_periods(outcome, projects.filter("github_prs"), columns).fill_null(0).with_columns(
        pl.col("dec_aug_prs_2025").alias("baseline_volume"),
    )


def merged_samples(analysis, projects):
    columns = ["prs", "churn_median"]
    patches = pl.read_parquet(analysis / "merged_patch_size_project_period.parquet", columns=["project", "period", *columns])
    return pair_periods(patches, projects, columns).filter(
        pl.col("prs_2025") >= MIN_PRS,
        pl.col("prs_2026") >= MIN_PRS,
    ).with_columns((pl.col("churn_median_2026") - pl.col("churn_median_2025")).alias("size_change"))


def largest(frame):
    return frame.sort(["baseline_volume", "project"], descending=[True, False]).head(LARGEST)


def resample(frame, value_columns, statistic, iterations, seed):
    rows = frame.sort("project").select(value_columns).rows()
    if not rows or any(any(value is None for value in row) for row in rows):
        raise ValueError("Bootstrap needs at least one project and complete metric values")
    sample_size = len(rows)
    observed = statistic(rows)
    if observed is None:
        raise ValueError("The observed sample has a zero denominator")
    random = Random(seed)
    draws = [statistic(random.choices(rows, k=sample_size)) for _ in range(iterations)]
    valid = [value for value in draws if value is not None]
    if len(valid) < 2:
        raise ValueError("Too few bootstrap draws have a nonzero denominator")
    # Forty equal-probability bins put the first and last cutpoints at 2.5% and 97.5%.
    cutpoints = quantiles(valid, n=40, method="inclusive")
    return {
        "projects": sample_size,
        "estimate": observed,
        "bootstrap_median": median(valid),
        "lower_95": cutpoints[0],
        "upper_95": cutpoints[-1],
        "increase_draws": sum(value > 0 for value in valid),
        "decrease_draws": sum(value < 0 for value in valid),
        "zero_draws": sum(value == 0 for value in valid),
        "undefined_draws": iterations - len(valid),
        "direction_flips": sum(value * observed < 0 for value in valid),
    }, draws


def mean_project_change(rows):
    return mean(change for change, in rows)


def median_project_change(rows):
    return median(change for change, in rows)


def bootstrap(public, analysis, iterations, seed):
    projects = established_projects(public)
    git = git_samples(public, projects)
    prs = pr_samples(analysis, projects)
    equal_weight = prs.filter(
        pl.col("dec_aug_prs_2025") >= MIN_PRS,
        pl.col("dec_aug_prs_2026") >= MIN_PRS,
    ).with_columns(
        (100 * (
            pl.col("dec_aug_open_90d_2026") / pl.col("dec_aug_prs_2026")
            - pl.col("dec_aug_open_90d_2025") / pl.col("dec_aug_prs_2025")
        )).alias("rate_change"),
    )
    size = merged_samples(analysis, projects)

    git_largest = largest(git)
    pr_largest = largest(prs)
    specs = [
        ("new_git_authors_growth", "percent", git, git_largest,
         ["new_alias_2025", "new_alias_2026"], newcomer_growth),
        ("open_90_days_pooled_change", "percentage points", prs, pr_largest,
         ["dec_aug_open_90d_2025", "dec_aug_prs_2025", "dec_aug_open_90d_2026", "dec_aug_prs_2026"], pooled_open_change),
        ("open_90_days_equal_project_change", "percentage points", equal_weight, pr_largest,
         ["rate_change"], mean_project_change),
        ("merged_pr_size_median_project_change", "lines", size, pr_largest,
         ["size_change"], median_project_change),
    ]

    summary = []
    draws = []
    for metric, unit, frame, exclusions, columns, statistic in specs:
        subsets = {
            "Established cohort": frame,
            "Already high or dominant in Debian in 2022": frame.filter("debian"),
            "Excluding the 10 largest by baseline activity": frame.join(
                exclusions.select("project"), on="project", how="anti",
            ),
        }
        for cohort, subset in subsets.items():
            result, estimates = resample(subset, columns, statistic, iterations, seed)
            labels = {"metric": metric, "unit": unit, "cohort": cohort}
            summary.append({**labels, **result, "resamples": iterations, "seed": seed})
            draws.extend({**labels, "draw": i, "estimate": value} for i, value in enumerate(estimates, start=1))

    exclusions = pl.concat([
        git_largest.select("project", "baseline_volume").with_columns(pl.lit("prior-year commits").alias("rank_by")),
        pr_largest.select("project", "baseline_volume").with_columns(pl.lit("prior December–August PR openings").alias("rank_by")),
    ], how="vertical_relaxed")
    return pl.DataFrame(summary), pl.DataFrame(draws), exclusions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("analysis", type=Path, help="Local PR follow-up aggregate directory")
    parser.add_argument("--public", type=Path, default=Path("analysis/census/public"))
    parser.add_argument("--iterations", type=int, default=RESAMPLES)
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    if args.iterations < 2:
        parser.error("--iterations must be at least 2")
    summary, draws, exclusions = bootstrap(args.public, args.analysis, args.iterations, args.seed)
    summary.write_csv(args.analysis / "paired_project_bootstrap_summary.csv")
    write_atomic(draws, args.analysis / "paired_project_bootstrap_draws.parquet")
    exclusions.write_csv(args.analysis / "paired_project_bootstrap_exclusions.csv")
    print(summary.select(
        "metric", "cohort", "projects", "estimate", "lower_95", "upper_95", "direction_flips", "zero_draws",
    ))


if __name__ == "__main__":
    main()
