"""Put the census supplement in collection order: quickest project first, so the number of
finished projects grows as early as possible. Collectors run a named set in the order given.

    uv run python -m little_helper.selection.supplement

Writes data/selection/supplement_order.csv, config/sets/supplement.txt and one config per project.
The list was frozen on 2026-12-22 (docs/census_extension_proposal.md). Repositories follow the original
census's rules (census_export.plan), except where supplement_rules.yaml names a source.

Hours come from the original crawl. Each project gets the pooled rate of the 40 collected
repositories closest to it in size, because small repositories are slower per item.
"""

from __future__ import annotations

import bisect
import json

import polars as pl
import yaml

from .. import config, paths
from .census import load
from .census_export import CLONE_MB_PER_S, COMMITS_PER_S, _probe, plan
from .export import HAND_KEYS

GENERATOR = "little_helper.selection.supplement"

GROWTH = 1.06  # items added between the probe (2026-11-19) and collection, as in the original census
NEIGHBOURS = 20  # on each side
TRACKS = {  # label, and the group it is reported with
    "pending": ("pending project from the original census", "Main groups"),
    "successor": ("successor of an original candidate", "Main groups"),
    "package_dominant": ("dominant package", "Main groups"),
    "developer_tool": ("developer tool", "Main groups"),
    "quiet_core": ("quiet core", "Quiet core"),
    "new_2020_22": ("new project, 2020 to 2022", "New projects"),
    "new_ai_era": ("new project, since December 2022", "New projects"),
}
CHECKPOINTS = (6, 12, 24, 48, 72, 96, 120, 144)


def measured() -> dict[str, list[tuple[int, float]]]:
    """(items, seconds) of every full pass in the original crawl, by kind, sorted by size."""
    out: dict[str, list[tuple[int, float]]] = {"prs": [], "issues": []}
    for f in paths.state_dir("github").rglob("*.json"):
        s = json.loads(f.read_text())
        for kind, rows in out.items():
            x = s.get(kind) or {}
            if x.get("timed_items") and x.get("timed_seconds"):
                rows.append((x["timed_items"], x["timed_seconds"]))
    if not all(out.values()):
        raise SystemExit("no crawl timings under state/github; run `lh sync pull` first")
    return {k: sorted(v) for k, v in out.items()}


def hours(items: float, timings: list[tuple[int, float]]) -> float:
    if items < 1:
        return 0.0
    i = bisect.bisect(timings, (items, 0.0))
    near = timings[max(0, i - NEIGHBOURS): i + NEIGHBOURS]
    return items * sum(s for _, s in near) / sum(n for n, _ in near) / 3600


def members() -> list[tuple[str, str]]:
    """(project, track), once each: accepted pending projects, successors, then the rule tracks."""
    review = yaml.safe_load((paths.config_dir() / "selection" / "census_pending_review.yaml").read_text())
    rows = [(p, "pending") for group in review["in"].values() for p in group]
    names = {"github.com/spotbugs/spotbugs": "spotbugs", "github.com/jakartaee/mail-api": "jakarta-mail",
             "github.com/jakartaee/rest": "jakarta-rest"}
    rows += [(names[r], "successor") for r in review["replace_with_successor"].values()]
    rows += pl.read_csv(paths.published_dir("selection", "extension_candidates.csv")).select("project", "track").rows()
    seen: dict[str, str] = {}
    for p, t in rows:
        seen.setdefault(p, t)
    return list(seen.items())


def dropped(rows: list[tuple[str, str]], checks: dict[str, dict], rules: dict) -> dict[str, tuple[str, str]]:
    """{project: (rule, reason)} under the agreed cleanup rules (config/selection/supplement_rules.yaml)."""
    need = rules["min_commits_pre"]
    out = {p: (rule, why) for rule, group in rules["drop"].items() for p, why in group.items()}
    unknown = set(out) - {p for p, _ in rows}
    if unknown:
        raise SystemExit(f"supplement_rules.yaml drops projects that are not candidates: {sorted(unknown)}")
    for p, track in rows:
        c = checks.get(p)
        if p in out:
            continue
        if c is None:
            raise SystemExit(f"{p}: not in supplement_checks.csv")
        if c["original_census"]:
            out[p] = ("duplicate", f"already in the original census as {c['original_census']}")
        elif track != "quiet_core":
            n, when = (c["commits_all"], "in total") if track.startswith("new_") else (c["commits_pre"], "before December 2022")
            if n is None or n < need:
                out[p] = ("size", f"{'unknown' if n is None else n} commits {when}")
    return out


def order(rows: list[dict]) -> pl.DataFrame:
    """Quickest first; ties by name. `done_by_hour` is when each project would finish."""
    return (pl.DataFrame(rows, infer_schema_length=None)
            .with_columns(hours=pl.col("github_hours") + pl.col("git_hours"))
            .sort("hours", "project")
            .with_columns(done_by_hour=pl.col("github_hours").cum_sum()).with_row_index("position", 1))


def checkpoints(df: pl.DataFrame) -> list[dict]:
    out = []
    for h in CHECKPOINTS:
        done = df.filter(pl.col("done_by_hour") <= h)
        out.append({"hours": h, "projects": done.height, "with_reviews": done.filter(pl.col("prs") > 0).height})
    return out


def probes() -> dict[str, dict]:
    extra = pl.read_csv(paths.published_dir("selection", "supplement_probe.csv"), infer_schema_length=None)
    return {**_probe(), **{r["slug"]: r for r in extra.iter_rows(named=True)}}


def node(source: str) -> dict:
    """A repository node from an entry of `sources`: owner/name on GitHub, or a clone URL."""
    if "://" in source:
        return {"repo": config.repo_key_from_url(source), "canonical_url": source, "mirror": None}
    return {"repo": f"github.com/{source}".lower(), "canonical_url": None, "mirror": None}


def planned(project: str, gate: dict, nodes: list[dict], probe: dict, rules: dict, regime: str | None = None) -> dict:
    """What to collect, by the original census's repository rules (census_export.plan)."""
    sources = rules["sources"].get(project)
    if sources:
        nodes = [node(s) for s in sources]
    first = nodes[0]["repo"] if sources else gate.get("repo")
    out = plan({"project": project, "repo": first, "regime": regime}, nodes, probe)
    branch = (rules.get("branches") or {}).get(project)
    if branch:
        out["repos"][0]["branch"] = branch
    return out


def write_configs(plans: dict[str, dict], tracks: dict[str, str], gate: dict[str, dict], checks: dict[str, dict]) -> int:
    """config/projects/<id>.yaml for every project that has none; existing ones are kept."""
    written = 0
    for project, p in plans.items():
        path = config.projects_dir() / f"{project}.yaml"
        old = path.read_text() if path.exists() else ""
        if old and GENERATOR not in old.split("\n", 1)[0]:
            continue  # configured for the pilot or the original census
        g, c = gate.get(project, {}), checks[project]
        doc = {"id": project, "name": project, "layer": None, "basis": f"supplement: {tracks[project]}",
               "regime": p["regime"],
               "repos": [{k: v for k, v in r.items() if not k.startswith("_") and v is not None} for r in p["repos"]],
               "collect": {"git": True, "github_prs": p["github_prs"], "github_issues": p["github_issues"]},
               "supplement": {"track": tracks[project], "t1": g.get("t1_channels"), "t2": g.get("t2_channels"),
                              "licence": c["licence_basis"], "commits_pre": c["commits_pre"], "active_2y": c["active_2y"]}}
        kept = yaml.safe_load(old) if old else {}
        for k in HAND_KEYS:
            doc[k] = kept.get(k) or ([] if k == "policy_paths" else {})
        for k, v in doc["overrides"].items():
            doc[k] = {**doc[k], **v} if isinstance(doc.get(k), dict) and isinstance(v, dict) else v
        path.write_text(f"# Generated by `{GENERATOR}` from the supplement tables.\n"
                        f"# Edit only: {', '.join(HAND_KEYS)} (kept on regeneration).\n"
                        + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=110))
        written += 1
    return written


def main():
    gate = {r["project"]: r for r in load("census_gate").iter_rows(named=True)}
    nodes: dict[str, list[dict]] = {}
    for n in load("census_nodes").filter(pl.col("kind") == "repo").select("component", "repo", "canonical_url", "mirror").iter_rows(named=True):
        nodes.setdefault(n["component"], []).append(n)
    probe, timings = probes(), measured()
    rules = yaml.safe_load((paths.config_dir() / "selection" / "supplement_rules.yaml").read_text())
    checks = {r["project"]: r for r in pl.read_csv(paths.published_dir("selection", "supplement_checks.csv"),
                                                    infer_schema_length=None).iter_rows(named=True)}
    candidates = members()
    drops = dropped(candidates, checks, rules)
    pl.DataFrame([{"project": p, "track": t, "rule": drops[p][0], "reason": drops[p][1]} for p, t in candidates if p in drops]
                 ).sort("rule", "project").write_csv(paths.published_dir("selection", "supplement_dropped.csv"))
    regimes = dict(load("census_decisions").select("project", "regime").iter_rows())
    rows, plans = [], {}
    for project, track in candidates:
        if project in drops:
            continue
        g = gate.get(project, {})
        p = plans[project] = planned(project, g, nodes.get(g.get("component"), []), probe, rules, regimes.get(project))
        if not p["repos"]:
            raise SystemExit(f"{project}: no repository to collect")
        prs, issues = p["prs"] * GROWTH, p["issues"] * GROWTH
        size_mb = sum(r.get("size_mb") or 0 for r in p["repos"])
        commits = checks[project]["commits_all"]
        basis = "probe" if size_mb else "size unknown"
        rows.append({"project": project, "track": track, "prs": round(prs), "issues": round(issues), "basis": basis,
                     "github_hours": hours(prs, timings["prs"]) + hours(issues, timings["issues"]),
                     "git_hours": (size_mb or 0) / CLONE_MB_PER_S / 3600 + (commits or 0) / COMMITS_PER_S / 3600})
    columns = [c for c in load("census_gate").columns if c.endswith("_from")]
    described = {p: next((d for r in plans[p]["repos"] if (d := (probe.get((r.get("github") or "").lower()) or {}).get("description"))), None)
                 for p in plans}
    pl.DataFrame([{
        "project": p, "candidate": (g := gate.get(p, {})).get("candidate"), "description": described[p],
        "evidence": "; ".join(f"{c.removesuffix('_from')}={g[c]}" for c in columns if g.get(c)),
        "track": t, "track_label": TRACKS[t][0], "panel": TRACKS[t][1], "t1_channels": g.get("t1_channels"),
        "t2_channels": g.get("t2_channels"), "commits_pre": checks[p]["commits_pre"],
    } for p, t in candidates if p in plans], infer_schema_length=None).sort("project").write_csv(
        paths.published_dir("selection", "supplement_candidates.csv"))
    df = order(rows)
    df.with_columns(pl.col("github_hours", "git_hours", "hours", "done_by_hour").round(3)).write_csv(
        paths.published_dir("selection", "supplement_order.csv"))
    (paths.config_dir() / "sets" / "supplement.txt").write_text(
        "# The census supplement, shortest estimated collection first. Frozen 2026-12-22.\n"
        "# Generated by little_helper.selection.supplement; see data/selection/supplement_order.csv.\n"
        + "\n".join(df["project"]) + "\n")
    print(f"{write_configs(plans, dict(candidates), gate, checks)} configs written")
    print(f"{df.height} projects, {df['prs'].sum():,} PRs, {df['issues'].sum():,} issues, "
          f"GitHub {df['github_hours'].sum():.0f} h, git {df['git_hours'].sum():.0f} h alongside")
    print(df["basis"].value_counts().rows())
    for c in checkpoints(df):
        print(f"  after {c['hours']:>3} h: {c['projects']:>3} projects, {c['with_reviews']:>3} with PR data")
    return df


if __name__ == "__main__":
    main()
