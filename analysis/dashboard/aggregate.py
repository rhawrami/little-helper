"""Aggregate the normalized census tables into small CSVs for the early-findings dashboard.

One project at a time (the droplet has ~4 GB of RAM): read only the needed columns of each
partition, aggregate, drop. No people leave this script: only counts per month, tool,
file type or project.

Commit counts use only commits reachable from each repository's default branch (on_default).
Other branches hold backports (copies of default-branch fixes under new hashes), stacked-PR
drafts and unmerged work, which inflate counts unevenly between projects.
"""

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import polars as pl

from little_helper import config, freeze, paths, store
from little_helper.collect.git import successful_runs

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
START, END = "2016-01", "2026-11"  # END: the last full month (freeze 2026-12-01)
CUTOFF = "2022-11"


def part(table, pid, cols):
    """One project's table as of the study freeze (config/study.yaml), or None when empty."""
    df = freeze.read_project(pid, {table: cols})[table]
    return df if df.height else None


def month(col):
    return pl.col(col).dt.strftime("%Y-%m")


TOOL_ORDER = ["claude", "copilot", "codex", "openai", "cursor", "gemini", "other"]


def tool(t):
    if not t:
        return "other"
    t = t.lower()
    for k in ("claude", "copilot", "codex", "openai", "cursor", "gemini"):
        if k in t:
            return k
    return "other"


POLICY_TYPES = [
    ("AGENTS.md", re.compile(r"(^|/)agents?\.md$", re.I)),
    ("CLAUDE.md", re.compile(r"(^|/)claude\.md$|(^|/)\.claude/", re.I)),
    ("Copilot instructions", re.compile(r"copilot-instructions\.md$|(^|/)\.github/instructions/", re.I)),
    ("Cursor rules", re.compile(r"(^|/)\.cursorrules$|(^|/)\.cursor/rules", re.I)),
    ("GEMINI.md", re.compile(r"(^|/)gemini\.md$|(^|/)\.gemini/", re.I)),
    ("AI policy document", re.compile(r"ai[-_ ]?polic|llm[-_ ]?(polic|usage|generated|contribution|assist)|"
                                      r"generative[-_ ]ai|ai[-_ ]contribution|ai[-_ ]usage|use[-_ ]of[-_ ]ai|"
                                      r"ai[-_ ]assist|ai[-_ ]generated", re.I)),
]


def policy_type(path):
    for name, rx in POLICY_TYPES:
        if rx.search(path):
            return name
    return None


import os
ids = config.set_members("census")
ids = ids[:int(os.environ.get("CF_LIMIT", len(ids)))]
projects = config.load_projects()
order = {r["id"]: r for r in pl.read_csv(paths.published_dir("selection", "census_order.csv")).iter_rows(named=True)}

commits_m = defaultdict(lambda: defaultdict(int))  # month -> field -> n
active_m = defaultdict(set)
ai_proj_m = defaultdict(set)
tool_m = defaultdict(lambda: defaultdict(int))
marker_kind_m = defaultdict(lambda: defaultdict(int))
policy_first = {}  # (project, type) -> month
pr_m = defaultdict(lambda: defaultdict(int))
pr_proj_m = defaultdict(set)
per_project = []
progress = []
totals = defaultdict(int)

for pid in ids:
    p = projects[pid]
    git_done = all(successful_runs(r.key) for r in p.repos) if p.wants("git") else True
    gh_needed = p.wants("github_prs") or p.wants("github_issues")
    gh_done = True
    if gh_needed:
        for r in p.repos:
            if not r.github:
                continue
            st = store.load_state(paths.state_dir("github", f"github.com/{r.github}".lower() + ".json"))
            for k in ("prs", "issues"):
                if p.wants(f"github_{k}") and not (st.get(k) or {}).get("complete"):
                    gh_done = False
    progress.append({"project": pid, "regime": p.regime or "?", "git_done": git_done,
                     "github_needed": gh_needed, "github_done": gh_done if gh_needed else None,
                     "complete": git_done and (gh_done or not gh_needed),
                     "estimate_hours": order.get(pid, {}).get("hours")})

    row = {"project": pid, "regime": p.regime or "?"}
    c = part("commits", pid, ["sha", "author_time", "author_is_bot", "is_merge", "on_default"])
    if c is not None and c.height:
        totals["commits"] += c.unique("sha").height  # everything collected, all branches
        c = (c.unique("sha").filter(~pl.col("is_merge") & pl.col("on_default"))
             .with_columns(month("author_time").alias("m")).filter(pl.col("m").is_between(pl.lit(START), pl.lit(END))))
        m = part("ai_markers", pid, ["id", "marker", "tool"])
        ai = (m.join(c.select("sha", "m"), left_on="id", right_on="sha") if m is not None and m.height
              else pl.DataFrame(schema={"id": pl.String, "marker": pl.String, "tool": pl.String, "m": pl.String}))
        ai_shas = set(ai["id"])
        c = c.with_columns(pl.col("sha").is_in(list(ai_shas)).alias("ai"))
        g = c.group_by("m").agg(
            (~pl.col("author_is_bot")).sum().alias("human"), pl.col("author_is_bot").sum().alias("bot"),
            pl.col("ai").sum().alias("ai"))
        for r in g.iter_rows(named=True):
            for k in ("human", "bot", "ai"):
                commits_m[r["m"]][k] += r[k]
            if r["human"] or r["bot"]:
                active_m[r["m"]].add(pid)
            if r["ai"]:
                ai_proj_m[r["m"]].add(pid)
        for r in ai.unique(["id", "tool"]).iter_rows(named=True):
            tool_m[r["m"]][tool(r["tool"])] += 1
        for r in ai.unique(["id", "marker"]).iter_rows(named=True):
            marker_kind_m[r["m"]][r["marker"]] += 1
        pre = c.filter(pl.col("m").is_between(pl.lit("2019-12"), pl.lit("2022-11")) & ~pl.col("author_is_bot")).height / 36
        post = c.filter(pl.col("m").is_between(pl.lit("2025-12"), pl.lit("2026-11")) & ~pl.col("author_is_bot")).height / 12
        last12 = c.filter(pl.col("m").is_between(pl.lit("2025-12"), pl.lit("2026-11")))
        row.update(commits_per_month_pre=round(pre, 2), commits_per_month_last12=round(post, 2),
                   ai_commits_last12=int(last12["ai"].sum()), commits_last12=last12.height,
                   first_ai_month=ai["m"].min() if ai.height else None)
    pf = part("policy_files", pid, ["path", "author_time", "on_default"])
    if pf is not None and pf.height:
        pf = pf.filter(pl.col("on_default")).with_columns(month("author_time").alias("m"))
        for r in pf.iter_rows(named=True):
            t = policy_type(r["path"])
            if t and r["m"]:
                k = (pid, t)
                policy_first[k] = min(policy_first.get(k, r["m"]), r["m"])
    row["ai_instruction_files"] = ", ".join(sorted({t for (q, t) in policy_first if q == pid})) or None
    if gh_needed:
        cp = part("change_proposals", pid, ["id", "created_at", "author_is_bot", "state"])
        iss = part("issues", pid, ["id"])
        totals["issues"] += iss.height if iss is not None else 0
        if cp is not None and cp.height:
            totals["prs"] += cp.height
            gm = part("gh_ai_markers", pid, ["object", "id", "parent_id", "marker"])
            pr_ids_ai, pr_ids_review = set(), set()
            if gm is not None and gm.height:
                # A marker on the PR itself (body, author, branch) vs. an AI reviewer on the PR.
                on_pr = gm.filter(pl.col("object").str.starts_with("pr_"))
                pr_ids_ai = set(on_pr["id"])
                rev = gm.filter(pl.col("object").is_in(["review_author", "comment_author"]))
                pr_ids_review = set(rev["parent_id"].drop_nulls())
            cp = cp.with_columns(month("created_at").alias("m"), pl.col("id").is_in(list(pr_ids_ai)).alias("ai"),
                                 pl.col("id").is_in(list(pr_ids_review)).alias("ai_review")
                                 ).filter(pl.col("m").is_between(pl.lit(START), pl.lit(END)))
            g = cp.group_by("m").agg(pl.len().alias("prs"), pl.col("author_is_bot").sum().alias("bot"),
                                     pl.col("ai").sum().alias("ai"), pl.col("ai_review").sum().alias("ai_review"))
            for r in g.iter_rows(named=True):
                for k in ("prs", "bot", "ai", "ai_review"):
                    pr_m[r["m"]][k] += r[k]
                pr_proj_m[r["m"]].add(pid)
    per_project.append(row)

CODE = Path(__file__).read_text()
INPUT = ("canonical tables commits, ai_markers, policy_files, change_proposals, gh_ai_markers and issues "
         "for the census projects (config/sets/census.txt), read as of the study freeze "
         f"({freeze.study_freeze().name}: everything before {freeze.study_freeze().at:%Y-%m-%d %H:%M} UTC); "
         "commit and policy-file counts use default-branch commits only")


def save(name, rows):
    (OUT / f"{name}.json").write_text(json.dumps({"rows": rows, "meta": [
        {"label": "aggregate.py", "value": CODE, "type": "code", "lang": "python"},
        {"label": "Input", "value": INPUT}]}))


def share(a, b):
    return round(a / b, 5) if b else None


months = sorted(commits_m)
cm = []
for m in months:
    d = commits_m[m]
    tot = d["human"] + d["bot"]
    cm.append({"month": m, "human_commits": d["human"], "bot_commits": d["bot"], "ai_marked_commits": d["ai"],
               "ai_share": share(d["ai"], tot), "active_projects": len(active_m[m]),
               "projects_with_ai_marker": len(ai_proj_m[m])})
save("commits_monthly", cm)
tools = []
for m in months:
    if m < "2022-01":
        continue
    tot = commits_m[m]["human"] + commits_m[m]["bot"]
    for t in TOOL_ORDER:
        tools.append({"month": m, "tool": t, "commits": tool_m[m].get(t, 0), "share": share(tool_m[m].get(t, 0), tot)})
save("ai_tools_monthly", tools)
pmonths = [f"{y}-{mm:02d}" for y in range(2022, 2027) for mm in range(1, 13) if f"{y}-{mm:02d}" <= END]
any_first = {}
for (q, t), m in policy_first.items():
    any_first[q] = min(any_first.get(q, m), m)
pol = []
for m in pmonths:
    r = {"month": m, "any": sum(1 for f in any_first.values() if f <= m)}
    for t, _ in POLICY_TYPES:
        r[t] = sum(1 for (q, tt), f in policy_first.items() if tt == t and f <= m)
    pol.append(r)
save("ai_files_cumulative", pol)
prs = []
for m in sorted(pr_m):
    d = pr_m[m]
    prs.append({"month": m, "prs_opened": d["prs"], "bot_share": share(d["bot"], d["prs"]),
                "ai_marked_share": share(d["ai"], d["prs"]), "ai_reviewer_share": share(d["ai_review"], d["prs"]),
                "projects": len(pr_proj_m[m])})
save("prs_monthly", prs)
regimes = {"A": "GitHub PRs and issues", "B": "GitHub PRs, issues elsewhere", "C": "Other forge",
           "D?": "Mailing list or unverified", "D": "Mailing list"}
prog = []
for reg, label in regimes.items():
    rs = [r for r in progress if r["regime"] == reg]
    if rs:
        done = sum(r["complete"] for r in rs)
        prog.append({"regime": reg, "label": label, "projects": len(rs), "complete": done, "remaining": len(rs) - done})
save("progress", prog)
pp = pl.DataFrame(per_project, infer_schema_length=None)
top = (pp.filter(pl.col("commits_last12") >= 200)
       .with_columns((pl.col("ai_commits_last12") / pl.col("commits_last12")).round(4).alias("ai_share_last12"))
       .sort("ai_share_last12", descending=True).head(20)
       .select("project", "regime", "commits_last12", "ai_commits_last12", "ai_share_last12", "first_ai_month",
               "ai_instruction_files"))
save("top_ai_projects", top.to_dicts())
c_last = commits_m[END]
c_year = commits_m["2024-10" if END == "2025-10" else f"{int(END[:4]) - 1}{END[4:]}"]
pre = sum(commits_m[m]["human"] for m in months if "2019-12" <= m <= "2022-11") / 36
post = sum(commits_m[m]["human"] for m in months if "2025-12" <= m <= "2026-11") / 12
h1 = sum(commits_m[m]["human"] for m in months if "2025-01" <= m <= "2025-06") / 6
summary = {
    "projects_total": len(progress), "projects_complete": sum(r["complete"] for r in progress),
    "projects_git_done": sum(r["git_done"] for r in progress),
    "commits_total": totals["commits"], "prs_total": totals["prs"], "issues_total": totals["issues"],
    "human_commits_per_month_pre": round(pre), "human_commits_per_month_last12": round(post),
    "human_commits_change": round(post / pre - 1, 4) if pre else None,
    "human_commits_per_month_2025h1": round(h1),
    "human_commits_change_vs_2025h1": round(post / h1 - 1, 4) if h1 else None,
    "ai_share_last_month": share(c_last["ai"], c_last["human"] + c_last["bot"]),
    "ai_share_year_before": share(c_year["ai"], c_year["human"] + c_year["bot"]),
    "last_month": END,
    "projects_with_ai_file": len(any_first),
    "projects_with_ai_commit_last12": int((pp["ai_commits_last12"].fill_null(0) > 0).sum()),
    "projects_with_commits": int(pp["commits_last12"].is_not_null().sum()),
}
save("summary", [summary])
print(json.dumps(summary, indent=1))
