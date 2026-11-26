"""selection/census.py: repository URL normalization and grouping identifiers into projects."""

import pytest

from little_helper.selection.census import UnionFind, norm_repo


@pytest.mark.parametrize("url,want", [
    ("https://github.com/curl/curl", "github.com/curl/curl"),
    ("git+https://github.com/Babel/babel.git", "github.com/babel/babel"),
    ("git@github.com:facebook/react.git", "github.com/facebook/react"),
    ("https://github.com/babel/babel/tree/main/packages/babel-core", "github.com/babel/babel"),
    ("http://www.github.com/numpy/numpy/", "github.com/numpy/numpy"),
    ("https://github.com/numpy/numpy#readme", "github.com/numpy/numpy"),
    ("https://gitlab.gnome.org/GNOME/libxml2/-/tree/master", "gitlab.gnome.org/gnome/libxml2"),
    ("https://gitlab.com/group/sub/repo", "gitlab.com/group/sub/repo"),
    ("https://invent.kde.org/frameworks/kio", "invent.kde.org/frameworks/kio"),
    ("https://git.sr.ht/~sircmpwn/hut", "git.sr.ht/~sircmpwn/hut"),
    ("ssh://git@codeberg.org/forgejo/forgejo.git", "codeberg.org/forgejo/forgejo"),
])
def test_norm_repo(url, want):
    assert norm_repo(url) == want


@pytest.mark.parametrize("url", [None, "", "https://zlib.net", "https://github.com/curl",
                                 "https://github.com/sponsors/someone", "https://www.gnu.org/software/bash/"])
def test_norm_repo_rejects_non_repositories(url):
    assert norm_repo(url) is None


def test_union_find_groups_identifiers_that_share_a_repository():
    uf = UnionFind()
    uf.union("pkg:npmjs.org:@babel/core", "repo:github.com/babel/babel")
    uf.union("pkg:npmjs.org:@babel/parser", "repo:github.com/babel/babel")
    uf.union("rep:python:numpy", "deb:numpy")
    uf.union("deb:numpy", "pkg:pypi.org:numpy")
    uf.add("deb:zlib")
    assert uf.find("pkg:npmjs.org:@babel/core") == uf.find("pkg:npmjs.org:@babel/parser")
    assert uf.find("rep:python:numpy") == uf.find("pkg:pypi.org:numpy")
    assert len({uf.find(x) for x in ("pkg:npmjs.org:@babel/core", "deb:numpy", "deb:zlib")}) == 3


def test_any_repo_keeps_non_forge_hosts():
    from little_helper.selection.census import any_repo
    assert any_repo("https://git.savannah.gnu.org/git/grep.git") == "git.savannah.gnu.org/git/grep"
    assert any_repo("https://GitHub.com/Curl/curl.git") == "github.com/curl/curl"
    assert any_repo(None) is None


def test_clone_alternates_try_git_protocol_first_on_savannah():
    from little_helper.selection.census import _alternates
    alts = _alternates("https://git.savannah.gnu.org/git/sed.git")
    assert alts[0] == "git://git.savannah.gnu.org/sed.git"
    assert "http://git.savannah.gnu.org/git/sed.git" in alts
    assert _alternates("git://example.org/x.git") == []


def _pr(slug, prs=100, issues=10, mirror=False, desc=None, issues_on=True, disk=5.0):
    return {"slug": slug.lower(), "found": True, "name_with_owner": slug, "is_mirror": mirror,
            "description": desc, "merged_prs": prs, "closed_prs": 0, "open_prs": 0, "issues": issues,
            "issues_enabled": issues_on, "disk_mb": disk}


def test_export_plan_drops_mirrors_dedupes_renames_and_sets_regime():
    from little_helper.selection.census_export import plan
    probe = {"symfony/console": _pr("symfony/console", desc="[READ-ONLY] subtree split"),
             "symfony/symfony": _pr("symfony/symfony", prs=30000, issues=20000)}
    probe["fabpot/symfony"] = probe["symfony/symfony"]  # an old name: GitHub answers with the same repository
    repos = [{"repo": "github.com/symfony/console"}, {"repo": "github.com/symfony/symfony"},
             {"repo": "github.com/fabpot/symfony"}]
    p = plan({"regime": "D?", "repo": "github.com/symfony/console", "commits_all": 0}, repos, probe)
    assert [r.get("github") for r in p["repos"]] == ["symfony/symfony"]
    assert p["regime"] == "A" and p["github_prs"] and p["github_issues"] and p["prs"] == 30000


def test_export_plan_clones_a_mirror_first_and_never_crawls_it():
    from little_helper.selection.census_export import plan
    probe = {"gpg/gnupg": _pr("gpg/gnupg", mirror=True)}
    repos = [{"repo": "dev.gnupg.org/source/gnupg", "mirror": "github.com/gpg/gnupg", "canonical_url": None},
             {"repo": "github.com/gpg/gnupg"}]
    p = plan({"regime": "D?", "repo": "dev.gnupg.org/source/gnupg"}, repos, probe)
    assert len(p["repos"]) == 1 and p["repos"][0]["key"] == "dev.gnupg.org/source/gnupg"
    assert p["repos"][0]["clone_urls"][0] == "https://github.com/gpg/gnupg.git"
    assert not p["github_prs"] and p["github_hours"] == 0


def test_export_plan_keeps_a_lone_mirror_for_git():
    from little_helper.selection.census_export import plan
    probe = {"coreutils/coreutils": _pr("coreutils/coreutils", desc="Public mirror")}
    p = plan({"regime": "D?", "repo": "github.com/coreutils/coreutils"}, [{"repo": "github.com/coreutils/coreutils"}], probe)
    assert p["repos"][0]["clone_urls"] == ["https://github.com/coreutils/coreutils.git"]
    assert not p["github_prs"]


def test_sets_can_live_in_files_and_keep_their_order(tmp_path, monkeypatch):
    from little_helper import config
    (tmp_path / "x.txt").write_text("# comment\nb\na  # trailing\n\n")
    monkeypatch.setattr(config, "sets_dir", lambda: tmp_path)
    monkeypatch.setattr(config, "study", lambda: {"sets": {}})
    assert config.set_members("x") == ["b", "a"]
