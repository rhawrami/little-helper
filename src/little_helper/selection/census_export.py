"""Write config/projects/<id>.yaml for every census project decided "in", and the
`census` set ordered by estimated collection time, shortest first.

    uv run lh selection census export

Inputs: census_decisions, census_pool, census_nodes and census_probe under
$LH_DATA_DIR/derived/selection/.

Projects that already have a config from the pilot (`lh selection export`) keep it: their
repositories were verified by hand. Every other config is regenerated on each run, except
the hand keys (paths, policy_paths, overrides), which survive as in selection/export.py.

Repositories, by rule:
  - Every repository in the project's component is collected.
  - A GitHub repository that is a mirror (isMirror, or "mirror"/"read-only" in its
    description) is dropped when the project has another repository; alone, it is cloned.
  - A repository elsewhere with a GitHub mirror is cloned from the mirror first, then from
    its own host (faster and steadier; hg and svn hosts cannot be cloned by git at all).
  - GitHub repositories that are renames of each other are collected once.
PRs are crawled on the GitHub repositories that are not mirrors and have at least 20 PRs,
issues on those with issues enabled, and only for regimes A and B (B: PRs only).

Estimated time, measured on the slice (2026-11-17): 8,000 PRs/h and 40,000 issues/h on
one token, plus 15 s per repository; git: ~4 MB/s cloning plus ~400 commits/s extracting.
The GitHub crawl and git extraction run side by side, so a project's estimate is their sum
only as an ordering key; the GitHub crawl dominates.
"""

from __future__ import annotations

import re
from datetime import date

import polars as pl
import yaml

from .. import config, paths
from .census import _alternates, load
from .export import HAND_KEYS

PRS_PER_H, ISSUES_PER_H, REPO_OVERHEAD_S = 8_000, 40_000, 15
CLONE_MB_PER_S, COMMITS_PER_S = 4.0, 400.0
MIN_PRS = 20
MIRROR_WORDS = re.compile(r"\b(mirror|read[- ]only)\b", re.I)
SET_NAME = "census"
GENERATOR = "lh selection census export"


def _probe() -> dict[str, dict]:
    return {r["slug"].lower(): r for r in load("census_probe").iter_rows(named=True)}


def _mirror_like(pr: dict | None) -> bool:
    return bool(pr and (pr.get("is_mirror") or MIRROR_WORDS.search(pr.get("description") or "")))


def plan(project: dict, repos: list[dict], probe: dict[str, dict]) -> dict:
    """Repositories to collect and what to collect, from a project's repo nodes.

    `repos`: [{repo, canonical_url, mirror}] for each repo node of the component."""
    regime = project.get("regime")
    gh_rows, other_rows, mirrors = [], [], []
    seen = set()
    for n in sorted(repos, key=lambda n: (n["repo"] != project.get("repo"), n["repo"])):
        repo = n["repo"]
        if repo.startswith("github.com/"):
            pr = probe.get(repo.removeprefix("github.com/"))
            if pr is not None and not pr.get("found", True):
                continue  # gone from GitHub
            slug = (pr or {}).get("name_with_owner") or repo.removeprefix("github.com/")
            if slug.lower() in seen:
                continue  # a rename of a repository already listed
            seen.add(slug.lower())
            (mirrors if _mirror_like(pr) else gh_rows).append((slug, pr))
        else:
            other_rows.append(n)
    out = []
    for slug, pr in gh_rows:
        prs = sum((pr or {}).get(k) or 0 for k in ("merged_prs", "closed_prs", "open_prs"))
        out.append({"github": slug, "size_mb": (pr or {}).get("disk_mb"), "_prs": prs,
                    "_issues": (pr or {}).get("issues") or 0, "_issues_on": bool((pr or {}).get("issues_enabled")),
                    "_crawl": prs >= MIN_PRS})
    for n in other_rows:
        mirror = n.get("mirror")
        pr = probe.get(mirror.removeprefix("github.com/")) if mirror else None
        urls = []
        if mirror:
            urls.append(f"https://{mirror}.git")
            seen.add(((pr or {}).get("name_with_owner") or mirror.removeprefix("github.com/")).lower())
        if not re.match(r"^(hg\.|svn\.)", n["repo"]):
            url = n.get("canonical_url") or f"https://{n['repo']}.git"
            urls += [url, *_alternates(url)]  # Savannah's HTTPS front end often returns 502
        out.append({"key": n["repo"], "clone_urls": urls, "size_mb": (pr or {}).get("disk_mb"),
                    "_prs": 0, "_issues": 0, "_issues_on": False, "_crawl": False})
    if not out:  # nothing but a GitHub mirror: clone it
        for slug, pr in mirrors:
            out.append({"key": f"github.com/{slug}".lower(), "clone_urls": [f"https://github.com/{slug}.git"],
                        "size_mb": (pr or {}).get("disk_mb"), "_prs": 0, "_issues": 0, "_issues_on": False,
                        "_crawl": False})
    # The regime follows the repositories collected: the decision's regime looked only at
    # the project's primary repository, which for a few groups is a mirror or a subtree
    # split (symfony/console) rather than where review happens.
    reviewed = [r for r in out if r["_crawl"]]
    if reviewed:
        regime = "A" if any(r["_issues_on"] and r["_issues"] for r in reviewed) else "B"
    elif regime in ("A", "B"):
        regime = "D?"
    crawl_prs = regime in ("A", "B")
    crawl_issues = regime == "A"
    gh_hours = git_hours = 0.0
    for i, r in enumerate(out):
        r["role"] = "canonical" if i == 0 else "related"
        if crawl_prs and r["_crawl"]:
            gh_hours += r["_prs"] / PRS_PER_H + REPO_OVERHEAD_S / 3600
            if crawl_issues and r["_issues_on"]:
                gh_hours += r["_issues"] / ISSUES_PER_H + REPO_OVERHEAD_S / 3600
        git_hours += (r.get("size_mb") or 0) / CLONE_MB_PER_S / 3600
    git_hours += (project.get("commits_all") or 0) / COMMITS_PER_S / 3600
    crawled = [r for r in out if r["_crawl"]]
    return {
        "repos": out, "regime": regime,
        "github_prs": crawl_prs and bool(crawled),
        "github_issues": crawl_issues and any(r["_issues_on"] for r in crawled),
        "prs": sum(r["_prs"] for r in crawled) if crawl_prs else 0,
        "issues": sum(r["_issues"] for r in crawled if r["_issues_on"]) if crawl_issues else 0,
        "github_hours": round(gh_hours, 3), "git_hours": round(git_hours, 3),
    }


def _pilot_owned(path) -> bool:
    return path.exists() and GENERATOR not in path.read_text().split("\n", 1)[0]


def _estimate_existing(p: config.Project, probe: dict[str, dict], commits_all) -> tuple[float, float, int, int]:
    gh = git = 0.0
    prs = issues = 0
    for r in p.repos:
        pr = probe.get((r.github or "").lower()) if r.github else None
        git += (r.size_mb or (pr or {}).get("disk_mb") or 0) / CLONE_MB_PER_S / 3600
        if r.github and pr:
            n = sum(pr.get(k) or 0 for k in ("merged_prs", "closed_prs", "open_prs"))
            if p.wants("github_prs"):
                prs += n
                gh += n / PRS_PER_H + REPO_OVERHEAD_S / 3600
            if p.wants("github_issues"):
                issues += pr.get("issues") or 0
                gh += (pr.get("issues") or 0) / ISSUES_PER_H + REPO_OVERHEAD_S / 3600
    git += (commits_all or 0) / COMMITS_PER_S / 3600
    return gh, git, prs, issues


def main():
    dec = load("census_decisions").filter(pl.col("decision") == "in")
    pool = load("census_pool").select("project", "component")
    nodes = load("census_nodes").filter(pl.col("kind") == "repo").select("component", "repo", "canonical_url", "mirror")
    by_comp: dict[str, list[dict]] = {}
    for n in nodes.iter_rows(named=True):
        by_comp.setdefault(n["component"], []).append(n)
    probe = _probe()
    existing = config.load_projects()
    out_dir = config.projects_dir()
    rows, written, kept = [], 0, 0
    for d in dec.join(pool, on="project", how="left").iter_rows(named=True):
        pid = d["project"]
        path = out_dir / f"{pid}.yaml"
        if _pilot_owned(path):
            gh, git, prs, issues = _estimate_existing(existing[pid], probe, d.get("commits_all"))
            rows.append({"id": pid, "regime": existing[pid].regime, "config": "pilot", "repos": len(existing[pid].repos),
                         "prs": prs, "issues": issues, "github_hours": round(gh, 3), "git_hours": round(git, 3)})
            kept += 1
            continue
        pl_ = plan(d, by_comp.get(d["component"], []), probe)
        if not pl_["repos"]:
            print(f"  {pid}: no repository to collect; skipped")
            continue
        doc = {
            "id": pid, "name": pid, "layer": None, "basis": d.get("basis"), "regime": pl_["regime"],
            "repos": [{k: v for k, v in r.items() if not k.startswith("_") and v is not None} for r in pl_["repos"]],
            "collect": {"git": True, "github_prs": pl_["github_prs"], "github_issues": pl_["github_issues"]},
            "census": {"t1": d.get("t1_channels"), "t2": d.get("t2_channels"), "evidence": d.get("evidence"),
                       "licence": d.get("licence"), "commits_pre": d.get("commits_pre"),
                       "notes": d.get("notes"), "description": d.get("description")},
        }
        old = yaml.safe_load(path.read_text()) if path.exists() else {}
        for k in HAND_KEYS:
            doc[k] = (old or {}).get(k) or ({} if k != "policy_paths" else [])
        for k, val in (doc.get("overrides") or {}).items():
            doc[k] = {**doc[k], **val} if isinstance(doc.get(k), dict) and isinstance(val, dict) else val
        header = (f"# Generated by `{GENERATOR}` on {date.today().isoformat()} from the census tables.\n"
                  f"# Edit only: {', '.join(HAND_KEYS)} (kept on regeneration). See selection/census_export.py.\n")
        path.write_text(header + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=110))
        written += 1
        rows.append({"id": pid, "regime": pl_["regime"], "config": "census", "repos": len(pl_["repos"]),
                     "prs": pl_["prs"], "issues": pl_["issues"], "github_hours": pl_["github_hours"],
                     "git_hours": pl_["git_hours"]})
    order = (pl.DataFrame(rows)
             .with_columns((pl.col("github_hours") + pl.col("git_hours")).round(3).alias("hours"))
             .sort(["hours", "id"])
             .with_columns(pl.col("hours").cum_sum().round(1).alias("cum_github_hours_upper")))
    order.write_csv(paths.published_dir("selection", "census_order.csv"))
    sets = paths.config_dir() / "sets"
    sets.mkdir(exist_ok=True)
    (sets / f"{SET_NAME}.txt").write_text(
        f"# The census projects decided \"in\", shortest estimated collection first.\n"
        f"# Generated by `{GENERATOR}` on {date.today().isoformat()}; see data/selection/census_order.csv.\n"
        + "\n".join(order["id"]) + "\n")
    print(f"census export: {written} configs written, {kept} pilot configs kept; set {SET_NAME!r} of {order.height} "
          f"projects; estimated GitHub crawl {order['github_hours'].sum():,.0f} h, git {order['git_hours'].sum():,.0f} h")
    return order
