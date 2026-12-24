"""Aggregate GitHub account entry and prior-issue links from archived data."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
import io
import json
from pathlib import Path
import re
import tempfile

import polars as pl
import zstandard

from aggregate import Census, START, add_set_options, projects_for, write_atomic
from git_measurements import submodule_only_ids
from issue_links import prior_issue_flags, references
from little_helper import freeze, objects
from little_helper.classify import bots

PR = ["id", "repo", "number", "author", "author_type", "author_is_bot", "created_at", "merged_at", "association"]
ISSUE = ["id", "repo", "number", "author", "author_type", "author_is_bot", "created_at"]
STATS = ["opened", "opened_first_account", "opened_returning_account", "opened_unknown_account", "opened_bot",
         "first_pr_accounts", "first_merged_pr_accounts", "first_issue_accounts", "issues_opened",
         "first_pr_30d_eligible", "first_pr_merged_30d", "returning_pr_30d_eligible", "returning_pr_merged_30d"]
LINK_STATS = ["eligible_prs", "archived_text", "text_observed_within_7d", "prior_issue_mention",
              "prior_issue_close_intent", "issue_at_least_7d_older", "issue_reporter_differs",
              "issue_closed_by_pr", "connected_issue_event_early"]


def when_month(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).replace(day=1).date().isoformat()


def account(login, kind, bot_flag):
    if bot_flag or bots.is_bot_login(login, kind):
        return "bot", None
    if kind == "User" and login:
        return "account", login.casefold()
    return "unknown", None


def timestamp(t):
    return int(t.timestamp()) if t else None


def read_issues(census, pid, directory, at):
    frame = census.read(pid, "issues", ISSUE, directory)
    if frame.is_empty():
        return []
    return [(row["id"], row["repo"].lower(), row["number"], timestamp(row["created_at"]),
             *account(row["author"], row["author_type"], row["author_is_bot"]))
            for row in frame.iter_rows(named=True) if row["created_at"] and row["created_at"] < at]


def archive_index(census, github_repos):
    root = objects._root(census.settings) + "raw/github/github.com/"
    entries = defaultdict(list)
    pages = census.client.get_paginator("list_objects_v2").paginate(
        Bucket=census.settings.bucket, Prefix=root)
    for page in pages:
        for item in page.get("Contents", []):
            parts = item["Key"][len(root):].split("/")
            if len(parts) == 4 and re.fullmatch(r"prs-\d+\.jsonl\.zst", parts[-1]):
                repo = "/".join(parts[:2]).lower()
                if repo in github_repos:
                    entries[repo].append(item["Key"])
    return entries


def first_archive(census, repo, keys, eligible_ids):
    """Retain only earliest archived observation metadata and parsed refs."""
    seen = {}
    for key in keys:
        local = objects.path_for(key)
        raw = local.read_bytes() if local.exists() else b""
        for attempt in range(0 if raw else 3):
            try:
                r = census.client.get_object(Bucket=census.settings.bucket, Key=key)
                body = r["Body"]
                with body:
                    raw = body.read()
                if len(raw) != r["ContentLength"]:
                    raise OSError("incomplete archive chunk")
                break
            except Exception:
                if attempt == 2:
                    raise
        with zstandard.ZstdDecompressor().stream_reader(io.BytesIO(raw)) as stream:
            for line in io.BufferedReader(stream):
                page = json.loads(line)
                if page.get("kind") != "prs":
                    continue
                retrieved = page.get("retrieved_at") or ""
                if not retrieved:
                    continue
                nodes = (((page.get("response") or {}).get("data") or {}).get("repository") or {})
                for item in (nodes.get("page") or {}).get("nodes") or ():
                    pid = item.get("id")
                    if pid not in eligible_ids or "body" not in item or (pid in seen and seen[pid][0] <= retrieved):
                        continue
                    title, body = item.get("title") or "", item["body"] or ""
                    seen[pid] = retrieved, references(f"{title}\n\n{body}", repo)
    return seen


def issue_events(census, pid, directory, issue_ids, pr_by_repo, at):
    fields = ["parent_id", "type", "repo", "created_at", "closer_type", "closer_number",
              "closer_oid", "ref_type", "ref_number", "ref_repo", "will_close"]
    events = census.read(pid, "issue_events", fields, directory)
    closed_prs, connected, closed_commits = set(), set(), {}
    if events.is_empty():
        return closed_prs, connected, closed_commits
    for e in events.filter(pl.col("type").is_in(["ClosedEvent", "ConnectedEvent", "CrossReferencedEvent"])).iter_rows(named=True):
        t, issue_at = timestamp(e["created_at"]), issue_ids.get(e["parent_id"])
        if t is None or t >= at or issue_at is None:
            continue
        repo, kind = e["repo"].lower(), e["type"]
        if kind == "ClosedEvent" and e["closer_type"] == "Commit" and e["closer_oid"]:
            key = (repo, e["closer_oid"])
            closed_commits[key] = min(issue_at, closed_commits.get(key, issue_at))
        elif kind == "ClosedEvent" and e["closer_type"] == "PullRequest":
            pr = pr_by_repo.get((repo, e["closer_number"]))
            # The archived closer gives a number, no repository. Timing corroborates the same-repo join.
            if pr and issue_at < pr[1] and pr[2] and abs(pr[2] - t) <= 120:
                closed_prs.add(pr[0])
        elif e["ref_type"] == "PullRequest" and e["ref_repo"]:
            pr = pr_by_repo.get((e["ref_repo"].lower(), e["ref_number"]))
            if pr and issue_at < pr[1] <= t <= pr[1] + 7 * 86400:
                connected.add(pr[0])
    return closed_prs, connected, closed_commits


def build_project(census, project, at, issue_rows, all_issues, archives):
    pid = project.id
    cutoff = timestamp(at)
    dates = defaultdict(Counter)
    links = defaultdict(Counter)
    with tempfile.TemporaryDirectory(prefix="lh-research-pr-") as tmp:
        tmp = Path(tmp)
        first_issue = {}
        for row in issue_rows:
            when, _, user = row[3:]
            dates[when_month(when)]["issues_opened"] += 1
            if user:
                first_issue[user] = min(when, first_issue.get(user, when))
        for when in first_issue.values():
            dates[when_month(when)]["first_issue_accounts"] += 1
        prs = census.read(pid, "change_proposals", PR, tmp) if project.wants("github_prs") else pl.DataFrame()
        if not prs.is_empty():
            prs = prs.filter(pl.col("created_at") < at).sort("created_at", "id")
            first_pr, first_merge, pr_by_repo = {}, {}, {}
            for row in prs.iter_rows(named=True):
                who, user = account(row["author"], row["author_type"], row["author_is_bot"])
                opened, merged = timestamp(row["created_at"]), timestamp(row["merged_at"])
                pr_by_repo[row["repo"].lower(), row["number"]] = (row["id"], opened, merged)
                if user:
                    first_pr.setdefault(user, row["id"])
                    if merged and merged < cutoff:
                        first_merge[user] = min(merged, first_merge.get(user, merged))
            for merged in first_merge.values():
                dates[when_month(merged)]["first_merged_pr_accounts"] += 1
            available_repos = {r[1] for r in issue_rows}
            linked = {}
            closed_prs, connected, closures = issue_events(
                census, pid, tmp, {r[0]: r[3] for r in issue_rows}, pr_by_repo, cutoff)
            for repo in sorted(available_repos):
                ids = {item[0] for (k, _), item in pr_by_repo.items() if k == repo and item[1] >= timestamp(
                    datetime(START.year, START.month, START.day, tzinfo=timezone.utc))}
                if ids:
                    linked.update(first_archive(census, repo, archives.get(repo, ()), ids))
            for row in prs.iter_rows(named=True):
                pr_id, repo = row["id"], row["repo"].lower()
                opened, merged = timestamp(row["created_at"]), timestamp(row["merged_at"])
                clock = when_month(opened)
                kind, user = account(row["author"], row["author_type"], row["author_is_bot"])
                cohort = ("first" if first_pr.get(user) == pr_id else "returning") if user else kind
                out = dates[clock]
                out["opened"] += 1
                out[{"first": "opened_first_account", "returning": "opened_returning_account",
                     "bot": "opened_bot", "unknown": "opened_unknown_account"}[cohort]] += 1
                if cohort == "first":
                    out["first_pr_accounts"] += 1
                if user and opened + 30 * 86400 < cutoff:
                    out[f"{cohort}_pr_30d_eligible"] += 1
                    out[f"{cohort}_pr_merged_30d"] += int(merged is not None and opened <= merged <= opened+30*86400)
                if repo not in available_repos or clock < START.isoformat():
                    continue
                out = links[clock, cohort]
                out["eligible_prs"] += 1
                out["issue_closed_by_pr"] += int(pr_id in closed_prs)
                out["connected_issue_event_early"] += int(pr_id in connected)
                if pr_id not in linked:
                    continue
                retrieved, refs = linked[pr_id]
                out["archived_text"] += 1
                observed = timestamp(datetime.fromisoformat(retrieved.replace("Z", "+00:00")))
                out["text_observed_within_7d"] += int(opened <= observed <= opened + 7 * 86400)
                for key, yes in zip(LINK_STATS[3:7], prior_issue_flags(refs, all_issues, opened, user)):
                    out[key] += int(yes)
        else:
            closures = {}
        commit_links = commit_issue_links(census, project, tmp, cutoff, all_issues, closures, issue_rows)
    return {
        "accounts": [{"month": m, **{k: row[k] for k in STATS}} for m, row in sorted(dates.items()) if m >= START.isoformat()],
        "pr_links": [{"month": m, "cohort": h, **{k: row[k] for k in LINK_STATS}}
                     for (m,h), row in sorted(links.items())],
        "commit_links": commit_links,
    }


def commit_issue_links(census, project, tmp, cutoff, issues, closures, issue_rows):
    if not issue_rows:
        return []
    canon = {r.key: r.github.lower() for r in project.repos if r.github}
    covered = {r[1] for r in issue_rows}
    fields = ["sha","repo","message","author_is_bot","committer_time","author_time","on_default","is_merge"]
    commits = census.read(project.id, "commits", fields, tmp)
    if commits.is_empty():
        return []
    commits = (commits.with_columns(pl.coalesce("committer_time","author_time").alias("clock"))
               .filter(pl.col("on_default"),~pl.col("is_merge"),~pl.col("author_is_bot"),
                       pl.col("clock").dt.date()>=START,pl.col("clock").dt.epoch("s") < cutoff)
               .select("sha","repo","message",pl.col("clock").dt.epoch("s").alias("clock")))
    if project.id == "boost":
        def read(table, columns, predicate=None):
            return census.read(project.id,table,columns,tmp,predicate)

        commits = commits.join(submodule_only_ids(read,project.id),on="sha",how="anti")
    metrics = defaultdict(Counter)
    seen = set()
    for sha, local_repo, message, seconds in commits.iter_rows():
        repo = canon.get(local_repo)
        if repo not in covered or sha in seen:
            continue
        seen.add(sha)
        row = metrics[when_month(seconds)]
        row["eligible_commits"] += 1
        mentioned, close, *_ = prior_issue_flags(references(message or "",repo), issues, seconds)
        row["prior_issue_mention"] += int(mentioned)
        row["prior_issue_close_intent"] += int(close)
        closed = closures.get((repo,sha))
        row["issue_closed_by_commit"] += int(closed is not None and closed < seconds)
    return [{"month": month, **row} for month,row in sorted(metrics.items())]


def publish(scratch, project_ids):
    account_rows, pr_rows, commits = [], [], []
    for pid in project_ids:
        data = json.loads((scratch / "github-checkpoints" / f"{pid}.json").read_text())
        for key, rows in [("accounts",account_rows),("pr_links",pr_rows),("commit_links",commits)]:
            rows.extend({"project":pid, **row} for row in data[key])
    for key, rows in [("github_account_month",account_rows),("pr_issue_month",pr_rows),("commit_issue_month",commits)]:
        frame = pl.DataFrame(rows,infer_schema_length=None)
        if frame.height:
            frame = frame.with_columns(pl.col("month").str.to_date()).sort("project","month")
        write_atomic(frame,scratch / f"{key}.parquet")
        print(f"{key}: {len(rows):,} aggregate rows", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch",type=Path)
    parser.add_argument("--workers",type=int,default=10)
    parser.add_argument("--projects",nargs="+")
    add_set_options(parser)
    args = parser.parse_args()
    args.scratch.mkdir(exist_ok=True,parents=True)
    checkpoints = args.scratch / "github-checkpoints"
    checkpoints.mkdir(exist_ok=True)
    at = freeze.study_freeze().at
    config_by_id = projects_for(args)
    ids = [pid for pid in config_by_id
           if config_by_id[pid].wants("github_prs") or config_by_id[pid].wants("github_issues")]
    todos = [pid for pid in ids if not (checkpoints / f"{pid}.json").exists()]
    if not todos:
        publish(args.scratch,ids)
        return
    census = Census(args.workers, ("commits", "issues", "issue_events", "change_proposals", "commit_files", "trees"))
    issue_projects = [pid for pid in ids if config_by_id[pid].wants("github_issues")]
    with tempfile.TemporaryDirectory(prefix="lh-issues-index-") as work, ThreadPoolExecutor(max_workers=args.workers) as pool:
        def index(pid):
            path = Path(work) / pid
            path.mkdir()
            return pid, read_issues(census,pid,path,at)

        issues = dict(pool.map(index,issue_projects))
        global_index = {(repo,num):(when,user) for rows in issues.values() for _,repo,num,when,_,user in rows}
        archived = archive_index(census,{repo for repo,_ in global_index})
        print(f"Indexed {len(global_index):,} dated issues and {sum(map(len,archived.values())):,} archived PR chunks",flush=True)

        def process(pid):
            result = build_project(census,config_by_id[pid],at,issues.get(pid,()),global_index,archived)
            path = checkpoints / f"{pid}.json"
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(result,separators=(",",":")))
            tmp.replace(path)

        failures = []
        tasks = {pool.submit(process,pid):pid for pid in todos}
        for i, future in enumerate(as_completed(tasks),1):
            try:
                future.result()
            except Exception as exc:
                failures.append(tasks[future])
                print(f"Failed {tasks[future]}: {type(exc).__name__}",flush=True)
            if i % 50 == 0 or i == len(tasks):
                print(f"GitHub {i:,}/{len(tasks):,} processed ({len(failures)} failures)",flush=True)
    if failures:
        raise SystemExit(f"{len(failures)} project failures; rerun to retry")
    publish(args.scratch,ids)


if __name__ == "__main__":
    main()
