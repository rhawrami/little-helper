"""Measure PR outcomes, reviewer participation, and accepted patch size at the census freeze."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import polars as pl

from aggregate import Census, write_atomic
from little_helper import freeze
from little_helper.classify.bots import is_bot_login
from pr_shape import classify, file_summary

START = datetime(2024, 12, 1, tzinfo=timezone.utc)
TABLES = ("change_proposals", "cp_events", "cp_reviews", "cp_comments", "cp_files")
PR_FIELDS = [
    "id", "author", "author_type", "author_is_bot", "created_at", "merged_at",
    "closed_at", "updated_at", "state", "title", "labels", "changed_files", "additions", "deletions",
]
FILE_FIELDS = [
    "parent_id", "path", "additions", "deletions", "is_vendored",
    "is_generated", "is_docs", "is_test", "is_build", "is_ci",
]
STATE_EVENTS = ("ClosedEvent", "ReopenedEvent", "MergedEvent")
METRICS = ("added", "deleted", "source_added", "source_deleted")


def year(column):
    return pl.col(column).dt.offset_by("1mo").dt.year().alias("period")


def normalize_prs(pr):
    return pr.with_columns(
        year("created_at"),
        (pl.col("created_at").dt.month() % 12).alias("slot"),
        pl.col("author").str.to_lowercase().alias("account"),
        pl.col("additions").cast(pl.Int64).alias("added"),
        pl.col("deletions").cast(pl.Int64).alias("deleted"),
        (pl.col("author_type").eq("User") & pl.col("author").is_not_null()
         & ~pl.col("author_is_bot").fill_null(False)).fill_null(False).alias("human"),
    )


def disposition(pr, state_changes, days):
    deadline = pl.col("created_at") + pl.duration(days=days)
    snapshots = pr.with_columns(deadline.alias("deadline"))
    if state_changes.height:
        last = (
            state_changes.join(snapshots.select("id", "created_at", "deadline"), on="id")
            .filter(pl.col("event_at").is_between(pl.col("created_at"), pl.col("deadline")))
            .sort("event_at", "type").group_by("id").last()
            .select("id", "event_at", "type")
        )
        snapshots = snapshots.join(last, on="id", how="left")
    else:
        snapshots = snapshots.with_columns(
            pl.lit(None, dtype=pl.Datetime("us", "UTC")).alias("event_at"),
            pl.lit(None, dtype=pl.String).alias("type"),
        )
    merged = pl.col("merged_at").is_between(pl.col("created_at"), pl.col("deadline")).fill_null(False)
    close_by_deadline = pl.col("closed_at").is_between(pl.col("created_at"), pl.col("deadline"))
    last_is_close = pl.col("type").eq("ClosedEvent")
    close_after_transition = close_by_deadline & (
        pl.col("event_at").is_null() | (pl.col("closed_at") > pl.col("event_at"))
    )
    return snapshots.select(
        "id",
        pl.when(merged | pl.col("type").eq("MergedEvent")).then(pl.lit("merged"))
        .when(last_is_close | close_after_transition).then(pl.lit("closed"))
        .otherwise(pl.lit("open")).alias(f"status{days}"),
    )


def contributors(history, pr):
    first = history.filter("human").group_by("account").agg(pl.col("created_at").min().alias("first"))
    counts = (
        pr.filter("human").group_by("period", "account").len("prs")
        .join(first, on="account", how="left", validate="m:1")
    )
    preexisting = counts.filter(pl.col("first") < START)
    both = preexisting.group_by("account").agg(pl.len().alias("periods")).filter(pl.col("periods")==2)
    same_people = preexisting.join(both.select("account"), on="account", how="semi")
    return (
        counts.group_by("period").agg(
            pl.len().alias("submitters"),
            (pl.col("first") < START).sum().alias("preexisting_submitters"),
            pl.col("prs").filter(pl.col("first") < START).sum().alias("preexisting_prs"),
            pl.col("prs").filter(pl.col("first") >= START).sum().alias("newer_account_prs"),
        ).join(same_people.group_by("period").agg(
            pl.len().alias("submitters_active_both"),
            pl.col("prs").sum().alias("prs_from_submitters_active_both"),
        ), on="period", how="left").fill_null(0)
    )


def review_work(read, pr):
    # Restrict the opening cohorts to PRs with the same full 30-day observation.
    pr = pr.filter(pl.col("slot") <= 10).select("id", "period", "created_at", "account")
    records = []
    for table, time in (("cp_reviews", "submitted_at"), ("cp_comments", "created_at")):
        predicate = (pl.col(time) >= START) & (pl.col("author_type") == "User")
        if table == "cp_reviews":
            predicate &= pl.col("state") != "PENDING"
        responses = read(table, ["parent_id", time, "author", "association"], predicate)
        if responses.is_empty():
            continue
        known = [a for a in responses["author"].drop_nulls().unique() if not is_bot_login(a, "User")]
        responses = (
            responses.filter(pl.col("author").is_in(known))
            .rename({"parent_id": "id", time: "responded_at"})
            .with_columns(pl.col("author").str.to_lowercase().alias("reviewer"))
            .join(pr, on="id", how="inner")
            .filter(
                pl.col("account").is_null() | (pl.col("reviewer") != pl.col("account")),
                (pl.col("responded_at")-pl.col("created_at")).is_between(pl.duration(days=0), pl.duration(days=30)),
            ).select(
                "id", "period", "reviewer", "association",
                pl.lit(table == "cp_reviews").alias("formal"),
                (pl.col("responded_at")-pl.col("created_at") <= pl.duration(days=7)).alias("in_7d"),
            )
        )
        records.append(responses)
    if not records:
        return pl.DataFrame(schema={"period": pl.Int32})
    actions = pl.concat(records)
    reviewers = actions.group_by("period", "reviewer").len("actions")
    return actions.group_by("period").agg(
        pl.col("id").filter("in_7d").n_unique().alias("prs_responded_7d"),
        pl.col("id").n_unique().alias("prs_responded_30d"),
        pl.len().alias("response_actions_30d"),
        pl.col("formal").sum().alias("formal_reviews_30d"),
        pl.col("reviewer").n_unique().alias("responders_30d"),
        pl.col("reviewer").filter("formal").n_unique().alias("formal_reviewers_30d"),
        pl.col("association").is_in(["OWNER", "MEMBER", "COLLABORATOR"]).sum().alias("member_actions_30d"),
    ).join(reviewers.group_by("period").agg(
        pl.col("actions").top_k(5).sum().alias("top_five_response_actions_30d"),
    ), on="period", how="left")


def patch_profile(read, pr, cutoff):
    pr = pr.filter("human")
    files = read("cp_files", FILE_FIELDS, pl.col("parent_id").is_in(pr["id"].implode()))
    file_fields = (
        "observed_files", "files_with_sizes", "observed_added", "observed_deleted",
        "source_added", "source_deleted", "categories",
    )
    if files.height:
        pr = pr.join(file_summary(files), on="id", how="left", validate="1:1")
    else:
        pr = pr.with_columns(
            *[pl.lit(None, dtype=pl.Int64).alias(name) for name in file_fields],
            pl.lit(None, dtype=pl.String).alias("single_category"),
        )
    reconciled = (
        (pl.col("changed_files") == pl.col("files_with_sizes").fill_null(0))
        & (pl.col("added") == pl.col("observed_added").fill_null(0))
        & (pl.col("deleted") == pl.col("observed_deleted").fill_null(0))
    )
    with_paths = pr.with_columns(
        (pl.col("changed_files") == pl.col("observed_files").fill_null(0)).alias("complete_paths"),
        pl.when(reconciled).then(pl.col("source_added").fill_null(0)).alias("source_added"),
        pl.when(reconciled).then(pl.col("source_deleted").fill_null(0)).alias("source_deleted"),
    ).with_columns(
        pl.when(pl.col("complete_paths") & (pl.col("categories") == 1)
                & (pl.col("single_category") != "Other path"))
        .then(pl.col("single_category")).alias("path_hint"),
    )
    types = [classify(title, labels, hint)[0] for title, labels, hint
             in with_paths.select("title", "labels", "path_hint").iter_rows()]
    return with_paths.select(
        "period", "slot", "status30", "status90", *METRICS,
        (pl.col("updated_at") < cutoff).fill_null(False).alias("snapshot_updated_before_freeze"),
    ).with_columns(pl.Series("type", types, dtype=pl.String))


def analyze(census, project, cutoff):
    with TemporaryDirectory(prefix="lh-pr-outcomes-") as temporary:
        def read(table, columns, predicate=None):
            return census.read(project, table, columns, Path(temporary), predicate)

        history = normalize_prs(read("change_proposals", PR_FIELDS, pl.col("created_at") < cutoff))
        pr = history.filter(pl.col("created_at") >= START)
        if pr.is_empty():
            return pl.DataFrame(), pl.DataFrame()
        events = read(
            "cp_events", ["parent_id", "type", "created_at"],
            (pl.col("created_at") >= START) & pl.col("type").is_in(STATE_EVENTS),
        )
        changes = events.rename({"parent_id": "id", "created_at": "event_at"}) if events.height else events
        for days in (30, 90):
            pr = pr.join(disposition(pr, changes, days), on="id", how="left", validate="1:1")
        counts = pr.group_by("period").agg(
            pl.len().alias("prs"),
            (pl.col("slot") <= 10).sum().alias("dec_oct_prs"),
            (pl.col("slot") <= 8).sum().alias("dec_aug_prs"),
            *[(pl.col(f"status{days}").eq(status) & (pl.col("slot") <= through)).sum()
              .alias(f"dec_{month}_{status}_{days}d")
              for days, through, month in [(30, 8, "aug"), (30, 10, "oct"), (90, 8, "aug")]
              for status in ["merged", "closed", "open"]],
        )
        counts = counts.join(contributors(history, pr), on="period", how="left")
        counts = counts.join(review_work(read, pr), on="period", how="left").fill_null(0)
        patches = patch_profile(read, pr, cutoff)
        return counts.with_columns(pl.lit(project).alias("project")), patches.with_columns(
            pl.lit(project).alias("project"),
        )


def merged_patch_sizes(patches):
    return (
        patches.filter(pl.col("slot") <= 8, pl.col("status90") == "merged")
        .group_by("project", "period").agg(
            pl.len().alias("prs"),
            pl.col("source_added").count().alias("source_coverage"),
            *[(pl.col(prefix + "added") + pl.col(prefix + "deleted")).median().alias(prefix + "churn_median")
              for prefix in ("", "source_")],
            *[(pl.col(prefix + "added") - pl.col(prefix + "deleted")).median().alias(prefix + "net_median")
              for prefix in ("", "source_")],
            *[(pl.col(prefix + "added").sum() / pl.col(prefix + "deleted").sum()).alias(prefix + "ratio")
              for prefix in ("", "source_")],
            *[(pl.col(prefix + "added").sum() - pl.col(prefix + "deleted").sum()).alias(prefix + "net_sum")
              for prefix in ("", "source_")],
        ).sort("project", "period")
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path, help="Local scratch directory for private checkpoints")
    parser.add_argument("--data", type=Path, default=Path("analysis/census/public"))
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--projects", nargs="+")
    args = parser.parse_args()

    meta = pl.read_parquet(args.data / "projects.parquet").filter("fixed_cohort", "github_prs")
    ids = args.projects or meta["project"].to_list()
    args.scratch.mkdir(exist_ok=True, parents=True)
    checkpoint = args.scratch / "pr-checkpoints"
    checkpoint.mkdir(exist_ok=True)
    cutoff = freeze.study_freeze().at
    if cutoff != datetime(2026, 12, 1, tzinfo=timezone.utc):
        raise ValueError("Comparison windows assume the December 2026 study freeze.")
    census = Census(args.workers, TABLES)

    def process(project):
        patch_path = checkpoint / f"{project}.parquet"
        count_path = checkpoint / f"{project}-counts.parquet"
        if patch_path.exists() and count_path.exists():
            return
        counts, patches = analyze(census, project, cutoff)
        write_atomic(patches, patch_path)
        write_atomic(counts, count_path)

    failures = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(process, project): project for project in ids}
        for n, future in enumerate(as_completed(futures), 1):
            try:
                future.result()
            except Exception as exc:
                failures.append(futures[future])
                details = str(exc).splitlines()[0] if isinstance(exc, pl.exceptions.PolarsError) else ""
                print(f"Failed {futures[future]}: {type(exc).__name__} {details}", flush=True)
            if n % 50 == 0 or n == len(ids):
                print(f"PR outcomes: {n}/{len(ids)} processed, {len(failures)} failed", flush=True)

    if failures:
        raise SystemExit(1)
    counts = [pl.read_parquet(checkpoint / f"{project}-counts.parquet") for project in ids]
    write_atomic(pl.concat([frame for frame in counts if frame.height], how="diagonal_relaxed")
                 .sort("project", "period"), args.scratch / "pr_outcomes_project_period.parquet")
    patch_files = [checkpoint / f"{project}.parquet" for project in ids]
    scans = [scan for path in patch_files if len((scan := pl.scan_parquet(path)).collect_schema())]
    if scans:
        write_atomic(merged_patch_sizes(pl.concat(scans)).collect(), args.scratch / "merged_patch_size_project_period.parquet")


if __name__ == "__main__":
    main()
