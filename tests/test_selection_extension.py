import polars as pl

from little_helper.selection import extension

BASE = {"qualifies": False, "excluded": None, "basis": None, "decision": None, "reasons_out": None, "registry": "nuget.org",
        "package_t1": 0, "kinds_of_use": 0, "brew_rank": None, "n_t1": 0, "n_t2plus": 0, "distro_dependents_tier_pre": 0,
        "commits_pre": 1000, "commits_all": 2000, "created_at": "2015-01-01", "archived": False, "archived_at": None,
        "is_fork": False, "repo": "github.com/a/b"}


def tracks(**rows):
    t = pl.DataFrame([{**BASE, "project": k, **v} for k, v in rows.items()], infer_schema_length=None,
                     schema_overrides={"brew_rank": pl.Int64, "excluded": pl.String, "archived_at": pl.String,
                                       "basis": pl.String, "decision": pl.String, "reasons_out": pl.String})
    return {k: d["project"].to_list() for k, d in extension.tracks(t).items()}


def test_package_dominance_uses_every_measure_the_registry_reports():
    got = tracks(all3={"package_t1": 3}, two={"package_t1": 2}, go={"package_t1": 2, "registry": "proxy.golang.org"},
                 small={"package_t1": 3, "commits_pre": 299}, fork={"package_t1": 3, "is_fork": True},
                 part={"package_t1": 3, "repo": "github.com/symfony/form"}, passed={"package_t1": 3, "qualifies": True})
    assert got["package_dominant"] == ["all3", "go"]


def test_homebrew_needs_a_second_channel():
    got = tracks(alone={"brew_rank": 5}, both={"brew_rank": 5, "n_t2plus": 1}, late={"brew_rank": 400, "n_t2plus": 1},
                 dominant={"brew_rank": 400, "n_t1": 1, "n_t2plus": 1})
    assert got["developer_tool"] == ["both", "dominant"]


def test_quiet_core_and_new_projects_stay_separate():
    size = {"qualifies": True, "basis": "gate", "decision": "out", "reasons_out": "90 commits before 2022-11-30 (< 300)", "commits_pre": 90}
    new = {"basis": "entrant", "n_t1": 1, "n_t2plus": 1, "package_t1": 1}
    got = tracks(quiet={**size, "n_t2plus": 3}, tiny={**size, "n_t2plus": 2}, held={**size, "n_t2plus": 3, "decision": "check"},
                 mid={**new, "created_at": "2021-05-01", "kinds_of_use": 3}, weak={**new, "created_at": "2021-05-01", "kinds_of_use": 2},
                 ai={**new, "created_at": "2023-05-01"}, short={**new, "created_at": "2023-05-01", "commits_all": 50})
    assert (got["quiet_core"], got["new_2020_22"], got["new_ai_era"]) == (["quiet"], ["mid"], ["ai"])
    assert got["package_dominant"] == got["developer_tool"] == []
