"""Count what the proposed census extensions would add. Reads the frozen selection tables and
an archived Homebrew snapshot; writes data/selection/extension_candidates.csv and changes no
census decision. Run: uv run python -m little_helper.selection.extension

Tracks (docs/census_extension_proposal.md):
  package_dominant   top 0.1% in every package measure its registry reports
  developer_tool     passes the original gate once Homebrew installs count as a channel
  quiet_core         dropped only for size, but broad (3+ channels) or dominant in Debian in 2022
  new_2020_22        first repository 2020 to Nov 2022: top 0.1% once and three kinds of use
  new_ai_era         first repository Dec 2022 or later: top 0.1% once; each needs a hand check
"""

from __future__ import annotations

import json
import re

import polars as pl
import yaml

from .. import paths
from .census import DER, MIN_COMMITS_PRE, load, norm_repo

SNAPSHOT = "2026-12-21"
PACKAGE = ["lib_dependents_value", "app_dependents_value", "downloads_value"]
NO_DOWNLOADS = ["repo1.maven.org", "proxy.golang.org"]  # these registries publish no download counts
BREW_ALIAS = {"node": "nodejs", "python": "cpython"}


def homebrew() -> list[tuple[int, str, str | None]]:
    """(rank, formula, repository) for homebrew-core formulae by requested installs over a year."""
    raw = paths.raw_dir("homebrew") / SNAPSHOT
    formulae = {f["name"]: f for f in json.loads((raw / "formula.json").read_text())}
    items = json.loads((raw / "install-on-request-365d.json").read_text())["items"]
    counts = sorted(((int(i["count"].replace(",", "")), i["formula"]) for i in items if i["formula"] in formulae),
                    key=lambda x: (-x[0], x[1]))
    out = []
    for rank, (_, name) in enumerate(counts, 1):
        f = formulae[name]
        urls = [(f["urls"].get(k) or {}).get("url") for k in ("head", "stable")] + [f["homepage"]]
        out.append((rank, name, next((r for r in map(norm_repo, urls) if r), None)))
    return out


def brew_ranks(gate: pl.DataFrame, brew) -> dict[str, int]:
    """Best Homebrew rank per pooled project, matched by repository, then by distribution name."""
    by_component = dict(gate.select("component", "project").iter_rows())
    by_repo = {r: p for p, repos in gate.select("project", pl.coalesce("repos", "repo")).iter_rows()
               for r in (repos or "").split(",") if r}
    by_name: dict[str, str] = {}
    for r in load("census_nodes").filter(pl.col("kind").is_in(["repology", "debian"])).sort("kind").iter_rows(named=True):
        if r["component"] in by_component:
            by_name.setdefault(r["name"], by_component[r["component"]])
    best: dict[str, int] = {}
    for rank, name, repo in brew:
        stem = re.sub(r"@.*", "", name)
        p = by_repo.get(repo) or by_name.get(stem) or by_name.get(BREW_ALIAS.get(stem, ""))
        if p:
            best.setdefault(p, rank)
    return best


def table() -> pl.DataFrame:
    gate = load("census_gate")
    decided = load("census_decisions").select("project", "decision", "basis", "reasons_out", census_commits_pre="commits_pre")
    probe = load("census_probe").filter(pl.col("found")).select(
        "commits_pre", "commits_all", "created_at", "archived", "archived_at", "is_fork", repo=pl.lit("github.com/") + pl.col("slug"))
    t = gate.join(decided, on="project", how="left").join(probe, on="repo", how="left")
    t = t.with_columns(
        registry=pl.coalesce("lib_dependents_from", "app_dependents_from", "downloads_from").str.split(":").list.first(),
        brew_rank=pl.col("project").replace_strict(brew_ranks(gate, homebrew()), default=None, return_dtype=pl.Int64),
        package_t1=pl.sum_horizontal([(pl.col(c) >= 0.999).fill_null(False) for c in PACKAGE]))
    distro = pl.max_horizontal("tier_distro_graph", "tier_distro_installs", "tier_distro_packaging") >= 1
    return t.with_columns(kinds_of_use=pl.sum_horizontal(
        [(pl.col(c) >= 0.99).fill_null(False) for c in PACKAGE]
        + [pl.col("tier_containers") >= 1, distro, (pl.col("brew_rank") <= 500).fill_null(False)]))


def tracks(t: pl.DataFrame, t1: int = 100, t2: int = 500) -> dict[str, pl.DataFrame]:
    """`t1`/`t2` are the Homebrew ranks counted as dominant and high."""
    failed = ~pl.col("qualifies") & pl.col("excluded").is_null()
    history = pl.col("commits_pre") >= MIN_COMMITS_PRE
    live = ~pl.col("is_fork").fill_null(False) & ~(pl.col("archived").fill_null(False) & (pl.col("archived_at") < "2022-11-30").fill_null(False))
    entrant = pl.col("basis") == "entrant"
    part = pl.col("repo").str.starts_with("github.com/symfony/")  # read-only pieces of symfony/symfony, already in
    need = pl.when(pl.col("registry").is_in(NO_DOWNLOADS)).then(2).otherwise(3)
    hot, warm = (pl.col("brew_rank") <= t1).fill_null(False), (pl.col("brew_rank") <= t2).fill_null(False)
    n1, n2 = pl.col("n_t1") + hot.cast(int), pl.col("n_t2plus") + warm.cast(int)
    gate2 = ((n1 >= 1) & (n2 >= 2)) | (n2 >= 3)
    size_only = pl.col("reasons_out").str.contains(r"^\d+ commits before 2022-11-30 \(< 300\)$").fill_null(False)
    channels = pl.col("n_t2plus")
    born_ai = pl.col("created_at") >= "2022-12-01"
    sized = pl.col("commits_all") >= MIN_COMMITS_PRE
    return {
        "package_dominant": t.filter(failed & (pl.col("package_t1") >= need) & history & live & ~part.fill_null(False) & ~entrant.fill_null(False)),
        "developer_tool": t.filter(failed & gate2 & ~entrant.fill_null(False) & (history | pl.col("commits_pre").is_null())),
        "quiet_core": t.filter((pl.col("basis") == "gate") & (pl.col("decision") == "out") & size_only & ((channels >= 3) | (pl.col("distro_dependents_tier_pre") == 2))),
        "new_2020_22": t.filter(entrant & ~born_ai & sized & ((pl.col("kinds_of_use") >= 3) | gate2)),
        "new_ai_era": t.filter(entrant & born_ai & sized),
    }


def main():
    t = table()
    review = yaml.safe_load((paths.config_dir() / "selection" / "census_pending_review.yaml").read_text())
    names = [p for v in review.values() for x in (v.values() if isinstance(v, dict) and isinstance(next(iter(v.values())), list) else [list(v)]) for p in x]
    pending = set(t.filter((pl.col("decision") == "check") & (pl.col("basis") == "gate"))["project"])
    assert len(names) == len(set(names)) and set(names) == pending, set(names) ^ pending
    print("pending:", {k: sum(map(len, v.values())) if k in ("in", "out") else len(v) for k, v in review.items()})
    got = tracks(t)
    rows = pl.concat([d.select(pl.lit(k).alias("track"), "project", "repo", "registry", "package_t1", "kinds_of_use", "brew_rank",
                               "t1_channels", "t2_channels", pl.coalesce("commits_pre", "census_commits_pre").alias("commits_pre"),
                               "commits_all", pl.col("created_at").str.slice(0, 10)) for k, d in got.items()]).sort("track", "project")
    rows.write_csv(paths.published_dir("selection", "extension_candidates.csv"))
    print({k: d.height for k, d in got.items()}, "unique", rows["project"].n_unique())
    print("size to confirm:", got["developer_tool"]["commits_pre"].is_null().sum())
    for a, b in ((50, 250), (200, 1000)):
        print(f"Homebrew {a}/{b}:", tracks(t, a, b)["developer_tool"].height)
    dom = t.filter(pl.col("tier_packages") == 2)
    print(dom.group_by("registry").agg(pl.len().alias("dominant"), pl.col("qualifies").mean().round(3).alias("pass_rate")).sort("pass_rate").rows())
    print(got["package_dominant"]["registry"].value_counts(sort=True).rows())


if __name__ == "__main__":
    main()
