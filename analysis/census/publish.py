"""Stage approved aggregate datasets for publishing in this repository."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import shutil

import polars as pl

from aggregate import write_atomic

BASE = ("projects", "project_month", "group_period", "group_growth", "assisted_by_tool_month")
FOLLOWUP = (
    "git_contributor_month", "patch_tenure_month", "patch_directory_month", "github_account_month",
    "pr_issue_month", "commit_issue_month", "agent_file_adoption", "policy_events",
    "policy_event_month", "policy_event_summary", "policy_case_month", "matched_policy_events", "policy_event_controls",
)
PR_SHAPE = ("pr_shape_project_quarter", "pr_shape_census_quarter", "pr_shape_comparison", "pr_shape_project_year")
PRIVATE_FIELDS = {"author", "login", "email", "identity", "person", "body", "message", "content", "excerpt",
                  "evidence", "identity_id", "bucket", "endpoint", "credential", "token"}
PRIVATE_TEXT = re.compile(
    r"s3://|digitaloceanspaces\.com|(?:aws_secret_access_key|aws_access_key_id)\b"
    r"|[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}", re.I
)


def check_public(frame, name):
    if PRIVATE_FIELDS.intersection(frame.columns):
        raise ValueError(f"{name}: private column present")
    for col, dtype in frame.schema.items():
        if dtype == pl.String:
            if any(PRIVATE_TEXT.search(s) for s in frame[col].unique().drop_nulls()):
                raise ValueError(f"{name}: private-looking value in {col}")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base",type=Path)
    parser.add_argument("followup",type=Path)
    parser.add_argument("epoch_csv",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--pr-shape",type=Path)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    products = [(args.base,BASE),(args.followup,FOLLOWUP)]
    if args.pr_shape:
        products.append((args.pr_shape,PR_SHAPE))
    for path, names in products:
        for name in names:
            source=path/f"{name}.parquet"
            check_public(pl.read_parquet(source),name)
            shutil.copyfile(source,args.output/source.name)
    epoch = pl.read_csv(args.epoch_csv,try_parse_dates=True).rename({"date":"month","value":"epoch"})
    ours=(pl.read_parquet(args.followup/"git_contributor_month.parquet").filter(pl.col("project")=="linux")
          .select("month","new_email","new_alias"))
    comparison=epoch.join(ours,on="month",how="full",coalesce=True).sort("month")
    check_public(comparison,"epoch_linux_comparison")
    write_atomic(comparison,args.output/"epoch_linux_comparison.parquet")
    print(f"Privacy checks passed for {sum(len(names) for _,names in products)+1} public aggregate datasets.")


if __name__=="__main__":
    main()
