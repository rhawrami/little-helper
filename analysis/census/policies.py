"""Screen collected policy versions and measure dated agent-instruction adoption.

The private review file contains excerpts for human verification. It belongs only
in the scratch directory. Public results use reviewed event metadata instead.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import csv
import re
from pathlib import Path
import tempfile

import polars as pl

from aggregate import Census, write_atomic
from little_helper import config, freeze
from little_helper.classify.paths import rules

AI = r"(?:\bAI\b|\bLLMs?\b|ChatGPT|Claude|Copilot|language models?|generative AI)"
SUBMISSION = r"(?:pull requests?|patch(?:es)?|contribu\w+|submi\w+|generated code)"
AGENT_FILE = (
    r"(?:^|/)(?:AGENTS\.md|CLAUDE\.md|GEMINI\.md|\.cursorrules|\.windsurfrules|\.clinerules)$"
    r"|(?:^|/)\.github/(?:copilot-instructions\.md|instructions/.+\.instructions\.md)$"
    r"|(?:^|/)\.cursor/rules/.+\.(?:mdc|md)$"
)
DOC = r"(?i)(?:^|/)(?:CONTRIBUTING[^/]*|AI[-_]POLICY[^/]*|LLM[-_]POLICY[^/]*|coding-assistants\.rst|generated-content\.rst|[^/]*(?:ai[-_]contribution|ai[-_]policy|generative[-_]ai)[^/]*)$"
RULES = {
    "prohibit": r"prohibit|forbid|not allow|do not (?:accept|submit|use)|must not|may not|will not (?:accept|merge)|no longer accept|should not (?:submit|use)|reject",
    "disclose": r"disclos|transparen|must (?:mention|indicate|declare|state|document|identify)|assisted-by",
    "permit": r"allow(?:ed|s)?|permit(?:ted)?|(?:are|is) welcome|may use|can use|do allow|acceptable|no restriction",
}


def signals(content: str) -> dict[str, str]:
    result = {}
    # Windows are small enough to avoid borrowing unrelated rules from another section.
    for match in re.finditer(AI, content or "", flags=re.I):
        text = (content or "")[max(0, match.start() - 125):match.end() + 170]
        paragraph = re.split(r"\n\s*\n", text)
        text = next((part for part in paragraph if re.search(AI, part, re.I) and re.search(SUBMISSION, part, re.I)), "")
        if not text:
            continue
        text = " ".join(text.split())
        for label, marker in RULES.items():
            if label not in result and re.search(marker, text, re.I):
                result[label] = text[:230]
    return result


def agent_instruction(path, path_rules=None):
    return path.str.contains(AGENT_FILE) & ~path.str.contains(r"(?i)" + rules(path_rules)["vendored"])


def screen(census, pid, at, path_rules=None, adoption_only=False):
    path = pl.col("path")
    instructions = agent_instruction(path, path_rules)
    matched = instructions if adoption_only else path.str.contains(DOC) | instructions
    columns = ["sha", "path", "committer_time", "author_time"]
    if not adoption_only:
        columns += ["repo", "blob", "truncated", "content"]
    with tempfile.TemporaryDirectory(prefix="lh-policy-") as d:
        predicate = pl.col("on_default") & (pl.coalesce("committer_time", "author_time") < at) & matched
        data = census.read(pid, "policy_files", columns, Path(d), predicate)
    if data.is_empty():
        return [], []
    data = data.with_columns(pl.coalesce("committer_time", "author_time").alias("when")).sort("when", "sha")
    adoption = data if adoption_only else data.filter(instructions)
    starts = []
    if adoption.height:
        first = adoption.row(0, named=True)
        starts.append({"project": pid, "date": first["when"].date(), "path": first["path"]})
    if adoption_only:
        return starts, []
    candidates = []
    for subset in data.filter(pl.col("path").str.contains(DOC), ~pl.col("truncated")).partition_by("repo", "path"):
        previous = None
        for row in subset.iter_rows(named=True):
            if previous and previous["blob"] == row["blob"]:
                continue
            current = signals(row["content"])
            prior = previous["signals"] if previous else {}
            if prior.keys() != current.keys() and (prior or current):
                candidates.append({
                    "project": pid, "repo": row["repo"], "path": row["path"], "sha": row["sha"],
                    "date": row["when"].date().isoformat(), "previous_sha": previous["sha"] if previous else "",
                    "before": "+".join(sorted(prior)) or "none detected",
                    "after": "+".join(sorted(current)) or "none detected",
                    "before_excerpt": " | ".join(prior.values()), "after_excerpt": " | ".join(current.values()),
                })
            previous = {**row, "signals": current}
    return starts, candidates


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--adoption-only", action="store_true")
    args = parser.parse_args()
    args.scratch.mkdir(exist_ok=True, parents=True)
    census = Census(args.workers, ("policy_files",))
    at = freeze.study_freeze().at
    projects = config.load_projects()
    ids = [pid for pid in config.set_members("census") if pid in census.inventory["policy_files"]]
    starts, candidates = [], []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        def project_screen(pid):
            return screen(census, pid, at, projects[pid].paths, args.adoption_only)

        for i, (agents, policies) in enumerate(pool.map(project_screen, ids), 1):
            starts.extend(agents)
            candidates.extend(policies)
            if i % 100 == 0:
                print(f"Screened {i}/{len(ids)} policy partitions", flush=True)
    write_atomic(pl.DataFrame(starts, schema={"project": pl.String, "date": pl.Date, "path": pl.String})
                 .sort("project"), args.scratch / "agent_file_adoption.parquet")
    if candidates:
        with (args.scratch / "policy_review.private.csv").open("w") as out:
            writer = csv.DictWriter(out, fieldnames=list(candidates[0]))
            writer.writeheader()
            writer.writerows(sorted(candidates, key=lambda row: (row["project"], row["date"], row["path"])))
    print(f"{len(starts)} agent-file observations and {len(candidates)} policy review candidates", flush=True)


if __name__ == "__main__":
    main()
