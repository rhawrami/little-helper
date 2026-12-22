# Handoff: status and next steps (2026-12-17)

Where the census collection stands after the droplet run, and what is left to do on another machine. Anyone picking up census work should read this first. For the subsequently developed longitudinal performance workstream, use the [current Phase 2 handoff](performance_handoff.md) instead; the standing working rules below still apply.

## Status

- **Freeze:** `2026-11` in `config/study.yaml`: analyses read every table as of 2026-12-01 00:00 UTC, so the data run through November 2026. Every repo must be collected after that instant; `uv run lh status --set census` lists any that are not.
- **Git:** every census repo except Linux was extracted after the freeze (the 1,205 cloned before it were re-extracted 2026-12-09 to 12-10), and 1,178 of the 1,179 projects are normalized.
- **GitHub:** the census crawl finished 2026-12-13: 2,997,877 PRs and 2,020,047 issues, every pass complete and after the freeze. All 1,020 projects with GitHub data are normalized.
- **Bucket:** the Spaces bucket (prefix `little-helper/`) holds everything: raw pages, git extracts, canonical tables, cursors, logs. The droplet holds nothing that is not also there (checked 2026-12-14 with `lh sync push --dry-run`).
- **Dashboard:** refreshed 2026-12-14 with data through November 2026; code and refresh steps in [analysis/dashboard/](../analysis/dashboard/README.md).
- **Not collected:** Linux's git history (below), and review data for projects on other forges (regime C) and mailing lists (regime D): their git history is in, but those collectors are not built.

## Linux on a larger machine

Linux (a 6.3 GB clone) is the one repo left. Its extraction went over a 2.5 GB memory cap on the 3.9 GB droplet, so it runs on a machine with more RAM.

1. Clone the repo and run `uv sync`.
2. Write `config/local.yaml` from [deploy/local.yaml.example](../deploy/local.yaml.example) with the same bucket settings (`s3_bucket`, `s3_endpoint`, `s3_prefix: little-helper`, `s3_profile`), and give the machine its own Spaces key in `~/.aws/credentials`. No GitHub token is needed.
3. `uv run lh sync pull`: downloads only the cursors, selection tables and git `meta.json` files. Collecting refuses to start without it.
4. **Get the owner's explicit go-ahead before the next step.** With the bucket configured, `lh collect` and `lh normalize` upload as they commit, and the standing rule is that data reaches the bucket only from the droplet unless the owner makes an exception.
5. `uv run lh collect git linux`, then `uv run lh normalize git linux`, then `uv run lh sync push` (picks up anything whose upload failed).
6. `uv run lh status --set census`: should report every repo collected after the freeze.
7. Commit the new manifest under `data/manifests/git/`, re-run the dashboard aggregation and refresh the page.

Linux is in `config/sets/census.txt` and under `git.defer_over_mb` (14,000 MB), so it is not held back. Collect it on one machine only.

## Working rules

The project owner's standing rules for anyone (or any agent) running the pipeline:

- **Secrets:** never paste, print or commit a token or key. Tokens live in files only the user can read (`~/.config/little-helper/github-token`, `~/.aws/credentials`).
- **GitHub:** one token, one stream of requests. Never run a second crawl, a second token, or ad-hoc API calls (`gh api`) alongside a running crawl.
- **Bucket:** keep the Space private; don't change its access, ACL or CDN settings. Don't write the Space's name or region into committed files or logs you share.
- **Long runs** go under a supervisor (`deploy/supervise.py` or the systemd service), never an interactive shell.
- **Failures:** diagnose from the logs and propose a fix with a test; ask before changing code or restarting a run.
- **Git:** commit only when asked; don't push without being asked. Only `data/manifests/` and `data/selection/` hold data in git; `config/local.yaml` and `.env` stay uncommitted.
- **Privacy:** anything published identifies people only by salted hashes, with the salt kept outside the repo. No salt exists yet: the dashboard publishes only counts and project names.
- **Inclusion** is rule-based, never by hand.

## Shutting down the droplet

Once this branch is pushed: revoke the droplet's GitHub token and Spaces key, then destroy the droplet. The bucket stays and is the copy that matters.
