"""Build the census reports, their aggregate data and the Plot libraries into one offline HTML file."""

import argparse
import base64
from datetime import date, datetime, timedelta
import gzip
import hashlib
from html import escape
import json
import re
from pathlib import Path

import polars as pl

from little_helper import freeze, paths
from publish import PR_SHAPE, check_public, project_selection

ORIGINAL = ("projects", "project_month", "assisted_by_tool_month", "project_selection")
FOLLOWUP = (
    "projects", "git_contributor_month", "github_account_month", "pr_issue_month",
    "commit_issue_month", "patch_tenure_month", "patch_directory_month",
    "epoch_linux_comparison", "agent_file_adoption", "policy_events",
    "matched_policy_events", "policy_event_month", "policy_event_summary", "policy_case_month",
)
TEMPLATES = Path(__file__).parent / "templates"
PROJECT_FILTERS = ("project", "name", "fixed_cohort", "github_prs", "github_issues",
                   "genre", "stack", "ecosystem", "age_at_baseline", "regime")
REVIEW_METRICS = ("prs_opened", "prs_merged", "prs_mature_7d", "prs_response_7d",
                  "prs_mature_30d", "prs_merged_30d", "prs_closed_30d", "prs_marked", "issues_opened")
ISSUE_OUTCOMES = ("issues_closed", "issues_completed", "issues_not_planned", "issues_mature_30d",
                  "issues_closed_30d")
ACCOUNT_METRICS = ("opened_first_account", "opened_returning_account", "opened_bot", "opened_unknown_account",
                   "first_issue_accounts")
LINK_METRICS = ("eligible_prs", "archived_text", "prior_issue_mention", "prior_issue_close_intent")
RELEASES = Path(__file__).parents[2] / "config" / "model_releases.csv"
LOGOS = Path(__file__).parent / "company_logos.json"
MONTHLY_KEY = ("project", "month")
SUPPLEMENT_REPORTS = ("census", "review", "pr-shape")  # the case and policy studies are about chosen census projects
LABELS = {"census": {}, "supplement": {"census": "Commits", "shipping": "Changed files"}, "complete": {}}
CASES = ("httpd", "lapack", "ffmpeg", "nodejs", "boost")
CASE_FIELDS = ("commits", "bot_commits", "visible_ai", "assisted_ai", "prs_opened")
REPORTS = {
    "census": ("Commit census", (("filters", "Filters"), ("coverage", "Project coverage"), ("activity", "Activity"),
        ("contributors", "Contributors"), ("assistance", "AI attribution"), ("review", "Review"),
        ("shipping", "Files and releases"), ("projects", "Projects"), ("methods", "Methods"), ("downloads", "Data"))),
    "review": ("PRs and issues", (("filters", "Filters"), ("activity", "Activity"), ("response", "Response"),
        ("contributors", "Contributors"), ("issue-links", "Issue links"), ("growth", "Growth"),
        ("projects", "Projects"), ("methods", "Methods"), ("downloads", "Data"))),
    "pr-shape": ("PR size and type", (("filters", "Filters"), ("sizes", "Size trends"),
        ("comparison", "Comparisons"), ("author-cohorts", "Contributor cohorts"), ("methods", "Methods"), ("data", "Data"))),
    "followup": ("Contributors and policies", (("filters", "Filters"), ("linux", "Linux and Epoch"),
        ("entry", "New contributors"), ("prior", "Prior issues"), ("policy", "Policy changes"),
        ("methods", "Methods"), ("downloads", "Data"))),
    "cases": ("Case studies", (("filters", "Filters"), ("activity", "Activity"), ("attribution", "Attribution"),
        ("entry", "New authors"), ("annual", "Annual comparison"))),
    "methodology": ("Methodology", (("question", "Scope"), ("signals", "Evidence of use"), ("census", "Original census"),
        ("supplement", "Supplement"), ("collection", "Collection"), ("limits", "Limits"))),
}


FILTER_GRID = "grid-template-columns: repeat(6, minmax(125px, 1fr))"
PANEL_FILTER = ('<label>Supplement group<select id="panel"></select></label>\n      <label>Project genre<select id="genre">')
# (report, text in the template, replacement). Every one must match exactly once.
SUPPLEMENT_TEXT = [
    ("census", "<title>Little Helper · Foundational Open Source</title>", "<title>Little Helper · Census supplement</title>"),
    ("census", "<h1>How foundational open source is changing</h1>", "<h1>The census supplement</h1>"),
    ("census", "documented AI assistance in the frozen census.</p>", "documented AI assistance in the census supplement.</p>"),
    ("census", 'documented AI assistance in the frozen census."', 'documented AI assistance in the census supplement."'),
    ("census", "Choose Full census to include", "Choose Full supplement to include"),
    ("census", '      <li>Boost covers the superproject. Its commit counts, contributor cohorts, and file-change measures exclude commits that only update pointers to library repositories.</li>\n', ""),
    ("census", "The full census has 1,179 projects.", "The supplement has {projects} projects chosen after the original 1,179: main groups, a quiet core of small packages, and new projects. The page opens on the main groups. The other two were chosen by different rules and are best read separately."),
    ("census", "PR throughput covers 1,020 projects. Issue counts cover 972.", "PR throughput covers the {pr_projects} projects whose crawl is complete, and issue counts cover {issue_projects}. Another {waiting} are still being collected and count as missing, not zero."),
    ("census", "The census describes observed", "The supplement describes observed"),
    ("census", "<h2>Changes and releases</h2>\n    <div class=\"grid\">", "<h2>Changed files</h2>\n    <div>"),
    ("review", "<h1>Pull requests and issues</h1>", "<h1>Supplement pull requests and issues</h1>"),
    ("review", "latest twelve census months", "latest twelve months"),
    ("review", "restrict the sample to known non-bot accounts in repositories with collected issues.", "restrict the sample to known non-bot accounts in repositories with collected issues. Only issues in finished supplement projects are recognized."),
    ("pr-shape", "<h1>How PRs changed in size and purpose</h1>", "<h1>Supplement PR size and purpose</h1>"),
    ("pr-shape", "<option>Established before Dec 2022</option><option>Census</option>", '<option>Established before Dec 2022</option><option value="Census">All main groups</option>'),
    ("pr-shape", "across the selected census cohort.", "across the selected cohort."),
    ("pr-shape", "The project view shows known non-bot accounts only.", "The project view shows known non-bot accounts only. Combined figures use the supplement's main groups. Quiet core and new projects can be viewed one at a time."),
]


def cut(text, pattern):
    text, n = re.subn(pattern, "", text, flags=re.S)
    if n != 1:
        raise ValueError(f"Expected one match, found {n}: {pattern}")
    return text


def dated(text, at):
    """Fill the date placeholders in a template from the study freeze."""
    through = at - timedelta(days=1)
    at = at.replace(day=1)  # the comparison windows end with the last whole month
    last = at - timedelta(days=1)
    recent, previous = at.replace(year=at.year - 1), at.replace(year=at.year - 2)
    span = lambda start, end: f"{start:%B %Y}–{end - timedelta(days=1):%B %Y}"
    for name, value in {"THROUGH": f"{through:%B %Y}", "LAST_MONTH": f"{last:%B}", "RECENT_MONTH": f"{recent:%Y-%m}",
                        "LATEST_YEAR": span(recent, at), "PREVIOUS_YEAR": span(previous, recent),
                        "YEAR_WINDOWS": f"{at:%B}–{last:%B}"}.items():
        text = text.replace(f"%{name}%", value)
    return text


def supplement_edition(report, text, facts):
    """The same page for the census supplement, with an in-progress note and without sections it cannot fill."""
    for name, old, new in SUPPLEMENT_TEXT:
        if name != report:
            continue
        if text.count(old) != 1:
            raise ValueError(f"{report}: expected one match, found {text.count(old)}: {old[:60]}")
        text = text.replace(old, new.format(**facts) if "{" in new else new)
    if report in ("census", "review"):
        text = text.replace('<option value="all">Full census</option>', '<option value="all">Full supplement</option>')
        text = text.replace('<label>Project genre<select id="genre">', PANEL_FILTER)
        # Few supplement projects have a genre yet, so compare by ecosystem first.
        text = text.replace('<option value="ecosystem">Ecosystem evidence</option>', '<option value="ecosystem" selected>Ecosystem evidence</option>')
        text = text.replace(FILTER_GRID, "grid-template-columns: repeat(auto-fit, minmax(150px, 1fr))")
        keys = '["genre", "stack", "age_at_baseline", "ecosystem"]' if report == "census" else '["genre","stack","age_at_baseline","ecosystem"]'
        if keys not in text:
            raise ValueError(f"{report}: filter list not found")
        text = text.replace(keys, '["panel",' + keys[1:])
        text = re.sub(r'(bindView\(\{project:"search",cohort:"cohort",)', r'\1panel:"panel",', text)
        marker = "const syncView=ReportUI.bindView("
        text = text.replace(marker, '$("panel").value="Main groups";\n' + marker)
    if report == "census":
        text = cut(text, r'  <section class="next">.*?</section>\n')
        text = cut(text, r'      <li>Release tags cover.*?</li>\n')
        text = cut(text, r'<div class="card"><h3>Stable release tags</h3>.*?</div></div>(?=\n    </div>)')
        text = cut(text, r'  renderReleases\(chosen\);\n')
    text = re.sub(r'<footer id="(\w+)">.*?</footer>', r'<footer id="\1"><div class="wrap">The downloadable datasets will be '
                  r'added when collection finishes. Until then, use the CSV buttons on the page. The original results are in '
                  r'<a href="census.html">the census report</a>.</div></footer>', text, count=1, flags=re.S)
    note = ("" if not facts["waiting"] else
            '<p class="lede" id="progress"><strong>In progress, {taken}.</strong> Commit history is complete for all {projects} projects. '
            'Pull requests and issues are in for {ready} of {planned} projects. The smallest were collected first, so the largest '
            'projects are still missing from every PR and issue figure.</p>'.format(**facts))
    text, n = re.subn(r"(</div>\s*</header>)", lambda m: note + m[1], text, count=1)
    if n != 1:
        raise ValueError(f"{report}: page header not found")
    return text


def complete_edition(report, text, facts):
    """The census page reworded for the census and supplement together."""
    changes = {
        "census": [("The full census has 1,179 projects.", "The complete set has {total} projects: the original census and the supplement."),
                   ("PR throughput covers 1,020 projects. Issue counts cover 972.", "PR throughput covers {pr_projects} projects. Issue counts cover {issue_projects}."),
                   ("Choose Full census to include", "Choose Full set to include"),
                   ("documented AI assistance in the frozen census.</p>", "documented AI assistance in the census and supplement.</p>")],
        "pr-shape": [("<option>Established before Dec 2022</option><option>Census</option>",
                      '<option>Established before Dec 2022</option><option value="Census">All projects</option>')],
        "followup": [('<section id="policy">', '<section id="policy"><p><strong>Policy changes and agent files cover the original census only.</strong></p>')],
        "methodology": [],
    }
    for old, new in changes.get(report, []):
        if text.count(old) != 1:
            raise ValueError(f"{report}: expected one match, found {text.count(old)}: {old[:60]}")
        text = text.replace(old, new.format(**facts))
    if report == "methodology":
        for key in ("total", "census", "supplement", "tracks"):
            text = text.replace("{" + key + "}", str(facts[key]))
        return text
    text = text.replace('<option value="all">Full census</option>', '<option value="all">Full set</option>')
    # The census downloads do not hold the combined tables.
    return re.sub(r'<footer id="(\w+)">.*?</footer>', r'<footer id="\1"><div class="wrap">Use the CSV buttons on the page. '
                  r'Downloadable datasets are in <a href="census.html">the census report</a> and cover that set only.</div></footer>',
                  text, count=1, flags=re.S)


def complete_facts(data):
    projects = pl.read_parquet(data / "projects.parquet")
    chosen = pl.read_csv(paths.published_dir("selection", "supplement_candidates.csv"), infer_schema_length=None)
    added = projects.join(chosen.select("project", "track_label", "panel"), on="project")
    rules = {"dominant package": "Tier 1 on one language-package measure, a single kind of evidence",
             "developer tool": "Passes the census significance rule once Homebrew requested installs are added (top 100 dominant, top 500 high)",
             "quiet core": "Under 300 commits, admitted with three channels of evidence or Debian's top 0.5% in 2022",
             "new project, 2020 to 2022": "Top 0.1% on a package measure with three kinds of use, or passes with Homebrew",
             "new project, since December 2022": "Top 0.1% on a package measure, then a hand check",
             "pending project from the original census": "Held back from the census over metadata, accepted on review",
             "successor of an original candidate": "Replaces a candidate whose development had moved"}
    counts = added.group_by("track_label", "panel").len().sort("len", descending=True)
    tracks = "".join(f"<tr><td>{escape(r['track_label'][0].upper() + r['track_label'][1:])}</td><td>{r['len']}</td><td>{escape(rules[r['track_label']])}</td>"
                     f"<td>{escape(r['panel'])}</td></tr>" for r in counts.to_dicts())
    return {"total": f"{projects.height:,}", "census": f"{projects.height - added.height:,}", "supplement": f"{added.height:,}",
            "tracks": tracks, "pr_projects": f"{projects['github_prs'].sum():,}", "issue_projects": f"{projects['github_issues'].sum():,}"}


def supplement_facts(data):
    snap = json.loads((data / "ready.json").read_text())
    projects = pl.read_parquet(data / "projects.parquet")
    return {"projects": projects.height, "ready": len(snap["github_ready"]), "planned": snap["github_planned"],
            "waiting": snap["github_planned"] - len(snap["github_ready"]),
            "pr_projects": projects["github_prs"].sum(), "issue_projects": projects["github_issues"].sum(),
            "taken": f"{datetime.fromisoformat(snap['taken_at']):%B %-d, %Y}"}


def compact(frame):
    return {"columns": frame.columns, "rows": frame.rows()}


def encode(value):
    def date_iso(item):
        if isinstance(item, (date, datetime)):
            return item.isoformat()
        raise TypeError(type(item))

    return json.dumps(value, default=date_iso, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).replace("<", "\\u003c")


def review_tables(data, extra=()):
    def read(table, columns):
        return pl.read_parquet(data / f"{table}.parquet", columns=columns)

    projects = read("projects", (*PROJECT_FILTERS, *extra))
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


def report_navigation(report, included, edition="census"):
    links = "".join(
        f'<a href="?report={name}"{' aria-current="page"' if name == report else ""}>{escape(LABELS[edition].get(name, REPORTS[name][0]))}</a>'
        for name in included
    )
    sections = "".join(f'<a href="#{key}">{escape(LABELS[edition].get(key, label))}</a>' for key, label in REPORTS[report][1])
    header = ('<a class="skip-link" href="#filters">Skip to report filters</a>'
              f'<div class="report-bar"><div class="report-shell"><a class="report-wordmark" href="?report={included[0]}">Little Helper</a>'
              f'<nav aria-label="Reports">{links}</nav></div></div>')
    return header, f'<nav class="section-nav" aria-label="On this page">{sections}</nav>'


def report_tables(report, data, edition="census"):
    if report == "methodology":
        return {}
    if report == "review":
        return review_tables(data, ("panel",) if edition == "supplement" else ())
    if report == "cases":
        return case_tables(data)
    names = {"census": ORIGINAL, "followup": FOLLOWUP,
             "pr-shape": ("projects", *PR_SHAPE[:3], "pr_size_project_year_by_cohort")}[report]
    tables = {}
    for name in names:
        source = data / f"{name}.parquet"
        frame = (project_selection(data) if name == "project_selection" and not source.exists()
                 else pl.read_parquet(source))
        if report == "pr-shape" and name.startswith("pr_shape_"):
            needed = {"project", "quarter", "cohort", "segment", "type", "window", "marker",
                      "prs", "descriptions_observed", "reconciled_source_diffs"}
            frame = frame.select([key for key in frame.columns if key in needed or key.endswith(("_p50", "_p90"))])
        tables[name] = compact(frame)
    return tables


def between(text, start, end):
    match = re.search(re.escape(start) + "(.*?)" + re.escape(end), text, re.S)
    if match is None:
        raise ValueError(f"Template is missing {start} ... {end}")
    return match[1]


def report_markup(report, included, css, edition="census", facts=None):
    """The report's page as an inert template, plus its script, which runs only when it is shown."""
    text = dated((TEMPLATES / f"{report}.html").read_text(), freeze.study_freeze().at.date())
    if edition == "supplement":
        text = supplement_edition(report, text, facts)
    elif edition == "complete":
        text = complete_edition(report, text, facts)
    navigation, sections = report_navigation(report, included, edition)
    body = between(text, "<!--REPORT NAV-->", "<script>").replace("<!--SECTION NAV-->", sections, 1)
    return (f'<template id="report-{report}" data-title="{between(text, "<title>", "</title>")}">'
            f'<style>{between(text, "<style>", "</style>")}</style><style>{css}</style>{navigation}{body}</template>\n'
            f'<script type="text/plain" id="code-{report}">{between(text, "<script>", "</script>")}</script>')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("--output", type=Path, help="default: census.html in the data directory")
    parser.add_argument("--libraries", type=Path)
    parser.add_argument("--report", action="append", choices=tuple(REPORTS),
                        help="include only this report (repeatable), e.g. before the follow-up tables exist")
    parser.add_argument("--edition", choices=tuple(LABELS), default="census")
    args = parser.parse_args()
    available = {"supplement": SUPPLEMENT_REPORTS, "complete": tuple(REPORTS),
                 "census": tuple(name for name in REPORTS if name != "methodology")}[args.edition]
    included = [name for name in available if not args.report or name in args.report]
    facts = {"supplement": supplement_facts, "complete": complete_facts}.get(args.edition, lambda data: None)(args.data)
    output = args.output or args.data / f"{args.edition}.html"
    directory = Path(__file__).parent
    scripts = [(args.libraries or args.data) / "d3-7.9.0.min.js", (args.libraries or args.data) / "plot-0.6.19.min.js",
               directory / "report.js"]
    scripts = [path.read_text() for path in scripts]
    if any("</script" in script.lower() for script in scripts):
        raise ValueError("Unexpected script closing tag in an embedded script")

    catalog = {"freeze": freeze.study_freeze().at.date().isoformat(), "reports": {}}
    releases = pl.read_csv(RELEASES).filter(pl.col("date") < catalog["freeze"])
    catalog["releases"] = releases.to_dicts()
    catalog["logos"] = json.loads(LOGOS.read_text())["paths"]
    stored = {}  # a table used by several reports is embedded once
    for report in included:
        catalog["reports"][report] = {}
        for name, table in report_tables(report, args.data, *([args.edition] if facts else [])).items():
            raw = encode(table).encode()
            key = "table-" + hashlib.sha256(raw).hexdigest()[:16]
            if key not in stored:
                stored[key] = base64.b64encode(gzip.compress(raw, mtime=0)).decode()
            catalog["reports"][report][name] = key
    css = (directory / "report.css").read_text()
    parts = {
        "<!--REPORTS-->": "\n".join(report_markup(name, included, css, args.edition, facts) for name in included),
        "<!--DATA-->": "\n".join([f'<script id="catalog" type="application/json">{encode(catalog)}</script>',
                                  *(f'<script id="{key}" type="text/plain">{value}</script>' for key, value in stored.items())]),
        "<!--LIBRARIES-->": "\n".join(f"<script>{script}</script>" for script in scripts),
    }
    shell = (TEMPLATES / "shell.html").read_text()
    html = re.sub("|".join(map(re.escape, parts)), lambda match: parts[match[0]], shell)
    output.write_text(html)
    print(f"Wrote {output} ({output.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
