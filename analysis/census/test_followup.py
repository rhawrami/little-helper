from datetime import date, datetime, timezone

import polars as pl

from aggregate import identify
from followup_git import aliases
from git_measurements import submodule_only_ids
from issue_activity import summarize_issues
from issue_links import prior_issue_flags, references
from policies import agent_instruction
from policy_landing import land_history


def test_reference_detection_requires_known_older_issue():
    refs = references(
        "Fixes #17, #18 and other/repo#19. Mentions #20.\n"
        "<!-- Fixes #99 -->\n```txt\nFixes #98\n```\n"
        "https://github.com/other/repo/issues/21 https://github.com/other/repo/pull/22",
        "a/b",
    )
    assert refs == {("a/b", 17): True, ("a/b", 18): True, ("other/repo", 19): True,
                    ("a/b", 20): False, ("other/repo", 21): False}
    assert prior_issue_flags(refs, {("a/b", 17): (200_000, "sam")}, 200_000, "sam") == (False,)*4
    assert prior_issue_flags(refs, {("a/b", 17): (1, "alex")}, 900_000, "sam") == (True,)*4


def test_issue_outcomes_use_event_months_and_the_freeze():
    def utc(month, day):
        return datetime(2026, month, day, tzinfo=timezone.utc)

    cutoff = utc(12, 1)
    issues = pl.DataFrame({
        "created_at": [utc(9, 30), utc(9, 30), utc(11, 20), cutoff],
        "closed_at": [utc(10, 1), cutoff, utc(11, 25), None],
        "state_reason": ["COMPLETED", "NOT_PLANNED", "NOT_PLANNED", None],
    })
    rows = {row.pop("month"): row for row in summarize_issues(issues, cutoff).to_dicts()}
    assert rows[date(2026, 9, 1)]["issues_mature_30d"] == 2
    assert rows[date(2026, 9, 1)]["issues_closed_30d"] == 1
    assert rows[date(2026, 10, 1)]["issues_opened"] == 0
    assert rows[date(2026, 10, 1)]["issues_completed"] == 1
    assert rows[date(2026, 11, 1)]["issues_closed_30d"] == 0
    assert rows[date(2026, 11, 1)]["issues_not_planned"] == 1
    assert date(2026, 12, 1) not in rows


def test_issues_with_no_archived_closures_still_count_toward_followup():
    issues = pl.DataFrame({"created_at": [datetime(2026, 9, 1, tzinfo=timezone.utc)],
                           "closed_at": [None], "state_reason": [None]})
    row = summarize_issues(issues, datetime(2026, 12, 1, tzinfo=timezone.utc)).row(0, named=True)
    assert row["issues_opened"] == row["issues_mature_30d"] == 1
    assert row["issues_closed"] == row["issues_closed_30d"] == 0


def test_boost_pointer_only_classification_preserves_mixed_changes():
    tables = {
        "trees": pl.DataFrame({"path": ["libs/a", "libs/b", "README.md"], "type": ["commit", "commit", "blob"]}),
        "commit_files": pl.DataFrame({"sha": ["pointer", "mixed", "mixed", "source"],
                                      "path": ["libs/a", "libs/b", "README.md", "libs/a/main.cpp"]}),
    }

    def read(table, columns, predicate=None):
        frame = tables[table]
        return (frame if predicate is None else frame.filter(predicate)).select(columns)

    assert submodule_only_ids(read, "boost")["sha"].to_list() == ["pointer"]
    assert submodule_only_ids(read, "another-project").is_empty()


def test_agent_instructions_exclude_dependency_files_and_api_docs():
    paths = ["AGENTS.md", "module/AGENTS.md", "deps/upstream/AGENTS.md",
             "docs/Agent.md", ".github/instructions/project.instructions.md", "src/Agent.md",
             "Source/ThirdParty/upstream/GEMINI.md"]
    frame = pl.DataFrame({"path": paths})
    assert frame.filter(agent_instruction(pl.col("path")))["path"].to_list() == [
        "AGENTS.md", "module/AGENTS.md", ".github/instructions/project.instructions.md",
    ]


def test_aliases_join_names_and_emails_but_skip_single_token_names():
    ids = aliases([("Jane Smith","one@example.com"),("Jane Smith","two@example.com"),
                   ("J Smith","two@example.com"),("Jane","three@example.com"),("Jane","four@example.com")])
    assert ids[0] == ids[1] == ids[2]
    assert len(set(ids)) == 3


def test_census_identities_follow_names_and_emails_and_leave_missing_emails_out():
    commits = pl.DataFrame({"author_name": ["Jane Smith", "Jane Smith", "Jane Smith", "Sam"],
                            "email": ["one@example.com", "two@example.com", "one@example.com", ""]})
    ids = identify(commits).sort("author_name", "email")["identity"].to_list()
    assert ids[0] == ids[1] == ids[2] is not None
    assert ids[3] is None


def test_policy_landing_follows_topology_not_commit_timestamp():
    moment = datetime(2026, 1, 1, tzinfo=timezone.utc)
    frame = pl.DataFrame({
        "sha":["tip","merge","side","root"],"parents":[["merge"],["root","side"],["root"],[]],
        "first_parent":[True,True,False,True],"clock":[moment]*4,
    })
    assert land_history(frame,{"side","root"}) == {"side":("merge",moment),"root":("root",moment)}


def test_pr_type_conflicts_and_path_evidence():
    from pr_shape import classify
    assert classify("feat(runtime): support more platforms", ["documentation"]) == (
        "Mixed signals", "Conflicting metadata")
    assert classify("Fix typo in readme", [], "Documentation") == ("Documentation", "Paths only")
    assert classify("Fix intermittent failure", ["type: bug-fix"]) == ("Bug fix", "Explicit label or title")
    assert classify("Improve this", []) == ("Unclassified", "No signal")
    assert classify("Add support for more platforms", []) == ("Feature", "Title heuristic")


def test_annual_pr_cohort_percentiles_use_per_metric_coverage():
    from pr_shape import COMPARE_STARTS, annual_pr_size_by_author_cohort

    start = COMPARE_STARTS[1]
    out_of_window = start.replace(year=start.year + 1)
    view = pl.LazyFrame({
        "project": ["sample"] * 23,
        "opened": [start] * 22 + [out_of_window],
        "segment": ["First PR"] * 20 + ["Returning", "Bot", "First PR"],
        "visible_ai": [True] + [False] * 22,
        "updated_after_cutoff": [False] * 23,
        "body_chars": list(range(23)),
        "diff_churn": list(range(23)),
        "source_churn": [None] + list(range(1, 23)),
        "files_changed": [1] * 23,
    })
    first, returning = annual_pr_size_by_author_cohort(view).to_dicts()
    assert first["author_cohort"] == "first_pr"
    assert first["prs"] == first["diff_churn_observed"] == 20
    assert first["diff_churn_p50"] == 9.5
    assert first["diff_churn_p90"] == 17.1
    assert first["prs_with_recorded_ai_marker"] == 1
    assert first["source_churn_observed"] == 19
    assert first["source_churn_p50"] is None
    assert first["window_end_exclusive"] == out_of_window
    assert returning["author_cohort"] == "returning"
    assert returning["prs"] == 1
    assert returning["diff_churn_p50"] is None


def test_pr_file_summary_separates_source_from_test_doc_and_vendor():
    from pr_shape import file_summary
    names = ["pkg/core.py", "tests/test_core.py", "doc/README.md", "vendor/third.rs"]
    frame = pl.DataFrame({
        "parent_id": ["pr"] * len(names), "path": names, "additions": [14, 16, 8, 100], "deletions": [4, 2, 0, 4],
        "is_docs": [False, False, True, False], "is_test": [False, True, False, False],
        "is_vendored": [False, False, False, True], "is_generated": [False]*4, "is_build": [False]*4, "is_ci": [False]*4,
    })
    r = file_summary(frame).row(0,named=True)
    assert (r["observed_files"],r["files_with_sizes"],r["observed_added"],r["observed_deleted"]) == (4,4,138,10)
    assert (r["source_added"],r["source_deleted"]) == (14,4)
    assert r["categories"] > 1
