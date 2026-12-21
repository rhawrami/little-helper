"""`lh`: the little-helper command line.

    uv run lh info                               where data goes, free space, token status
    uv run lh projects [--set slice]             list configured projects
    uv run lh selection rebuild                  re-run the offline selection steps
    uv run lh selection export                   regenerate config/projects/*.yaml
    uv run lh collect git curl zlib              clone -> extract -> delete
    uv run lh collect github --set slice         PRs and issues via GraphQL (resumable)
    uv run lh normalize git --set slice          raw -> canonical tables
    uv run lh status --set slice                 what has been collected
    uv run lh plot xz                            quarterly activity charts (HTML)
    uv run lh sync check|push|pull               object storage (DigitalOcean Spaces, S3)
"""

from __future__ import annotations

import argparse
import functools
import json
import shutil
import sys
import time
from datetime import datetime, timezone

from . import config, objects, paths


def _add_selection(p: argparse.ArgumentParser):
    p.add_argument("projects", nargs="*", help="project ids (see config/projects/)")
    p.add_argument("--set", dest="set_name", help="a named set from config/study.yaml (e.g. slice)")
    p.add_argument("--all", action="store_true", help="every configured project")


def _projects(args) -> list[config.Project]:
    return config.select(args.projects, args.set_name, args.all)


def _table(rows: list[dict], cols: list[str]):
    if not rows:
        print("(nothing)")
        return
    widths = {c: max(len(c), *(len(str(r.get(c, ""))) for r in rows)) for c in cols}
    print("  ".join(c.ljust(widths[c]) for c in cols))
    for r in rows:
        print("  ".join(str(r.get(c, "")).ljust(widths[c]) for c in cols))


def cmd_info(_args):
    from . import ghapi
    from .collect.git import git_version
    for name, d in (("data (LH_DATA_DIR)", paths.data_dir()), ("work (LH_WORK_DIR)", paths.work_dir()),
                    ("manifests (LH_MANIFEST_DIR)", paths.manifest_dir())):
        print(f"{name:28} {d}  [{paths.free_bytes(d) / 1e9:,.1f} GB free]")
    print(f"{'object storage':28} {objects.describe()}")
    print(f"{'projects configured':28} {len(config.load_projects())}")
    print(f"{'git':28} {git_version()}")
    try:
        ghapi.token()
        print(f"{'GitHub token':28} available")
    except ghapi.GitHubError as e:
        print(f"{'GitHub token':28} MISSING ({e})")


def cmd_projects(args):
    ps = config.select(args.projects, args.set_name, True if not (args.projects or args.set_name) else args.all)
    rows = [{"id": p.id, "regime": p.regime, "repos": ",".join(r.github or r.key for r in p.repos),
             "size_mb": round(sum(r.size_mb or 0 for r in p.repos)),
             "collect": ",".join(k for k, v in p.collect.items() if v)} for p in ps]
    _table(rows, ["id", "regime", "size_mb", "collect", "repos"])
    print(f"{len(rows)} projects, {sum(r['size_mb'] for r in rows) / 1024:,.1f} GB of GitHub diskUsage")


def cmd_selection(args):
    from .selection import audit, census, export, harvest, pilot, probe, render, score, signals
    steps = {"census": lambda: census.main(args.names[0] if args.names else "pool", args.limit),"harvest": lambda: harvest.main(args.names), "signals": lambda: signals.main(args.names),
             "score": score.main, "probe": probe.main, "audit": audit.main, "pilot": pilot.main,
             "render": render.main, "export": lambda: export.main(fetch_sizes=not args.no_sizes)}
    if args.step == "rebuild":
        for s in ("signals", "score", "audit", "pilot", "render"):
            print(f"== {s}")
            steps[s]()
    else:
        steps[args.step]()


def _run_logger(source: str):
    """Print with a UTC timestamp and append the same line to <data>/logs/<source>-<time>.log.
    With object storage the log is uploaded every 10 minutes and when the run ends."""
    path = paths.data_dir() / "logs" / f"{source}-{paths.new_run_id()}.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    print(f"logging to {path}", flush=True)
    uploaded = [time.time()]

    def log(msg: str):
        line = f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}Z {msg}"
        print(line, flush=True)
        with open(path, "a") as f:
            f.write(line + "\n")
        if time.time() - uploaded[0] > 600:
            uploaded[0] = time.time()
            objects.settle(path)
    log.path = path
    return log


def _start(log) -> None:
    """Before collecting or normalizing: be in step with object storage."""
    objects.preflight()
    objects.catch_up(log)


def _finish(log) -> None:
    objects.retry_pending(log)
    objects.settle(log.path)


def cmd_collect(args):
    projects = _projects(args)
    log = _run_logger(args.source)
    _start(log)
    try:
        if args.source == "git":
            from .collect import git
            refresh_before = None
            if args.refresh:
                from . import freeze
                refresh_before = freeze.study_freeze().at
            rows = git.run(projects, jobs=args.jobs, keep=args.keep, force=args.force,
                           refresh_before=refresh_before, log=log)
            _table(rows, ["project", "repo", "status", "commits", "file_rows", "policy_versions", "clone_mb",
                          "kept_mb", "seconds", "error"])
        else:
            from .collect import github
            rows = github.run(projects, only=args.only, log=log)
            _table(rows, ["project", "repo", "status", "kind", "mode", "items", "platform_total", "pages", "seconds",
                          "error"])
    finally:
        _finish(log)
    failed = [r for r in rows if str(r.get("status", "")).startswith("failed")]  # "not found" is a config problem
    if failed:
        print(f"{len(failed)} repo(s) failed; re-run the same command to resume them", file=sys.stderr)
        sys.exit(1)


def cmd_normalize(args):
    projects = _projects(args)
    log = _run_logger(f"normalize-{args.source}")
    _start(log)
    try:
        if args.source == "git":
            from .normalize import git
            git.run(projects, log=log)
        else:
            from .normalize import github
            github.run(projects, log=log)
    finally:
        _finish(log)


def cmd_sync(args):
    if not objects.enabled():
        raise SystemExit("object storage is off: set LH_S3_BUCKET (and LH_S3_ENDPOINT for Spaces); see deploy/README.md")
    print(f"object storage: {objects.describe()}")
    print(f"data dir: {paths.data_dir()}")
    if args.action == "check":
        objects.check()
        return
    if args.action == "push":
        c = objects.push(prune=args.prune, dry_run=args.dry_run)
        print(f"{'would upload' if args.dry_run else 'uploaded'} {c['uploaded']:,} files ({c['bytes'] / 1e6:,.1f} MB); "
              f"{c['present']:,} already there; {c['pruned']:,} local copies deleted; "
              f"{c['conflicts']} conflicts; {c['failed']} failed")
        if c["failed"] or c["conflicts"]:
            sys.exit(1)
    else:
        c = objects.pull(everything=args.all, dry_run=args.dry_run)
        print(f"{'would download' if args.dry_run else 'downloaded'} {c['downloaded']:,} files "
              f"({c['bytes'] / 1e6:,.1f} MB); {c['present']:,} already here; "
              f"{c['skipped']:,} left in the bucket" + ("" if args.all else " (read from there as needed)"))


def cmd_plot(args):
    from .explore import timeseries
    print(timeseries.main(args.project, args.out))


@functools.cache
def _probe():
    """The selection probe's per-repo counts: the parquet in the data dir when this machine
    ran the selection, else the copy committed in data/selection/ (a fresh droplet)."""
    import polars as pl
    parquet = paths.derived_dir("selection", "github_probe.parquet")
    csv = paths.published_dir("selection", "github_probe.csv")
    df = pl.read_parquet(parquet) if parquet.exists() else pl.read_csv(csv) if csv.exists() else None
    if df is None:
        return {}
    return {r["repo"].lower(): r for r in df.iter_rows(named=True)}


def r_totals(repo, kind: str) -> int | None:
    """Platform total from the selection probe, before a repo's first GitHub pass."""
    r = _probe().get(repo.github.lower()) if repo.github else None
    if r is None:
        return None
    parts = ("merged_prs", "closed_unmerged_prs", "open_prs") if kind == "prs" else ("open_issues", "closed_issues")
    values = [r.get(c) for c in parts]
    return None if any(v is None for v in values) else sum(values)


def cmd_status(args):
    from . import store
    objects.preflight()
    from . import freeze
    from .collect.git import successful_runs
    # Coverage of the study freeze: a source covers it once a complete pass (or clone) started at or after it.
    at = freeze.study_freeze().at
    behind: dict[str, int] = {}
    rows = []
    totals = {"prs": [0, 0], "issues": [0, 0]}
    timed = {"prs": [0, 0.0], "issues": [0, 0.0]}  # items, seconds of full passes
    current = {"prs": [0, 0.0], "issues": [0, 0.0]}  # the same for passes begun before timing was recorded
    for p in _projects(args):
        for r in p.repos:
            row = {"project": p.id, "repo": r.github or r.key}
            runs = successful_runs(r.key)
            if runs:
                meta = json.loads((runs[-1] / "meta.json").read_text())
                row["git"] = f"{meta['run_id']} ({meta['commits']:,} commits)"
                if datetime.fromisoformat(meta["cloned_at"]) < at:
                    row.setdefault("before_freeze", []).append("git")
            elif p.wants("git"):
                row["git"] = "-"
                row.setdefault("before_freeze", []).append("git")
            if r.github and (p.wants("github_prs") or p.wants("github_issues")):
                st = store.load_state(paths.state_dir("github", f"github.com/{r.github}".lower() + ".json"))
                for k, want in (("prs", p.wants("github_prs")), ("issues", p.wants("github_issues"))):
                    if not want:
                        continue
                    s = st.get(k) or {}
                    total = s.get("platform_total") or r_totals(r, k)
                    done = total if s.get("complete") else s.get("items_done", 0)
                    totals[k][0] += done or 0
                    totals[k][1] += total or 0
                    if s.get("timed_seconds"):
                        timed[k][0] += s.get("timed_items", 0)
                        timed[k][1] += s["timed_seconds"]
                    elif s.get("mode") == "full" and s.get("run_items") and st.get("updated_at"):
                        secs = (datetime.fromisoformat(st["updated_at"])
                                - datetime.fromisoformat(s["run_started_at"])).total_seconds()
                        current[k][0] += s["run_items"]
                        current[k][1] += max(0.0, secs)
                    wm = s.get("watermark") if s.get("complete") else None
                    if not wm or datetime.fromisoformat(wm) < at:
                        row.setdefault("before_freeze", []).append(k)
                    row[k] = ("complete" if s.get("complete") else
                              f"{done:,}/{total:,}" if total else (f"{done:,}" if s else "-"))
                if st.get("heavy"):
                    row["heavy"] = len(st["heavy"])
            for k in row.get("before_freeze", []):
                behind[k] = behind.get(k, 0) + 1
            row["before_freeze"] = ",".join(row.get("before_freeze", []))
            rows.append(row)
    _table(rows, ["project", "repo", "git", "prs", "issues", "heavy", "before_freeze"])
    print(f"freeze {freeze.study_freeze().name} ({at:%Y-%m-%d %H:%M}Z): "
          + ("every repo collected after it" if not behind else
             "repos last collected before it (not yet covering it): "
             + ", ".join(f"{k} {n:,}" for k, n in sorted(behind.items()))))
    # PRs and issues are collected one request at a time, so their times add up. Each kind
    # gets its own rate: issue pages are about four times faster than PR pages.
    hours_left, unknown = 0.0, []
    for k in ("prs", "issues"):
        done, total = totals[k]
        if not total:
            continue
        line = f"{k}: {done:,} of {total:,} collected ({done / total:.0%})"
        items, secs = timed[k] if timed[k][1] >= 600 else (timed[k][0] + current[k][0], timed[k][1] + current[k][1])
        if total > done and items and secs >= 60:
            rate = items / secs * 3600
            hours_left += (total - done) / rate
            line += f"; {rate:,.0f}/hour in full passes, about {(total - done) / rate:,.1f} hours left"
        elif total > done:
            unknown.append(k)
        print(line)
    if hours_left:
        print(f"about {hours_left:,.1f} hours left in all, not counting restarts"
              + (f" or {' and '.join(unknown)} (no rate measured yet)" if unknown else ""))


def cmd_clean_work(_args):
    d = paths.work_dir()
    if d.exists():
        shutil.rmtree(d)
    print(f"removed {d}")


def main(argv: list[str] | None = None):
    ap = argparse.ArgumentParser(prog="lh", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("info", help="paths, free space, token status").set_defaults(fn=cmd_info)

    p = sub.add_parser("projects", help="list configured projects")
    _add_selection(p)
    p.set_defaults(fn=cmd_projects)

    p = sub.add_parser("selection", help="sample-selection steps")
    p.add_argument("step", choices=["harvest", "signals", "score", "probe", "audit", "pilot", "render", "export",
                                    "rebuild", "census"])
    p.add_argument("names", nargs="*", help="harvest: sources; signals: lenses; census: stage")
    p.add_argument("--limit", type=int, help="census lookup: fetch at most this many")
    p.add_argument("--no-sizes", action="store_true", help="export: skip fetching GitHub repo sizes")
    p.set_defaults(fn=cmd_selection)

    p = sub.add_parser("collect", help="collect raw data")
    p.add_argument("source", choices=["git", "github"])
    _add_selection(p)
    p.add_argument("--jobs", type=int, help="git: clones in flight (default from config/study.yaml)")
    p.add_argument("--keep", action="store_true", help="git: keep the clones in LH_WORK_DIR")
    p.add_argument("--force", action="store_true", help="git: re-extract repos that already have an extract")
    p.add_argument("--refresh", action="store_true",
                   help="git: re-extract only repos whose newest extract was cloned before the study freeze")
    p.add_argument("--only", choices=["prs", "issues"], help="github: collect only PRs or only issues")
    p.set_defaults(fn=cmd_collect)

    p = sub.add_parser("normalize", help="raw -> canonical tables")
    p.add_argument("source", choices=["git", "github"])
    _add_selection(p)
    p.set_defaults(fn=cmd_normalize)

    p = sub.add_parser("plot", help="quarterly activity charts for one project (HTML)")
    p.add_argument("project", help="a project id with normalized git and GitHub tables")
    p.add_argument("--out", help="output path (default: data/plots/<project>-timeseries.html)")
    p.set_defaults(fn=cmd_plot)

    p = sub.add_parser("status", help="what has been collected")
    _add_selection(p)
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("sync", help="object storage: check access, push local data, pull what a machine needs")
    p.add_argument("action", choices=["check", "push", "pull"])
    p.add_argument("--prune", action="store_true", help="push: delete local heavy files once verified in the bucket")
    p.add_argument("--all", action="store_true", help="pull: download heavy raw and canonical files too")
    p.add_argument("--dry-run", action="store_true", help="list what would be transferred")
    p.set_defaults(fn=cmd_sync)

    sub.add_parser("clean-work", help="delete LH_WORK_DIR (leftover clones)").set_defaults(fn=cmd_clean_work)

    from .performance.runner import add_parser as add_bench_parser
    add_bench_parser(sub)

    args = ap.parse_args(argv)
    try:
        args.fn(args)
    except KeyboardInterrupt:
        print("\ninterrupted; committed data and cursors are saved, re-run the same command to resume", file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    main()
