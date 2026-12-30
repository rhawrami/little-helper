from datetime import datetime, timezone

import polars as pl
import pytest

from little_helper import freeze

AT = datetime(2026, 11, 1, tzinfo=timezone.utc)
UTC = pl.Datetime("us", "UTC")


def t(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc) if s else None


def frame(rows, times=()):
    return pl.DataFrame(rows).with_columns([pl.col(c).cast(UTC) for c in times])


def test_commits_made_after_the_freeze_and_their_files_trailers_and_markers_are_dropped():
    commits = frame({"sha": ["a", "b", "c"],
                     "author_time": [t("2026-10-30"), t("2026-10-31"), t("2026-11-02")],
                     # b was written in October but only committed (rebased onto main) in November
                     "committer_time": [t("2026-10-30"), t("2026-11-03"), t("2026-11-02")]},
                    ["author_time", "committer_time"])
    files = pl.DataFrame({"sha": ["a", "b", "c"], "path": ["x", "y", "z"]})
    trailers = pl.DataFrame({"sha": ["a", "c"], "key": ["Assisted-by", "Assisted-by"]})
    markers = pl.DataFrame({"object": ["commit", "commit"], "id": ["a", "c"], "tool": ["claude", "claude"]})
    out = freeze.apply({"commits": commits, "commit_files": files, "trailers": trailers, "ai_markers": markers}, AT)
    assert out["commits"]["sha"].to_list() == ["a"]
    assert out["commit_files"]["sha"].to_list() == ["a"]
    assert out["trailers"]["sha"].to_list() == ["a"]
    assert out["ai_markers"]["id"].to_list() == ["a"]


def test_a_pr_merged_after_the_freeze_is_open_at_the_freeze_and_later_prs_are_gone():
    cps = frame({"id": ["p1", "p2", "p3", "p4"],
                 "state": ["MERGED", "MERGED", "CLOSED", "OPEN"],
                 "created_at": [t("2026-10-01"), t("2026-10-20"), t("2026-10-21"), t("2026-11-05")],
                 "merged_at": [t("2026-10-02"), t("2026-11-03"), None, None],
                 "closed_at": [t("2026-10-02"), t("2026-11-03"), t("2026-11-10"), None],
                 "updated_at": [t("2026-10-02"), t("2026-11-03"), t("2026-11-10"), t("2026-11-05")]},
                ["created_at", "merged_at", "closed_at", "updated_at"])
    out = freeze.apply({"change_proposals": cps}, AT)["change_proposals"].sort("id")
    assert out["id"].to_list() == ["p1", "p2", "p3"]
    assert out["state"].to_list() == ["MERGED", "OPEN", "OPEN"]
    assert out["merged_at"].to_list()[1:] == [None, None]
    assert out["closed_at"].to_list()[1:] == [None, None]
    assert out["merged_at"][0] == t("2026-10-02")


def test_an_issue_closed_after_the_freeze_loses_its_close():
    iss = frame({"id": ["i1", "i2"], "state": ["CLOSED", "CLOSED"], "state_reason": ["COMPLETED", "NOT_PLANNED"],
                 "created_at": [t("2026-09-01"), t("2026-10-01")],
                 "closed_at": [t("2026-09-05"), t("2026-11-20")],
                 "updated_at": [t("2026-09-05"), t("2026-11-20")]},
                ["created_at", "closed_at", "updated_at"])
    out = freeze.apply({"issues": iss}, AT)["issues"].sort("id")
    assert out["state"].to_list() == ["CLOSED", "OPEN"]
    assert out["state_reason"].to_list() == ["COMPLETED", None]


def test_reviews_and_ai_reviewer_markers_after_the_freeze_are_dropped():
    cps = frame({"id": ["p1", "p2"], "state": ["OPEN", "OPEN"], "created_at": [t("2026-10-20"), t("2026-11-02")],
                 "merged_at": [None, None], "closed_at": [None, None], "updated_at": [None, None]},
                ["created_at", "merged_at", "closed_at", "updated_at"])
    reviews = frame({"parent_id": ["p1", "p1", "p2"], "id": ["r1", "r2", "r3"],
                     "submitted_at": [t("2026-10-21"), t("2026-11-04"), t("2026-11-03")]}, ["submitted_at"])
    comments = frame({"parent_id": ["p1"], "id": ["c1"], "created_at": [t("2026-11-06")]}, ["created_at"])
    no_issues = frame({"id": [], "state": [], "state_reason": [], "created_at": [], "closed_at": [], "updated_at": []},
                      ["created_at", "closed_at", "updated_at"]).with_columns(
        [pl.col(c).cast(pl.String) for c in ("id", "state", "state_reason")])
    no_issue_comments = pl.DataFrame(schema={"parent_id": pl.String, "id": pl.String, "created_at": UTC})
    markers = pl.DataFrame({"object": ["review_author", "review_author", "comment_author", "pr_body"],
                            "id": ["r1", "r2", "c1", "p1"], "parent_id": ["p1", "p1", "p1", "p1"]})
    out = freeze.apply({"change_proposals": cps, "issues": no_issues, "cp_reviews": reviews,
                        "cp_comments": comments, "issue_comments": no_issue_comments, "gh_ai_markers": markers}, AT)
    assert out["cp_reviews"]["id"].to_list() == ["r1"]
    assert out["cp_comments"].height == 0
    assert sorted(out["gh_ai_markers"]["id"].to_list()) == ["p1", "r1"]


def test_a_child_table_cannot_be_frozen_without_its_parent():
    with pytest.raises(ValueError, match="needs change_proposals"):
        freeze.apply({"cp_reviews": pl.DataFrame({"parent_id": ["p1"]})}, AT)


def test_the_study_freeze_covers_december_2026_through_the_28th():
    f = freeze.study_freeze()
    assert f.at == datetime(2026, 12, 29, tzinfo=timezone.utc) and f.name == "2026-12-29"
