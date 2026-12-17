"""Embed the aggregate Parquets and pinned Plot libraries into one offline HTML file."""

import argparse
import base64
from datetime import date, datetime
import gzip
import json
from pathlib import Path

import polars as pl

from little_helper import freeze
from publish import PR_SHAPE

ORIGINAL = ("projects", "project_month", "assisted_by_tool_month")
FOLLOWUP = (
    "projects", "git_contributor_month", "github_account_month", "pr_issue_month",
    "commit_issue_month", "patch_tenure_month", "patch_directory_month",
    "epoch_linux_comparison", "agent_file_adoption", "policy_events",
    "matched_policy_events", "policy_event_month", "policy_event_summary", "policy_case_month",
)


def compact(frame):
    return {"columns": frame.columns, "rows": frame.rows()}


def encode(value):
    def date_iso(item):
        if isinstance(item, (date, datetime)):
            return item.isoformat()
        raise TypeError(type(item))

    return json.dumps(value, default=date_iso, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).replace("<", "\\u003c")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--libraries", type=Path)
    report = parser.add_mutually_exclusive_group()
    report.add_argument("--followup", action="store_true")
    report.add_argument("--pr-shape", action="store_true")
    args = parser.parse_args()
    filename = "pr-shape.html" if args.pr_shape else "followup.html" if args.followup else "census.html"
    output = args.output or args.data / filename
    files = ["d3-7.9.0.min.js", "plot-0.6.19.min.js"]
    libraries = "\n".join(((args.libraries or args.data) / name).read_text() for name in files)
    if "</script" in libraries.lower():
        raise ValueError("Unexpected script closing tag in downloaded libraries")
    payload = {"freeze": freeze.study_freeze().at.date().isoformat()}
    tables = ("projects", *PR_SHAPE[:3]) if args.pr_shape else FOLLOWUP if args.followup else ORIGINAL
    for name in tables:
        frame = pl.read_parquet(args.data / f"{name}.parquet")
        if args.pr_shape and name.startswith("pr_shape_"):
            needed = {"project", "quarter", "cohort", "segment", "type", "window", "marker",
                      "prs", "descriptions_observed", "reconciled_source_diffs"}
            frame = frame.select([key for key in frame.columns if key in needed or key.endswith(("_p50","_p90"))])
        payload[name] = compact(frame)
    template_name = "pr-shape.html" if args.pr_shape else "followup.html" if args.followup else "index.html"
    template = (Path(__file__).parent / template_name).read_text()
    html = template.replace("<!--LIBRARIES-->", f"<script>{libraries}</script>", 1)
    payload_bytes = gzip.compress(encode(payload).encode(), mtime=0)
    html = html.replace("<!--REPORT DATA-->", base64.b64encode(payload_bytes).decode(), 1)
    output.write_text(html)
    print(f"Wrote {output} ({output.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
