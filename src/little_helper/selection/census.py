"""The census: a mechanically nominated pool of projects, grouped and put through the gate.

Stages (each reads the previous one's output under $LH_DATA_DIR/derived/selection/):

  pool     every identifier that reaches T2 in some lens (capped per package registry),
           grouped into projects by shared upstream repository -> census_nodes, census_pool
  lookup   every package published from each pooled repository (ecosyste.ms lookup by
           repository URL), so a project's package signals are complete, not just the
           packages that happened to be nominated
  gate     the pilot's significance gate (score.py) on each project, max over identifiers

The unit is the project. Identifiers are nodes; edges join a node to the repository it
names, a Repology project to the Debian sources and language packages it groups, and a
hand-mapped candidate (config/selection/candidates.yaml) to everything it lists. Each
connected component is one project.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter, defaultdict
from urllib.parse import quote

import httpx
import polars as pl
import yaml

from .. import paths
from .audit import DEBIAN_INFRA
from .harvest import ECOSYSTEMS_REGISTRIES, UA, Recorder, get
from .score import CANDIDATES, CHANNELS, TIERS, tier
from .signals import latest, read

DER = paths.derived_dir("selection")

# Hosts whose URLs name a repository as host/owner/repo (GitLab: host/group/.../repo).
FORGES = re.compile(
    r"^(github\.com|gitlab\.com|codeberg\.org|bitbucket\.org|git\.sr\.ht|invent\.kde\.org|"
    r"gitlab\.[\w.-]+|salsa\.debian\.org|framagit\.org|gitea\.com|forge\.[\w.-]+|code\.videolan\.org|"
    r"git\.openldap\.org|git\.lysator\.liu\.se|pagure\.io|foss\.heptapod\.net)$")
REPOLOGY_LANG = {"pypi": "pypi.org", "crates_io": "crates.io", "rubygems": "rubygems.org"}


def norm_repo(url: str | None) -> str | None:
    """Canonical 'host/owner/repo' for a forge URL, lowercased; None if not a forge repo."""
    if not url:
        return None
    u = url.strip().lower()
    u = re.sub(r"^(git\+)?(https?|git|ssh|git\+ssh)://", "", u)
    u = re.sub(r"^git@([^:/]+):", r"\1/", u)
    u = re.sub(r"^[^@/]+@", "", u)  # user@host
    u = u.removeprefix("www.").split("#")[0].split("?")[0]
    host, _, rest = u.partition("/")
    host = host.split(":")[0]
    if not FORGES.match(host):
        return None
    parts = [p for p in rest.split("/") if p]
    if (host.startswith("gitlab") or host.startswith("forge.") or host in (
            "invent.kde.org", "salsa.debian.org", "framagit.org", "code.videolan.org", "git.openldap.org",
            "git.lysator.liu.se", "foss.heptapod.net")):
        parts = parts[: parts.index("-")] if "-" in parts else parts
        parts = parts[:3] if len(parts) > 2 and parts[-1] in ("tree", "blob", "issues", "merge_requests") else parts
    else:
        parts = parts[:2]
    if len(parts) < 2:
        return None
    parts[-1] = parts[-1].removesuffix(".git")
    if host == "github.com" and parts[0] in ("sponsors", "orgs", "topics", "features", "marketplace", "apps"):
        return None
    return "/".join([host, *parts])


def any_repo(url: str | None) -> str | None:
    """A forge repo as norm_repo gives it, else any repository URL as lowercased host/path
    (Savannah, kernel.org, googlesource, Fossil, Mercurial, Subversion)."""
    if not url:
        return None
    r = norm_repo(url)
    if r:
        return r
    u = re.sub(r"^(git\+)?(https?|git|ssh|svn)://", "", url.strip().lower()).rstrip("/")
    return u.removesuffix(".git") or None


class UnionFind:
    def __init__(self):
        self.parent: dict[str, str] = {}

    def add(self, x: str) -> None:
        self.parent.setdefault(x, x)

    def find(self, x: str) -> str:
        self.add(x)
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def load(name: str) -> pl.DataFrame:
    return pl.read_parquet(DER / f"{name}.parquet")


# --------------------------------------------------------------------------- pool

def _repology_links() -> dict[str, dict]:
    """Repology project -> its Debian sources and language-registry package names."""
    out: dict[str, dict] = {}
    run = latest("repology")
    for f in sorted(run.glob("projects_p*.json.gz")):
        for proj, pkgs in json.loads(read(f)).items():
            d = out.setdefault(proj, {"debian": set(), "packages": set()})
            for p in pkgs:
                src = p.get("srcname")
                if not src:
                    continue
                if p["repo"].startswith("debian_"):
                    d["debian"].add(src)
                elif p["repo"] in REPOLOGY_LANG:
                    d["packages"].add(f"{REPOLOGY_LANG[p['repo']]}:{src}")
    return out


def debian_nominated() -> pl.DataFrame:
    """Debian sources at T2 or better in a Debian lens (or Essential), minus Debian's own tooling."""
    t2 = TIERS["distro_dependents"][1]
    # Outer join: popcon counts installs of versioned sources that sid no longer carries
    # (boost1.83 while sid has boost1.92), and those installs still count.
    deb = load("debian_now").join(load("popcon").select("source", "inst", "inst_pct"), on="source", how="full",
                                  coalesce=True).with_columns(pl.col("essential").fill_null(False))
    deb = deb.with_columns(pl.max_horizontal("pagerank_runtime_pct", "pagerank_build_pct").alias("dist_pct"))
    return deb.filter(((pl.col("dist_pct") >= t2) | (pl.col("inst_pct") >= TIERS["distro_installs"][1])
                       | pl.col("essential")) & ~pl.col("source").str.contains(DEBIAN_INFRA.pattern))


def build_pool() -> tuple[pl.DataFrame, pl.DataFrame]:
    uf = UnionFind()
    nodes: dict[str, dict] = {}

    def node(nid: str, kind: str, **attrs) -> str:
        n = nodes.setdefault(nid, {"node": nid, "kind": kind})
        n.update({k: v for k, v in attrs.items() if v is not None})
        uf.add(nid)
        return nid

    # GitHub renames and transfers (facebook/react -> react/react): the probe records each
    # repository's current name, so identifiers naming the old one join the same project.
    probe_path = DER / "census_probe.parquet"
    renames = {}
    if probe_path.exists():
        pr = pl.read_parquet(probe_path).filter(pl.col("found").fill_null(False))
        renames = {f"github.com/{a}": f"github.com/{b.lower()}" for a, b in pr.select("slug", "name_with_owner").iter_rows()
                   if a != b.lower()}
        # Repositories GitHub no longer has (deleted accounts, removed mirrors) name no history.
        gone = set(pl.read_parquet(probe_path).filter(pl.col("found") == False)["slug"])
        renames.update({f"github.com/{g}": None for g in gone})

    def link_repo(nid: str, url: str | None, via: str) -> None:
        r = norm_repo(url)
        r = renames.get(r, r)
        if r:
            node(f"repo:{r}", "repo", repo=r)
            uf.union(nid, f"repo:{r}")
            nodes[nid].setdefault("repo_via", via)

    # Language packages: each registry's top N by every measure, plus the critical set.
    eco = load("ecosystems_top")
    for p in eco.iter_rows(named=True):
        nid = node(f"pkg:{p['registry']}:{p['name']}", "package", registry=p["registry"], name=p["name"],
                   nominated=True, nominated_by=p["nominated_by"])
        link_repo(nid, p["repository_url"] or p.get("homepage"), "ecosystems")
        if not norm_repo(p["repository_url"]) and p.get("repo_full_name"):
            link_repo(nid, "https://github.com/" + p["repo_full_name"], "ecosystems_repo_metadata")

    # Debian sources at T2+.
    deb = debian_nominated()
    up_path = DER / "census_debian_upstream.parquet"
    upstream = dict(pl.read_parquet(up_path).select("source", "repo").iter_rows()) if up_path.exists() else {}
    deb_names = set(deb["source"])
    for d in deb.iter_rows(named=True):
        nid = node(f"deb:{d['source']}", "debian", name=d["source"], nominated=True, nominated_by="debian")
        link_repo(nid, d["homepage"], "debian_homepage")
        link_repo(nid, upstream.get(d["source"]), "debian_upstream")

    # Repology: projects in >= 30 families are harvested; >= 70 (T2) nominate, all of them link.
    rep = load("repology")
    links = _repology_links()
    t2_fam = TIERS["distro_packaging"][1]
    pkg_names = {f"{p['registry']}:{p['name']}" for p in eco.select("registry", "name").iter_rows(named=True)}
    for r in rep.iter_rows(named=True):
        nominated = r["n_families_approx"] >= t2_fam
        lk = links.get(r["project"], {"debian": set(), "packages": set()})
        linked = [f"deb:{s}" for s in lk["debian"] if s in deb_names] + \
                 [f"pkg:{k}" for k in lk["packages"] if k in pkg_names]
        if not nominated and not linked:
            continue
        nid = node(f"rep:{r['project']}", "repology", name=r["project"], families=r["n_families_approx"],
                   nominated=nominated, nominated_by="repology" if nominated else None)
        for other in linked:
            uf.union(nid, other)

    # Docker official images (all ~181 harvested); mapped to projects by hand.
    dock = load("dockerhub")
    dmap = yaml.safe_load((paths.config_dir() / "selection" / "docker_map.yaml").read_text()) or {}
    for d in dock.iter_rows(named=True):
        m = dmap.get(d["image"]) or {}
        nid = node(f"dock:{d['image']}", "docker", name=d["image"], pulls=d["pull_count"],
                   nominated=d["pull_count"] >= TIERS["container"][1], nominated_by="docker",
                   excluded=m.get("exclude"))
        if m.get("repo"):
            link_repo(nid, m["repo"], "docker_map")
        if m.get("project"):
            uf.union(nid, f"cand:{m['project']}")

    # The pilot's hand-mapped candidates: seeds that join everything they list.
    deb_all = set(load("debian_now")["source"]) | set(load("popcon")["source"])
    for c in yaml.safe_load(CANDIDATES.read_text()):
        nid = node(f"cand:{c['id']}", "candidate", name=c["id"], managed=c.get("managed", 0) or None,
                   first_release=str(c["first_release"])[:10] if c.get("first_release") else None, layer=c.get("layer"))
        if c.get("github"):
            link_repo(nid, "https://github.com/" + c["github"], "candidates")
        for k in c.get("packages", []):
            uf.union(nid, node(f"pkg:{k}", "package", registry=k.split(":", 1)[0], name=k.split(":", 1)[1]))
        for dname in c.get("debian", []):
            names = [s for s in deb_all if re.fullmatch(dname[1:], s)] if dname.startswith("^") else [dname]
            for s in names:
                uf.union(nid, node(f"deb:{s}", "debian", name=s))
        if c.get("repology"):
            uf.union(nid, node(f"rep:{c['repology']}", "repology", name=c["repology"]))
        if c.get("docker"):
            uf.union(nid, node(f"dock:{c['docker']}", "docker", name=c["docker"]))

    # Hand mappings (config/selection/census_map.yaml).
    cmap = yaml.safe_load((paths.config_dir() / "selection" / "census_map.yaml").read_text()) or {}
    for key, m in cmap.items():
        if key not in nodes:
            continue
        if m.get("exclude"):
            nodes[key]["excluded"] = m["exclude"]
        if m.get("check"):
            nodes[key]["check"] = True
        if m.get("repo"):
            r = any_repo(m["repo"])
            node(f"repo:{r}", "repo", repo=r, canonical_url=m["repo"], mirror=norm_repo(m.get("mirror")))
            uf.union(key, f"repo:{r}")
            nodes[key]["repo_via"] = "census_map"
        if m.get("project"):
            target = f"cand:{m['project']}" if f"cand:{m['project']}" in nodes else \
                node(f"grp:{m['project']}", "group", name=m["project"])
            uf.union(key, target)

    df = pl.DataFrame([{**n, "component": uf.find(n["node"])} for n in nodes.values()], infer_schema_length=None)
    projects = _projects(df)
    df = df.join(projects.select("component", "project"), on="component", how="left")
    return df, projects


def _projects(nodes: pl.DataFrame) -> pl.DataFrame:
    """One row per component that holds at least one nominated identifier."""
    rows = []
    for (comp,), g in nodes.group_by("component"):
        if not g["nominated"].fill_null(False).any():
            continue
        kinds = Counter(g["kind"])
        repos = g.filter(pl.col("kind") == "repo")["repo"].to_list()
        # The repository most identifiers point to; candidates' own mapping wins.
        cand = g.filter(pl.col("kind") == "candidate")
        primary = None
        if cand.height:
            primary = next((r for r in repos if r == norm_repo("https://github.com/" + (cand["name"][0]))), None)
        if repos:
            primary = primary or sorted(repos, key=lambda r: (-(r.startswith("github.com/")), r))[0]
        grp = g.filter(pl.col("kind") == "group")
        name = (cand["name"][0] if cand.height else grp["name"][0] if grp.height else
                primary.split("/")[-1] if primary else
                (g.filter(pl.col("kind") == "repology")["name"].head(1).to_list()
                 or g.filter(pl.col("kind") == "debian")["name"].head(1).to_list()
                 or g["node"].head(1).to_list())[0].split(":")[-1])
        mirrors = [m for m in (g["mirror"].drop_nulls().to_list() if "mirror" in g.columns else [])]
        excluded = sorted(set(g["excluded"].drop_nulls())) if "excluded" in g.columns else []
        all_excluded = bool(excluded)  # hand exclusions name the whole component (census_map.yaml)
        rows.append({"component": comp, "name": name, "candidate": cand["name"][0] if cand.height else None,
                     "group": grp["name"][0] if grp.height else None,
                     "mirror": mirrors[0] if mirrors else None,
                     "excluded": "; ".join(excluded) if all_excluded and not cand.height else None,
                     "check": bool(g["check"].fill_null(False).any()) if "check" in g.columns else False,
                     "repo": primary, "n_repos": len(repos), "repos": ",".join(sorted(repos)) or None,
                     "n_packages": kinds.get("package", 0), "n_debian": kinds.get("debian", 0),
                     "n_repology": kinds.get("repology", 0), "n_docker": kinds.get("docker", 0),
                     "nominated_by": ",".join(sorted({x for x in g["nominated_by"].drop_nulls()}))})
    df = pl.DataFrame(rows, infer_schema_length=None)
    # Stable, readable ids: the candidate id, else the repo name, disambiguated by owner.
    base = [r["candidate"] or r["group"] or r["name"] for r in df.iter_rows(named=True)]
    dup = Counter(base)
    ids = []
    # Candidates and groups keep their names; other duplicates take the owner too.
    df = df.sort(by=[pl.col("candidate").is_null(), pl.col("group").is_null(), "component"])
    base = [r["candidate"] or r["group"] or r["name"] for r in df.iter_rows(named=True)]
    for b, r in zip(base, df.iter_rows(named=True)):
        if dup[b] > 1 and not r["candidate"] and not r["group"] and r["repo"]:
            b = "-".join(r["repo"].split("/")[1:])
        ids.append(re.sub(r"[^a-z0-9._-]+", "-", b.lower()).strip("-"))
    seen = Counter()
    out = []
    for i in ids:
        seen[i] += 1
        out.append(i if seen[i] == 1 else f"{i}-{seen[i]}")
    return df.with_columns(pl.Series("project", out)).sort("project")


def main_pool():
    nodes, projects = build_pool()
    nodes.write_parquet(DER / "census_nodes.parquet")
    projects.write_parquet(DER / "census_pool.parquet")
    big = projects.sort("n_packages", descending=True).head(5).select("project", "n_packages", "n_repos")
    print(f"pool: {nodes.height:,} identifiers -> {projects.height:,} projects")
    print(f"  with a repository: {projects['repo'].is_not_null().sum():,}; largest components:\n{big}")


# --------------------------------------------------------------------------- lookup

def main_lookup(limit: int | None = None):
    """All packages ecosyste.ms knows for each pooled repository (cached, resumable)."""
    # Only where it can change the outcome: not passing yet, packages channel below T1, and
    # standing somewhere (a project with no T2 anywhere cannot pass on one more channel).
    g = load("census_gate")
    g = g.filter(~pl.col("qualifies") & (pl.col("tier_packages") < 2) & (pl.col("n_t2plus") >= 1))
    repos = sorted({r for rs in g["repos"].drop_nulls() for r in rs.split(",")})
    cache = paths.raw_dir("ecosystems_lookup")
    done = set()
    for m in sorted(cache.glob("*/manifest.json")) if cache.exists() else []:
        done |= {e["key"] for e in json.loads(m.read_text())["entries"]}
    todo = [r for r in repos if r not in done][:limit]
    print(f"lookup: {len(repos):,} repositories, {len(done):,} cached, {len(todo):,} to fetch")
    if not todo:
        return
    rec = Recorder("ecosystems_lookup")
    try:
        with httpx.Client(headers={"User-Agent": UA}, timeout=120, follow_redirects=True) as c:
            for i, r in enumerate(todo, 1):
                url = f"https://packages.ecosyste.ms/api/v1/packages/lookup?repository_url={quote('https://' + r, safe='')}"
                resp = get(c, url)
                rec.save(re.sub(r"[^\w.-]", "_", r) + ".json", url, resp.content, compress=True, key=r)
                if i % 250 == 0:
                    print(f"  {i:,}/{len(todo):,}")
                time.sleep(0.4)
    finally:
        rec.close()


def lookup_packages() -> pl.DataFrame:
    from .signals import _eco_row
    rows = []
    cache = paths.raw_dir("ecosystems_lookup")
    for m in sorted(cache.glob("*/manifest.json")) if cache.exists() else []:
        for e in json.loads(m.read_text())["entries"]:
            for p in json.loads(read(paths.resolve_data_file(e["file"]))) or []:
                reg = (p.get("registry") or {}).get("name") if isinstance(p.get("registry"), dict) else p.get("registry_name")
                if reg in ECOSYSTEMS_REGISTRIES:  # the eight registries the gate's percentiles come from
                    rows.append({**_eco_row(p, reg), "lookup_repo": e["key"]})
    return pl.DataFrame(rows, infer_schema_length=None) if rows else pl.DataFrame()


# --------------------------------------------------------------------------- gate

def _pct(rank) -> float | None:
    """ecosyste.ms rankings are 'top X percent of the registry'; convert to a percentile."""
    return None if rank is None else 1 - rank / 100


def gate() -> pl.DataFrame:
    nodes, projects = load("census_nodes"), load("census_pool")
    comp_of = dict(zip(projects["component"], projects["project"]))
    # Package signals: nominated packages, the candidates' packages, and every package
    # published from a pooled repository (lookup).
    eco = load("ecosystems_top")
    lk = lookup_packages()
    pk = pl.concat([eco, lk], how="diagonal_relaxed") if lk.height else eco
    pk = pk.unique(["registry", "name"], keep="first")
    crit_dl_median = dict(load("ecosystems").group_by("registry").agg(pl.col("downloads").median()).iter_rows())
    pkg_proj: dict[str, str] = {}
    for r in nodes.filter(pl.col("kind") == "package").iter_rows(named=True):
        if r["component"] in comp_of:
            pkg_proj[f"{r['registry']}:{r['name']}"] = comp_of[r["component"]]
    repo_proj = {r["repo"]: comp_of[r["component"]] for r in nodes.filter(pl.col("kind") == "repo").iter_rows(named=True)
                 if r["component"] in comp_of}

    best: dict[str, dict] = defaultdict(dict)

    def bump(pid: str, key: str, val, src: str):
        if val is None:
            return
        cur = best[pid].get(key)
        if cur is None or val > cur[0]:
            best[pid][key] = (val, src)

    for p in pk.iter_rows(named=True):
        key = f"{p['registry']}:{p['name']}"
        pid = pkg_proj.get(key) or repo_proj.get(norm_repo(p.get("repository_url")) or "") or repo_proj.get(p.get("lookup_repo") or "")
        if not pid:
            continue
        bump(pid, "lib_dependents", _pct(p["rank_dependent_packages"]), key)
        bump(pid, "app_dependents", _pct(p["rank_dependent_repos"]), key)
        dl = _pct(p["rank_downloads"])
        # Stale-ranking fallback (score.py): raw downloads at the registry's critical-set median = T1.
        med = crit_dl_median.get(p["registry"])
        if med and p["downloads"] and p["downloads"] >= med:
            dl = max(dl or 0, TIERS["downloads"][0])
        bump(pid, "downloads", dl, key)
        bump(pid, "container_pkg", p["docker_dependents_count"], key)
        bump(pid, "pkg_first_release", None, key)

    deb = {r["source"]: r for r in load("debian_now").iter_rows(named=True)}
    pop = dict(load("popcon").select("source", "inst_pct").iter_rows())
    pre = {r["source"]: r for r in load("debian_pre").iter_rows(named=True)}
    for r in nodes.filter(pl.col("kind") == "debian").iter_rows(named=True):
        pid = comp_of.get(r["component"])
        if not pid:
            continue
        bump(pid, "distro_installs", pop.get(r["name"]), r["name"])
        d = deb.get(r["name"])
        if not d:
            continue
        dist = max(x for x in (d["pagerank_runtime_pct"], d["pagerank_build_pct"], 0) if x is not None)
        bump(pid, "distro_dependents", TIERS["distro_dependents"][0] if d["essential"] else dist, r["name"])
        p0 = pre.get(r["name"])
        if p0:
            bump(pid, "distro_dependents_pre", max(p0["pagerank_runtime_pct"], p0["pagerank_build_pct"]), r["name"])
    for kind, lens, col in (("repology", "distro_packaging", "families"), ("docker", "container", "pulls"),
                            ("candidate", "managed", "managed")):
        if col not in nodes.columns:
            continue
        for r in nodes.filter(pl.col("kind") == kind).iter_rows(named=True):
            pid = comp_of.get(r["component"])
            if pid and not (kind == "docker" and r.get("excluded")):
                bump(pid, lens, r.get(col), r["name"])

    first_release = {comp_of[r["component"]]: r["first_release"] for r in
                     nodes.filter((pl.col("kind") == "candidate") & pl.col("first_release").is_not_null()).iter_rows(named=True)
                     if r["component"] in comp_of} if "first_release" in nodes.columns else {}

    rows = []
    for p in projects.iter_rows(named=True):
        pid = p["project"]
        b = best.get(pid, {})
        lens = {l: tier(b[l][0] if l in b else None, l) for l in TIERS}
        tiers = {ch: max(lens[l] for l in ls) for ch, ls in CHANNELS.items()}
        n_t1 = sum(v == 2 for v in tiers.values())
        n_t2 = sum(v >= 1 for v in tiers.values())
        row = {**p, **{f"tier_{k}": v for k, v in tiers.items()},
               **{f"{l}_value": b[l][0] if l in b else None for l in TIERS},
               **{f"{l}_from": b[l][1] if l in b else None for l in TIERS},
               "n_t1": n_t1, "n_t2plus": n_t2,
               "t1_channels": ",".join(k for k, v in tiers.items() if v == 2) or None,
               "t2_channels": ",".join(k for k, v in tiers.items() if v == 1) or None,
               "qualifies_dominance": n_t1 >= 1 and n_t2 >= 2, "qualifies_breadth": n_t2 >= 3,
               "fast_t1": any(tiers[ch] == 2 for ch in ("packages", "containers", "managed")),
               "first_release_hand": first_release.get(pid),
               "distro_dependents_tier_pre": tier(b["distro_dependents_pre"][0], "distro_dependents")
               if "distro_dependents_pre" in b else 0}
        row["qualifies"] = row["qualifies_dominance"] or row["qualifies_breadth"]
        rows.append(row)
    out = pl.DataFrame(rows, infer_schema_length=None)
    out.write_parquet(DER / "census_gate.parquet")
    q = out.filter(pl.col("qualifies"))
    print(f"gate: {out.height:,} projects; {q.height:,} pass (dominance {out['qualifies_dominance'].sum():,}, "
          f"breadth only {(out['qualifies_breadth'] & ~out['qualifies_dominance']).sum():,}); "
          f"{(~out['qualifies'] & out['fast_t1']).sum():,} more could pass the entrant gate")
    return out


# --------------------------------------------------------------------------- upstream

def main_upstream():
    """Upstream repository of each gate-passing project that has none, from the Debian
    package's debian/upstream/metadata (Repository, Repository-Browse) on sources.debian.org."""
    g = load("census_gate").filter((pl.col("qualifies") | pl.col("fast_t1")) & pl.col("repo").is_null())
    nodes = load("census_nodes")
    comps = set(g["component"])
    srcs = sorted(set(nodes.filter((pl.col("kind") == "debian") & pl.col("component").is_in(list(comps)))["name"]))
    cache = paths.raw_dir("debian_upstream")
    done = set()
    for m in sorted(cache.glob("*/manifest.json")) if cache.exists() else []:
        done |= {e["key"] for e in json.loads(m.read_text())["entries"]}
    todo = [x for x in srcs if x not in done]
    print(f"upstream: {g.height:,} passing projects without a repository; {len(srcs):,} Debian sources, "
          f"{len(todo):,} to fetch")
    if todo:
        rec = Recorder("debian_upstream")
        try:
            with httpx.Client(headers={"User-Agent": UA}, timeout=60, follow_redirects=True) as c:
                for src in todo:
                    api = f"https://sources.debian.org/api/src/{quote(src)}/latest/debian/upstream/metadata/"
                    r = c.get(api)
                    raw = r.json().get("raw_url") if r.status_code == 200 and "json" in r.headers.get("content-type", "") else None
                    if raw:
                        body = get(c, "https://sources.debian.org" + raw).content
                        rec.save(re.sub(r"[^\w.+-]", "_", src) + ".yaml", "https://sources.debian.org" + raw, body, key=src, status=200)
                    else:
                        rec.save(re.sub(r"[^\w.+-]", "_", src) + ".none", api, b"", key=src, status=r.status_code)
                    time.sleep(0.3)
        finally:
            rec.close()
    rows = []
    for m in sorted(cache.glob("*/manifest.json")):
        for e in json.loads(m.read_text())["entries"]:
            if e.get("status") != 200:
                continue
            text = paths.resolve_data_file(e["file"]).read_text(errors="replace")
            try:
                y = yaml.safe_load(text)
            except yaml.YAMLError:
                y = None
            if not isinstance(y, dict):
                continue
            for field in ("Repository", "Repository-Browse"):
                v = y.get(field)
                if isinstance(v, str) and norm_repo(v):
                    rows.append({"source": e["key"], "repo": norm_repo(v), "field": field})
                    break
    df = pl.DataFrame(rows, schema={"source": pl.String, "repo": pl.String, "field": pl.String})
    df.unique("source", keep="first").write_parquet(DER / "census_debian_upstream.parquet")
    print(f"upstream: {df['source'].n_unique():,} Debian sources mapped to a forge repository")


# --------------------------------------------------------------------------- probe

CUTOFF = "2022-11-30T00:00:00Z"  # ChatGPT's release: size before it is measured, activity after is not
REPO_FIELDS = """
  nameWithOwner url isFork parent { nameWithOwner } isMirror mirrorUrl isArchived archivedAt
  createdAt pushedAt hasIssuesEnabled description homepageUrl diskUsage licenseInfo { spdxId }
  merged: pullRequests(states: MERGED) { totalCount }
  closed: pullRequests(states: CLOSED) { totalCount }
  open: pullRequests(states: OPEN) { totalCount }
  issues { totalCount }
  defaultBranchRef { name target { ... on Commit {
    pre: history(until: "%s") { totalCount } all: history { totalCount } } } }
""" % CUTOFF
LIGHT_FIELDS = REPO_FIELDS.replace('pre: history(until: "%s") { totalCount } ' % CUTOFF, "")


def probe_repo(row: dict) -> str | None:
    """The GitHub repository that stands for a project's history: its primary repository,
    or a GitHub mirror of it."""
    if row.get("repo") and row["repo"].startswith("github.com/"):
        return row["repo"]
    if row.get("mirror"):
        return row["mirror"]
    return None


def _probe_batch(api, slugs: list[str], rec: Recorder, out: dict, fields: str = None) -> None:
    fields = fields or REPO_FIELDS
    from .. import ghapi
    parts = []
    for j, s in enumerate(slugs):
        o, n = s.split("/", 1)
        parts.append(f'r{j}: repository(owner: {json.dumps(o)}, name: {json.dumps(n)}) {{ {fields} }}')
    q = "query { " + " ".join(parts) + " rateLimit { cost remaining resetAt } }"
    try:
        body, meta = api.execute(q, {})
    except ghapi.HeavyQuery:
        # Commit counts on very large histories can time out server-side: split, and for a
        # single repository fall back to a query without the pre-cutoff count.
        if len(slugs) > 1:
            mid = len(slugs) // 2
            _probe_batch(api, slugs[:mid], rec, out, fields)
            _probe_batch(api, slugs[mid:], rec, out, fields)
        elif fields is REPO_FIELDS:
            _probe_batch(api, slugs, rec, out, LIGHT_FIELDS)
        else:
            out[slugs[0]] = {"_heavy": True}
        return
    except ghapi.NotFound:
        # One missing repository fails the whole aliased query: split to find it.
        if len(slugs) == 1:
            out[slugs[0]] = None
            return
        mid = len(slugs) // 2
        _probe_batch(api, slugs[:mid], rec, out, fields)
        _probe_batch(api, slugs[mid:], rec, out, fields)
        return
    rec.save(f"batch_{len(rec.entries):05d}.json", "https://api.github.com/graphql",
             json.dumps(body).encode(), compress=True, repos=slugs)
    for j, s in enumerate(slugs):
        out[s] = (body.get("data") or {}).get(f"r{j}")


def main_probe():
    """GitHub facts for every gate-passing project (and entrant-gate hopefuls) with a GitHub repo."""
    from .. import ghapi
    g = load("census_gate").filter((pl.col("qualifies") | pl.col("fast_t1")) & pl.col("excluded").is_null())
    want = set()
    for r in g.iter_rows(named=True):
        gh = probe_repo(r)
        if gh:
            want.add(gh.split("/", 1)[1])
        # Every GitHub repository of a multi-repository project, so the export can tell
        # mirrors and subtree splits from the repository where review happens.
        for x in (r.get("repos") or "").split(","):
            if x.startswith("github.com/"):
                want.add(x.split("/", 1)[1])
    old_path = DER / "census_probe.parquet"
    old = pl.read_parquet(old_path) if old_path.exists() else None
    have = set(old["slug"]) if old is not None else set()
    out: dict = {}
    raw = paths.raw_dir("census_probe")
    for m in sorted(raw.glob("*/manifest.json")) if raw.exists() else []:
        for e in json.loads(m.read_text())["entries"]:
            body = json.loads(read(paths.resolve_data_file(e["file"])))
            for j, sl in enumerate(e["repos"]):
                v = (body.get("data") or {}).get(f"r{j}")
                if v is not None or sl not in out:
                    out[sl] = v
    have |= {k.lower() for k in out}
    slugs = sorted(s for s in want if s.lower() not in have)
    print(f"probe: {len(want):,} GitHub repositories for {g.height:,} projects; {len(slugs):,} not probed yet")
    api = ghapi.GraphQL()
    rec = Recorder("census_probe")
    try:
        for i in range(0, len(slugs), 20):
            _probe_batch(api, slugs[i:i + 20], rec, out)
            if (i // 20) % 25 == 0:
                print(f"  {i + 20:,}/{len(slugs):,} ({api.points_used} points)")
    finally:
        rec.close()
        api.close()
    rows = []
    for s, r in out.items():
        if r is None or r.get("_heavy"):
            rows.append({"slug": s.lower(), "found": False if r is None else None})
            continue
        t = ((r.get("defaultBranchRef") or {}).get("target") or {})
        rows.append({
            "slug": s.lower(), "found": True, "name_with_owner": r["nameWithOwner"],
            "is_fork": r["isFork"], "parent": (r.get("parent") or {}).get("nameWithOwner"),
            "is_mirror": r["isMirror"], "mirror_url": r.get("mirrorUrl"), "archived": r["isArchived"],
            "archived_at": r.get("archivedAt"), "created_at": r["createdAt"], "pushed_at": r["pushedAt"],
            "issues_enabled": r["hasIssuesEnabled"], "description": r.get("description"),
            "homepage": r.get("homepageUrl"), "disk_mb": round((r.get("diskUsage") or 0) / 1024, 1),
            "spdx": (r.get("licenseInfo") or {}).get("spdxId"),
            "merged_prs": r["merged"]["totalCount"], "closed_prs": r["closed"]["totalCount"],
            "open_prs": r["open"]["totalCount"], "issues": r["issues"]["totalCount"],
            "default_branch": (r.get("defaultBranchRef") or {}).get("name"),
            "commits_pre": (t.get("pre") or {}).get("totalCount"), "commits_all": (t.get("all") or {}).get("totalCount"),
        })
    df = pl.DataFrame(rows, infer_schema_length=None)
    if old is not None:
        df = pl.concat([old, df], how="diagonal_relaxed").unique("slug", keep="last")
    df.write_parquet(DER / "census_probe.parquet")
    print(f"probe: {df.height:,} rows, {(~df['found']).sum():,} not found, {api.requests:,} requests, "
          f"{api.points_used:,} points")


# --------------------------------------------------------------------------- gitprobe

def clone_url(row: dict, nodes: pl.DataFrame) -> str | None:
    canon = nodes.filter((pl.col("component") == row["component"]) & (pl.col("kind") == "repo")
                         & (pl.col("repo") == row["repo"]))
    if "canonical_url" in canon.columns and canon.height and canon["canonical_url"][0]:
        return canon["canonical_url"][0]
    return f"https://{row['repo']}.git" if row.get("repo") else None


def git_history(url: str, work) -> dict:
    """Commit counts and first/last dates from a commits-only clone (no trees, no blobs)."""
    import shutil
    import subprocess
    d = work / "probe.git"
    shutil.rmtree(d, ignore_errors=True)
    env = {"GIT_TERMINAL_PROMPT": "0", "PATH": "/usr/bin:/bin"}
    try:
        r = subprocess.run(["git", "clone", "--bare", "--filter=tree:0", "--no-tags", "--single-branch", url, str(d)],
                           capture_output=True, text=True, timeout=1800, env=env)
        if r.returncode != 0:
            return {"git_error": (r.stderr.strip().splitlines() or ["clone failed"])[-1][:200]}

        def git(*a):
            return subprocess.run(["git", "-C", str(d), *a], capture_output=True, text=True, timeout=600,
                                  env=env).stdout.strip()
        dates = git("log", "--format=%cI", "--reverse", "--max-parents=1000", "HEAD").splitlines()
        authors_pre = set(git("log", f"--before={CUTOFF}", "--format=%aE", "HEAD").splitlines())
        return {"commits_all": int(git("rev-list", "--count", "HEAD") or 0),
                "commits_pre": int(git("rev-list", "--count", f"--before={CUTOFF}", "HEAD") or 0),
                "authors_pre": len(authors_pre), "first_commit": dates[0] if dates else None,
                "last_commit": dates[-1] if dates else None, "git_error": None}
    except subprocess.TimeoutExpired:
        return {"git_error": "timeout"}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _alternates(url: str) -> list[str]:
    """Other transports for the same repository, tried when HTTPS fails."""
    m = re.match(r"https?://([^/]+)/(.+)$", url)
    if not m:
        return []
    host, path = m.groups()
    path = path.rstrip("/")
    alts = [f"git://{host}/{path}", f"http://{host}/{path}"]
    if host.startswith("git.savannah."):
        alts.insert(0, f"git://{host}/{path.removeprefix('git/')}")
    return alts


def _group_history(r: dict, nodes: pl.DataFrame, work) -> dict:
    """A multi-repository community: commits summed over its repositories."""
    reps = nodes.filter((pl.col("component") == r["component"]) & (pl.col("kind") == "repo"))
    tot = {"commits_all": 0, "commits_pre": 0, "authors_pre": 0}
    errors = []
    for rr in reps.iter_rows(named=True):
        url = (f"https://{rr['mirror']}.git" if rr.get("mirror") else None) or rr.get("canonical_url") or f"https://{rr['repo']}.git"
        h = git_history(url, work)
        for alt in _alternates(url) if h.get("git_error") else []:
            time.sleep(5)
            h = git_history(alt, work)
            if not h.get("git_error"):
                break
        if h.get("git_error"):
            errors.append(f"{rr['repo']}: {h['git_error']}")
            continue
        for k in tot:
            tot[k] += h.get(k) or 0
    print(f"  {r['project']}: {tot['commits_pre']} commits before cutoff over {reps.height} repositories"
          f"{' (' + str(len(errors)) + ' failed)' if errors else ''}")
    if errors and len(errors) == reps.height:  # nothing measured: unknown, not zero
        tot = {k: None for k in tot}
    return {"project": r["project"], "url": f"{reps.height} repositories", **tot,
            "git_error": "; ".join(errors) if errors and len(errors) == reps.height else None}


def main_gitprobe():
    """History size for passing projects whose repository is not on GitHub (no mirror)."""
    g = load("census_gate").filter(pl.col("qualifies") & pl.col("excluded").is_null() & pl.col("repo").is_not_null())
    # Projects whose history is not on GitHub, and groups (several repositories) on other hosts.
    g = g.filter((~pl.col("repo").str.starts_with("github.com/") & pl.col("mirror").is_null())
                 | (pl.col("group").is_not_null() & ~pl.col("repo").str.starts_with("github.com/")))
    nodes = load("census_nodes")
    out_path = DER / "census_gitprobe.parquet"
    old = pl.read_parquet(out_path) if out_path.exists() else None
    done = set(old.filter(pl.col("git_error").is_null() & (~pl.col("url").str.ends_with("repositories") | pl.lit(True)))["project"]) \
        if old is not None else set()
    # Groups measured before group sizing existed carry one repository's count: measure again.
    if old is not None:
        done -= set(old.filter(~pl.col("url").fill_null("").str.ends_with("repositories"))["project"]) & \
            set(g.filter(pl.col("group").is_not_null() & (pl.col("n_repos") > 1))["project"])
    work = paths.work_dir() / "census-probe"
    work.mkdir(parents=True, exist_ok=True)
    rows = []
    todo = [r for r in g.iter_rows(named=True) if r["project"] not in done]
    print(f"gitprobe: {g.height:,} non-GitHub projects, {len(todo):,} to probe")
    for r in todo:
        if r["group"] and r["n_repos"] > 1:
            rows.append(_group_history(r, nodes, work))
            continue
        url = clone_url(r, nodes)
        if not url or re.search(r"(svn|hg\.|heptapod|/repo/gmp|core\.tcl-lang|sourceforge\.net/p/)", url):
            rows.append({"project": r["project"], "url": url, "git_error": "not a git repository"})
            continue
        h = git_history(url, work)
        for alt in _alternates(url) if h.get("git_error") else []:
            time.sleep(5)  # Savannah and small hosts throttle bursts
            h2 = git_history(alt, work)
            if not h2.get("git_error"):
                h, url = h2, alt
                break
        rows.append({"project": r["project"], "url": url, **h})
        print(f"  {r['project']}: {h.get('commits_pre')} commits before cutoff{' ERROR ' + h['git_error'] if h.get('git_error') else ''}")
    df = pl.DataFrame(rows, infer_schema_length=None)
    if old is not None:
        df = pl.concat([old, df], how="diagonal_relaxed").unique("project", keep="last")
    df.write_parquet(out_path)


# --------------------------------------------------------------------------- entrantprobe

ENTRANT_SINCE = "2020-01-01T00:00:00Z"


def main_entrantprobe():
    """Commits before 2020 for projects that might pass only the entrant gate: a repository
    created in 2020 or later can still carry older history (moves, imports, forks)."""
    from .. import ghapi
    g = load("census_gate").filter(~pl.col("qualifies") & pl.col("fast_t1") & pl.col("excluded").is_null())
    probe = {r["slug"]: r for r in load("census_probe").iter_rows(named=True)}
    slugs = []
    for r in g.iter_rows(named=True):
        gh = probe_repo(r)
        pr = probe.get(gh.split("/", 1)[1]) if gh else None
        if pr and pr.get("found") and (pr.get("created_at") or "")[:4] >= "2020":
            slugs.append(pr["name_with_owner"])
    print(f"entrantprobe: {len(slugs):,} repositories created in 2020 or later")
    api = ghapi.GraphQL()
    rows = []
    try:
        for i in range(0, len(slugs), 25):
            chunk = slugs[i:i + 25]
            parts = []
            for j, sl in enumerate(chunk):
                o, n = sl.split("/", 1)
                parts.append(f'r{j}: repository(owner: {json.dumps(o)}, name: {json.dumps(n)}) {{ defaultBranchRef {{ '
                             f'target {{ ... on Commit {{ old: history(until: "{ENTRANT_SINCE}") {{ totalCount }} }} }} }} }}')
            body, _ = api.execute("query { " + " ".join(parts) + " rateLimit { cost remaining resetAt } }", {})
            for j, sl in enumerate(chunk):
                t = (((body.get("data") or {}).get(f"r{j}") or {}).get("defaultBranchRef") or {}).get("target") or {}
                rows.append({"slug": sl.lower(), "commits_before_2020": (t.get("old") or {}).get("totalCount")})
    finally:
        api.close()
    pl.DataFrame(rows, schema={"slug": pl.String, "commits_before_2020": pl.Int64}).write_parquet(DER / "census_entrants.parquet")
    print(f"entrantprobe: {sum(1 for r in rows if r['commits_before_2020'] == 0):,} with no history before 2020")


# --------------------------------------------------------------------------- decide

MIN_COMMITS_PRE = 300  # commits on the default branch before CUTOFF: under the smallest pilot project (zlib, 539)
NON_OSI_HINTS = re.compile(r"^(BUSL|BSL-1\.1|SSPL|Elastic|Commons-Clause|FSL|CC-BY-NC|PolyForm|RSAL|Confluent|"
                           r"Redis-Source|LicenseRef-.*(BUSL|Elastic|SSPL))", re.I)
REVIEW_HOSTS_C = re.compile(r"^(gitlab\.|code\.videolan\.org|invent\.kde\.org|salsa\.debian\.org|codeberg\.org|"
                            r"git\.openldap\.org|git\.lysator\.liu\.se|pagure\.io|foss\.heptapod\.net|"
                            r"[\w.-]*googlesource\.com|forge\.)")


def osi_ids() -> set[str]:
    run = latest("spdx")
    lic = json.loads(read(run / "licenses.json.gz"))["licenses"]
    return {l["licenseId"] for l in lic if l.get("isOsiApproved")}


def _package_licenses() -> dict[str, set[str]]:
    """SPDX ids that each project's packages declare (ecosyste.ms normalized licenses)."""
    nodes, projects = load("census_nodes"), load("census_pool")
    comp_of = dict(zip(projects["component"], projects["project"]))
    pk = load("ecosystems_top").select("registry", "name", "normalized_licenses")
    lk = lookup_packages()
    if lk.height:
        pk = pl.concat([pk, lk.select("registry", "name", "normalized_licenses")]).unique(["registry", "name"])
    lic = {f"{r}:{n}": l for r, n, l in pk.iter_rows()}
    out: dict[str, set[str]] = defaultdict(set)
    for r in nodes.filter(pl.col("kind") == "package").iter_rows(named=True):
        pid = comp_of.get(r["component"])
        v = lic.get(f"{r['registry']}:{r['name']}")
        if pid and v:
            out[pid] |= set(v.split(","))
    return out


# SPDX ids the list doesn't flag as OSI-approved but that are the same licence as one it does
# (PSF-2.0 is the Python licence, Python-2.0) or OSI-approved under another id.
OSI_EQUIVALENT = {"PSF-2.0", "Unicode-TOU", "BSD-3-Clause-Clear", "GPL-2.0", "GPL-3.0", "LGPL-2.1", "LGPL-3.0",
                  "GPL-2.0+", "LGPL-2.0", "LGPL-2.0+", "AGPL-3.0", "Apache 2.0", "MIT-0", "X11", "curl"}
OSI_EQUIVALENT_RE = re.compile(r"^(GPL|LGPL|AGPL|Apache|BSD|MIT|MPL|EPL|Unicode|Artistic)-[\d.]+", re.I)

# Licence names as distributions write them (Repology), for projects with no SPDX id anywhere.
OSI_WORDS = re.compile(r"^\s*(L?GPL|AGPL|GNU (Lesser |Library |Affero )?General Public|MIT|X11|Expat|BSD|ISC|"
                       r"Apache|ASL|MPL|Mozilla Public|Zlib|libpng|Artistic|PSF|Python|Boost|BSL-1\.0|EPL|Eclipse Public|"
                       r"CDDL|OFL|PostgreSQL|NCSA|Unicode|curl|OpenSSL|W3C|UPL|0BSD|Unlicense|CECILL|EUPL|MS-PL|MS-RL)", re.I)


def _repology_licences() -> dict[str, set[str]]:
    nodes, projects = load("census_nodes"), load("census_pool")
    comp_of = dict(zip(projects["component"], projects["project"]))
    names = {r["name"]: comp_of.get(r["component"]) for r in nodes.filter(pl.col("kind") == "repology").iter_rows(named=True)}
    out: dict[str, set[str]] = defaultdict(set)
    run = latest("repology")
    for f in sorted(run.glob("projects_p*.json.gz")):
        for proj, pkgs in json.loads(read(f)).items():
            pid = names.get(proj)
            if not pid:
                continue
            for p in pkgs:
                if p["repo"] in ("debian_unstable", "fedora_rawhide", "arch"):
                    out[pid] |= {x for x in p.get("licenses") or [] if x}
    return out


def decide() -> pl.DataFrame:
    g = load("census_gate").filter(pl.col("qualifies") | pl.col("fast_t1"))
    probe = {r["slug"]: r for r in load("census_probe").iter_rows(named=True)}
    gp_path = DER / "census_gitprobe.parquet"
    gitp = {r["project"]: r for r in pl.read_parquet(gp_path).iter_rows(named=True)} if gp_path.exists() else {}
    decisions = yaml.safe_load((paths.config_dir() / "selection" / "census_decisions.yaml").read_text()) or {}
    osi = osi_ids()
    pkg_lic = _package_licenses()
    pool_repos = {r for rs in load("census_pool")["repos"].drop_nulls() for r in rs.split(",")}
    ep = DER / "census_entrants.parquet"
    entrants = dict(pl.read_parquet(ep).iter_rows()) if ep.exists() else {}
    rep_lic = _repology_licences()
    rows = []
    for r in g.iter_rows(named=True):
        pid = r["project"]
        gh = probe_repo(r)
        pr = probe.get(gh.split("/", 1)[1]) if gh else None
        gt = gitp.get(pid, {})
        flags, notes, out = [], [], []
        if r["excluded"]:
            out.append(r["excluded"])
        # --- significance
        created = (pr or {}).get("created_at")
        # Entrant: first public release 2020 or later. Hand-coded dates win; otherwise a GitHub
        # repository created then whose default branch has no commit before 2020-01-01.
        before_2020 = entrants.get((pr or {}).get("slug") or "")
        entrant = bool(r["first_release_hand"] and r["first_release_hand"][:4] >= "2020") or \
            bool(created and created[:4] >= "2020" and before_2020 == 0)
        if r["qualifies"]:
            basis = "gate"
        elif r["fast_t1"] and entrant:
            basis = "entrant"
        else:
            continue  # neither gate applies
        # --- history and size before the cutoff
        found = pr is not None and pr.get("found")
        use_git = not found or (r["group"] and gt.get("commits_pre") is not None)
        commits_pre = gt.get("commits_pre") if use_git else pr.get("commits_pre")
        commits_all = gt.get("commits_all") if use_git else pr.get("commits_all")
        if not r["repo"] and not r["excluded"]:
            out.append("no public repository found")
        if gh and pr is not None and not found:
            flags.append("GitHub repository not found")
        if commits_pre is None:
            flags.append("history size unknown" + (f" ({gt['git_error']})" if gt.get("git_error") else ""))
        elif basis == "gate" and commits_pre < MIN_COMMITS_PRE:
            out.append(f"{commits_pre} commits before 2022-11-30 (< {MIN_COMMITS_PRE})")
        if basis == "entrant":
            flags.append("entrant: passes only the entrant gate (top tier in one package measure), but "
                         "package signals cannot tell lasting newcomers from small packages")
            if commits_all is not None and commits_all < MIN_COMMITS_PRE:
                out.append(f"entrant with {commits_all} commits in all (< {MIN_COMMITS_PRE})")
        # --- licence
        spdx = (pr or {}).get("spdx")
        pl_ids = pkg_lic.get(pid, set())
        # Out only for a known restrictive licence; in for an OSI licence (or an obvious
        # equivalent); otherwise check. Repositories that bundle third-party code often
        # declare several licences, so one OSI licence among them is enough.
        def ok(x: str) -> bool:
            return x in osi or x in OSI_EQUIVALENT or bool(OSI_EQUIVALENT_RE.match(x))
        spdx_known = spdx and spdx.upper() not in ("NOASSERTION", "OTHER")
        ids = ({spdx} if spdx_known else set()) | {x for x in pl_ids if x.upper() not in ("NOASSERTION", "OTHER")}
        rl = rep_lic.get(pid, set())
        licence = ", ".join(sorted(ids)[:4]) or ("Repology: " + ", ".join(sorted(rl)[:3]) if rl else None)
        if (spdx_known and ok(spdx)) or any(ok(x) for x in ids):
            lic_ok = True  # an OSI licence or option (Elasticsearch: AGPL-3.0 beside SSPL)
        elif any(NON_OSI_HINTS.match(x) for x in ids):
            lic_ok = False
        elif rl and any(OSI_WORDS.search(x.lstrip("( ")) for x in rl):
            lic_ok = True
        else:
            lic_ok = None
        if lic_ok is False:
            out.append(f"restrictive licence: {licence}")
        elif lic_ok is None:
            flags.append(f"licence not on the OSI list or unknown: {licence or 'none found'}")
        # --- status
        if pr and found:
            if pr["archived"] and (pr.get("archived_at") or "9999") < CUTOFF:
                out.append(f"archived {pr['archived_at'][:10]}")
            elif pr["archived"]:
                notes.append(f"archived {(pr.get('archived_at') or '')[:10]}")
            if pr["is_fork"]:
                parent = norm_repo("https://github.com/" + (pr.get("parent") or ""))
                if parent in pool_repos:
                    out.append(f"fork of {pr['parent']}")
                else:
                    flags.append(f"GitHub fork of {pr.get('parent')}")
        # --- data regime (auto; review venue first)
        mirror_like = bool(pr and found and (pr["is_mirror"] or re.search(r"\bmirror\b", pr.get("description") or "", re.I)))
        repo = r["repo"] or ""
        if repo.startswith("github.com/") and pr and found and not mirror_like:
            prs = pr["merged_prs"] + pr["closed_prs"] + pr["open_prs"]
            regime = ("A" if pr["issues_enabled"] and pr["issues"] else "B") if prs >= 20 else "D?"
        elif REVIEW_HOSTS_C.match(repo):
            regime = "C"
        elif repo:
            regime = "D?"
            notes.append("review venue to verify")
        else:
            regime = None
        if mirror_like:
            notes.append("GitHub repository is a mirror")
        if r["check"]:
            flags.append("hand mapping to verify")
        # --- project-level decisions
        d = decisions.get(pid) or {}
        decision = "out" if out else ("check" if flags else "in")
        if d.get("decision"):
            decision = d["decision"]
            (out if decision == "out" else flags).append(d.get("reason", "hand decision"))
        rows.append({
            "project": pid, "decision": decision, "basis": basis,
            "reasons_out": "; ".join(out) or None, "flags": "; ".join(flags) or None,
            "notes": "; ".join(notes) or None,
            "repo": r["repo"], "n_repos": r["n_repos"], "probe_repo": gh,
            "t1_channels": r["t1_channels"], "t2_channels": r["t2_channels"],
            "evidence": "; ".join(f"{l}={r[f'{l}_from']}" for l in TIERS if r.get(f"{l}_from")),
            "licence": licence, "created_at": created, "commits_pre": commits_pre, "commits_all": commits_all,
            "authors_pre": gt.get("authors_pre"), "regime": regime,
            "merged_prs": (pr or {}).get("merged_prs"), "closed_prs": (pr or {}).get("closed_prs"),
            "open_prs": (pr or {}).get("open_prs"), "issues": (pr or {}).get("issues"),
            "issues_enabled": (pr or {}).get("issues_enabled"), "disk_mb": (pr or {}).get("disk_mb"),
            "description": (pr or {}).get("description"), "candidate": r["candidate"],
            "pilot_layer": None, "nominated_by": r["nominated_by"], "n_packages": r["n_packages"],
            "n_debian": r["n_debian"], "distro_dependents_tier_pre": r["distro_dependents_tier_pre"],
        })
    df = pl.DataFrame(rows, infer_schema_length=None).sort("project")
    df.write_parquet(DER / "census_decisions.parquet")
    df.write_csv(paths.published_dir("selection", "census_candidates.csv"))
    c = df["decision"].value_counts().sort("decision")
    print(f"decide: {df.height:,} projects through a gate -> " + ", ".join(f"{d} {n:,}" for d, n in c.iter_rows()))
    return df


def main(stage: str, limit: int | None = None):
    {"pool": main_pool, "lookup": lambda: main_lookup(limit), "gate": gate, "upstream": main_upstream, "probe": main_probe, "gitprobe": main_gitprobe, "decide": decide, "entrantprobe": main_entrantprobe,
     "export": _export}[stage]()


def _export():
    from . import census_export
    census_export.main()
