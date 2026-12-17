# Early-findings dashboard

A private claude.ai page that shows the census's first numbers: https://claude.ai/artifact/VAgFr91tgaP5nRttkwNJjx

| File | What it is |
|---|---|
| `aggregate.py` | Reads the canonical tables of every census project as of the study freeze and writes seven small JSON files: `summary`, `commits_monthly`, `ai_tools_monthly`, `ai_files_cumulative`, `prs_monthly`, `progress`, `top_ai_projects`. Only counts per month, tool, file type or project leave it, never people. |
| `index.html` | The page's text and charts. It reads the seven datasets by those names. |

## Re-running the numbers

```bash
uv run python analysis/dashboard/aggregate.py <out-dir>
```

- It reads through `little_helper.freeze`, which downloads each table from the bucket as needed, so any machine with bucket access can run it. `uv run lh sync pull` first (the default, light pull) so the collection state it checks is local.
- It holds one project's tables at a time, so memory stays small, but it reads every project, so a full run is long. On the droplet it ran in a capped scope (`systemd-run --user --scope -p MemoryMax=2G`).
- Put `<out-dir>` outside the repo. The outputs are data and are not committed.
- `CF_LIMIT=20` limits it to the first 20 projects for a quick test.
- **When the freeze moves,** update `END` and the hard-coded windows (`2019-12`..`2022-11` before ChatGPT, the last 12 months, 2025 H1), and the dates in `index.html`'s text.

Last run: 2026-12-14, freeze 2026-11 (data before 2026-12-01). Normalized then: 1,178 projects' git (all but Linux) and 1,020 projects' GitHub data (every one that has any).

## Updating the published page

The page is a Data-type artifact filled through its store, so updating it is done by asking Claude (it has the Artifact and ArtifactData tools):

1. Upload each JSON file as an asset of the artifact, one per call.
2. In one ArtifactData batch with `if_version`: point each `datasets/<name>` document's `source.url` at `/_blob/<new asset id>`, and, if the text changed, set `files/index.html` to `{"text": <contents of index.html>}`.
3. Delete the old assets once the page shows the new numbers.
