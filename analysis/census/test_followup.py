from datetime import datetime, timezone

import polars as pl

from followup_git import aliases
from issue_links import prior_issue_flags, references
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


def test_aliases_join_names_and_emails_but_skip_single_token_names():
    ids = aliases([("Jane Smith","one@example.com"),("Jane Smith","two@example.com"),
                   ("J Smith","two@example.com"),("Jane","three@example.com"),("Jane","four@example.com")])
    assert ids[0] == ids[1] == ids[2]
    assert len(set(ids)) == 3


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
