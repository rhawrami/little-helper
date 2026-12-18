"""Embed the aggregate Parquets and pinned Plot libraries into one offline HTML file."""

import argparse
import base64
from datetime import date, datetime
import gzip
from html import escape
import json
from pathlib import Path

import polars as pl

from little_helper import freeze
from publish import PR_SHAPE, check_public, project_selection

ORIGINAL = ("projects", "project_month", "assisted_by_tool_month", "project_selection")
FOLLOWUP = (
    "projects", "git_contributor_month", "github_account_month", "pr_issue_month",
    "commit_issue_month", "patch_tenure_month", "patch_directory_month",
    "epoch_linux_comparison", "agent_file_adoption", "policy_events",
    "matched_policy_events", "policy_event_month", "policy_event_summary", "policy_case_month",
)
PROJECT_FILTERS = ("project", "name", "fixed_cohort", "github_prs", "github_issues",
                   "genre", "stack", "ecosystem", "age_at_baseline", "regime")
REVIEW_METRICS = ("prs_opened", "prs_merged", "prs_mature_7d", "prs_response_7d",
                  "prs_mature_30d", "prs_merged_30d", "prs_closed_30d", "prs_marked", "issues_opened")
ISSUE_OUTCOMES = ("issues_closed", "issues_completed", "issues_not_planned", "issues_mature_30d",
                  "issues_closed_30d")
ACCOUNT_METRICS = ("opened_first_account", "opened_returning_account", "opened_bot", "opened_unknown_account",
                   "first_issue_accounts")
LINK_METRICS = ("eligible_prs", "archived_text", "prior_issue_mention", "prior_issue_close_intent")
MONTHLY_KEY = ("project", "month")
CASES = ("httpd", "lapack", "ffmpeg", "nodejs", "boost")
CASE_FIELDS = ("commits", "bot_commits", "visible_ai", "assisted_ai", "prs_opened")
REPORTS = {
    "census.html": ("Commit census", (("filters", "Filters"), ("coverage", "Project coverage"), ("activity", "Activity"),
        ("contributors", "Contributors"), ("assistance", "AI attribution"), ("review", "Review"),
        ("shipping", "Files and releases"), ("projects", "Projects"), ("methods", "Methods"), ("downloads", "Data"))),
    "review.html": ("PRs and issues", (("filters", "Filters"), ("activity", "Activity"), ("response", "Response"),
        ("contributors", "Contributors"), ("issue-links", "Issue links"), ("growth", "Growth"),
        ("projects", "Projects"), ("methods", "Methods"), ("downloads", "Data"))),
    "pr-shape.html": ("PR size and type", (("filters", "Filters"), ("sizes", "Size trends"),
        ("comparison", "Comparisons"), ("author-cohorts", "Contributor cohorts"), ("methods", "Methods"), ("data", "Data"))),
    "followup.html": ("Contributors and policies", (("filters", "Filters"), ("linux", "Linux and Epoch"),
        ("entry", "New contributors"), ("prior", "Prior issues"), ("policy", "Policy changes"),
        ("methods", "Methods"), ("downloads", "Data"))),
    "cases.html": ("Case studies", (("filters", "Filters"), ("activity", "Activity"), ("attribution", "Attribution"),
        ("entry", "New authors"), ("annual", "Annual comparison"))),
}


def compact(frame):
    return {"columns": frame.columns, "rows": frame.rows()}


def encode(value):
    def date_iso(item):
        if isinstance(item, (date, datetime)):
            return item.isoformat()
        raise TypeError(type(item))

    return json.dumps(value, default=date_iso, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).replace("<", "\\u003c")


def review_tables(data):
    def read(table, columns):
        return pl.read_parquet(data / f"{table}.parquet", columns=columns)

    projects = read("projects", PROJECT_FILTERS)
    months = read("project_month", (*MONTHLY_KEY, *REVIEW_METRICS))
    outcomes = read("issue_outcome_month", (*MONTHLY_KEY, *ISSUE_OUTCOMES))
    accounts = read("github_account_month", (*MONTHLY_KEY, *ACCOUNT_METRICS))
    links = (read("pr_issue_month", (*MONTHLY_KEY, "cohort", *LINK_METRICS))
             .filter(pl.col("cohort").is_in(["first", "returning"]))
             .group_by(MONTHLY_KEY).agg(pl.col(*LINK_METRICS).sum()))
    months = (months.join(outcomes, on=MONTHLY_KEY, how="left", validate="1:1")
              .join(accounts, on=MONTHLY_KEY, how="left", validate="1:1")
              .join(links, on=MONTHLY_KEY, how="left", validate="1:1"))
    # The account panel is sparse. An omitted row contributes zero only where that venue is observed.
    months = months.with_columns(
        *[pl.when(pl.col("prs_opened").is_not_null()).then(pl.col(key).fill_null(0)).alias(key)
          for key in ACCOUNT_METRICS[:-1]],
        pl.when(pl.col("issues_opened").is_not_null()).then(pl.col("first_issue_accounts").fill_null(0))
        .alias("first_issue_accounts"),
    ).sort(MONTHLY_KEY)
    check_public(projects, "review projects")
    check_public(months, "review project months")
    return {"projects": compact(projects), "project_month": compact(months)}


def case_tables(data):
    fields = {"projects": ("project", "name"), "project_month": (*MONTHLY_KEY, *CASE_FIELDS),
              "git_contributor_month": (*MONTHLY_KEY, "new_alias")}
    return {name: compact(pl.read_parquet(data / f"{name}.parquet", columns=columns)
                          .filter(pl.col("project").is_in(CASES))) for name, columns in fields.items()}


def report_navigation(filename):
    attributes = {filename: ' aria-current="page"'}
    links = "".join(
        f'<a href="{name}"{attributes.get(name, "")}>{escape(label)}</a>'
        for name, (label, _) in REPORTS.items()
    )
    sections = "".join(f'<a href="#{key}">{escape(label)}</a>' for key, label in REPORTS[filename][1])
    header = ('<a class="skip-link" href="#filters">Skip to report filters</a>'
              '<div class="report-bar"><div class="report-shell"><a class="report-wordmark" href="census.html">Little Helper</a>'
              f'<nav aria-label="Reports">{links}</nav></div></div>')
    return header, f'<nav class="section-nav" aria-label="On this page">{sections}</nav>'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--libraries", type=Path)
    report = parser.add_mutually_exclusive_group()
    report.add_argument("--followup", action="store_true")
    report.add_argument("--pr-shape", action="store_true")
    report.add_argument("--review", action="store_true")
    report.add_argument("--cases", action="store_true")
    args = parser.parse_args()
    filename = ("cases.html" if args.cases else "review.html" if args.review else "pr-shape.html" if args.pr_shape
                else "followup.html" if args.followup else "census.html")
    output = args.output or args.data / filename
    files = ["d3-7.9.0.min.js", "plot-0.6.19.min.js"]
    libraries = "\n".join(((args.libraries or args.data) / name).read_text() for name in files)
    if "</script" in libraries.lower():
        raise ValueError("Unexpected script closing tag in downloaded libraries")
    payload = {"freeze": freeze.study_freeze().at.date().isoformat()}
    tables = (() if args.review or args.cases else ("projects", *PR_SHAPE[:3], "pr_size_project_year_by_cohort") if args.pr_shape
              else FOLLOWUP if args.followup else ORIGINAL)
    if args.review:
        payload.update(review_tables(args.data))
    if args.cases:
        payload.update(case_tables(args.data))
    for name in tables:
        source = args.data / f"{name}.parquet"
        frame = (project_selection(args.data) if name == "project_selection" and not source.exists()
                 else pl.read_parquet(source))
        if args.pr_shape and name.startswith("pr_shape_"):
            needed = {"project", "quarter", "cohort", "segment", "type", "window", "marker",
                      "prs", "descriptions_observed", "reconciled_source_diffs"}
            frame = frame.select([key for key in frame.columns if key in needed or key.endswith(("_p50","_p90"))])
        payload[name] = compact(frame)
    template_name = filename if filename != "census.html" else "index.html"
    directory = Path(__file__).parent
    template = (directory / template_name).read_text()
    navigation, sections = report_navigation(filename)
    script = (directory / "report.js").read_text()
    if "</script" in script.lower():
        raise ValueError("Unexpected script closing tag in report.js")
    html = (template.replace("<!--REPORT STYLE-->", f"<style>{(directory / 'report.css').read_text()}</style>", 1)
            .replace("<!--REPORT NAV-->", navigation, 1)
            .replace("<!--SECTION NAV-->", sections, 1)
            .replace("<!--LIBRARIES-->", f"<script>{libraries}</script>\n<script>{script}</script>", 1))
    payload_bytes = gzip.compress(encode(payload).encode(), mtime=0)
    html = html.replace("<!--REPORT DATA-->", base64.b64encode(payload_bytes).decode(), 1)
    output.write_text(html)
    print(f"Wrote {output} ({output.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
