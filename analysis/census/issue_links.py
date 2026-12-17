"""Identify archived references to earlier GitHub issues without exporting text."""
from __future__ import annotations

import re

REPO = r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"
REFERENCE = re.compile(
    rf"https?://github\.com/(?P<url_repo>{REPO})/issues/(?P<url_number>\d+)"
    rf"|(?<![\w/#])(?:(?P<short_repo>{REPO}))?#(?P<short_number>\d+)(?![\w/])",
    re.I,
)
CLOSING = re.compile(r"\b(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?)\s*:?\s*$", re.I)
BLOCKS = re.compile(r"<!--.*?-->|^`{3,}[^\n]*\n.*?^`{3,}[^\n]*|^~{3,}[^\n]*\n.*?^~{3,}[^\n]*", re.M | re.S)
CONTINUATION = re.compile(r"\s*(?:,|\band\b)\s*", re.I)


def references(text: str, repo: str) -> dict[tuple[str, int], bool]:
    """Map repo and issue number to evidence of closing intent."""
    if not text or ("#" not in text and "/issues/" not in text):
        return {}
    text = BLOCKS.sub(" ", text)
    result = {}
    preceding_close, last_end = False, 0
    for match in REFERENCE.finditer(text):
        before = text[max(0, match.start() - 42):match.start()]
        closing = bool(CLOSING.search(before)) or (
            preceding_close and bool(CONTINUATION.fullmatch(text[last_end:match.start()]))
        )
        target = (match["url_repo"] or match["short_repo"] or repo).lower()
        value = int(match["url_number"] or match["short_number"])
        if value <= 2**31 - 1:
            result[target, value] = closing or result.get((target, value), False)
        preceding_close, last_end = closing, match.end()
    return result


def prior_issue_flags(refs, issues, timestamp, opener=None):
    mentioned = closing = older = other_reporter = False
    for key, close in refs.items():
        issue = issues.get(key)
        if issue is None:
            continue
        when, reporter = issue
        if when >= timestamp:
            continue
        mentioned = True
        closing |= close
        older |= timestamp - when >= 7 * 86400
        other_reporter |= bool(opener and reporter and reporter != opener)
    return mentioned, closing, older, other_reporter
