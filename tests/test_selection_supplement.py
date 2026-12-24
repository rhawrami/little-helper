import pytest

from little_helper.selection import supplement


def row(project, github, git=0.0, prs=1):
    return {"project": project, "github_hours": github, "git_hours": git, "prs": prs}


def test_quickest_first_with_stable_ties():
    df = supplement.order([row("big", 30.0), row("b", 0.5), row("a", 0.5), row("clone", 0.1, git=2.0)])
    assert df["project"].to_list() == ["a", "b", "clone", "big"]
    assert df["position"].to_list() == [1, 2, 3, 4]
    assert df["done_by_hour"].to_list() == pytest.approx([0.5, 1.0, 1.1, 31.1])


def test_checkpoints_count_finished_projects_and_separate_those_without_prs():
    df = supplement.order([row("git-only", 0.0, prs=0), row("small", 5.0), row("mid", 6.0), row("big", 40.0)])
    got = {c["hours"]: (c["projects"], c["with_reviews"]) for c in supplement.checkpoints(df)}
    assert (got[6], got[12], got[48], got[72]) == ((2, 1), (3, 2), (3, 2), (4, 3))


def test_hours_use_repositories_of_similar_size():
    timings = [(10, 36.0)] * 40 + [(10_000, 3600.0)] * 40  # small repositories are slower per item
    assert supplement.hours(0, timings) == 0
    assert supplement.hours(5, timings) == pytest.approx(0.005)
    assert supplement.hours(20_000, timings) == pytest.approx(2.0)


def test_cleanup_rules_drop_with_a_reason_and_exempt_the_quiet_core():
    def check(pre, total=1000, census=None):
        return {"commits_pre": pre, "commits_all": total, "original_census": census}

    rows = [("split", "pending"), ("dup", "developer_tool"), ("short", "developer_tool"), ("tiny", "quiet_core"),
            ("young", "new_ai_era"), ("fine", "package_dominant"), ("uncounted", "pending")]
    checks = {"split": check(900), "dup": check(900, census="maven"), "short": check(299), "tiny": check(12),
              "young": check(0), "fine": check(300), "uncounted": check(None)}
    rules = {"min_commits_pre": 300, "drop": {"pieces": {"split": "part of a larger project"}}}
    got = supplement.dropped(rows, checks, rules)
    assert {p: r for p, (r, _) in got.items()} == {"split": "pieces", "dup": "duplicate", "short": "size", "uncounted": "size"}
    with pytest.raises(SystemExit):
        supplement.dropped([("fine", "pending")], checks, rules)


def test_named_sources_and_branch_replace_the_selection_repository():
    probe = {"laravel/framework": {"found": True, "name_with_owner": "laravel/framework", "merged_prs": 500, "closed_prs": 10,
                                   "open_prs": 1, "issues": 40, "issues_enabled": True, "disk_mb": 90.0}}
    rules = {"sources": {"laravel": ["laravel/framework"], "help2man": ["https://salsa.debian.org/bod/help2man.git"]},
             "branches": {"help2man": "devel"}}
    old = [{"repo": "github.com/illuminate/support", "canonical_url": None, "mirror": None}]
    p = supplement.planned("laravel", {"repo": "github.com/illuminate/support"}, old, probe, rules)
    assert [r["github"] for r in p["repos"]] == ["laravel/framework"]
    assert p["regime"] == "A" and p["github_prs"] and p["github_issues"]
    p = supplement.planned("help2man", {"repo": None}, [], probe, rules)
    assert p["repos"][0]["key"] == "salsa.debian.org/bod/help2man" and p["repos"][0]["branch"] == "devel"
    assert not p["github_prs"]
