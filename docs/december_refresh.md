# December 2026 refresh (freeze 2026-12)

Adds December 2026 to the original census and the supplement. Written 2026-12-28; the commands
have not yet been run for this freeze.

## Before changing the freeze

(Done 2026-12-29 except the commit.) The November pages must be final first, because every build reads the freeze from `config/study.yaml`.

1. Let the supplement crawl finish.
2. `uv run --frozen python analysis/census/supplement.py data/analysis/supplement --fresh`
3. Commit the page and `data/manifests/`.

## Switch (daily, from 2026-12-29)

December is added a day at a time. In `config/study.yaml`, `at` is midnight UTC at the start of the first
day not yet covered, and `name` is that date. The first switch, on 2026-12-29, covers December 1-28:

```yaml
freeze:
  name: "2026-12-29"
  at: "2026-12-29T00:00:00Z"
```

After each day's pulls finish, move both forward one day and pull again. The last step is
`2027-01-01T00:00:00Z`, on or after that instant. Update `tests/test_freeze.py` with each change.
Report date windows and labels follow this value.

`lh collect git --refresh` re-clones every repository cloned before `at`, so a daily Git pull repeats
the whole history download. GitHub re-runs are incremental. A Git pull after 2027-01-01 covers all of
December by itself.

## Collect

One Git job and one GitHub job can run side by side. Run the two sets one after the other within each.

```bash
python3 deploy/supervise.py start git --set census --refresh --memory-max 8G
python3 deploy/supervise.py start github --set census --memory-max 1536M
```

When each finishes, start the same kind again with `--set supplement`.

- Estimated 1 to 1.5 days of running (not measured). Stop with `supervise.py stop git|github` before
  shutting down.
- `lh status --set census` (or `supplement`) lists anything not yet covering the freeze.
- Linux and other very large histories need more memory than the default cap; hence 8G.

## Rebuild

Use new scratch directories. Checkpoints are keyed by project, so reusing a November directory
would silently keep November results.

Canonical tables must be rebuilt first (`supplement.py` does not redo existing Git tables):

```bash
uv run --frozen lh normalize git --set census
uv run --frozen lh normalize github --set census
uv run --frozen lh normalize git --set supplement
uv run --frozen lh normalize github --set supplement
```

Supplement:

```bash
uv run --frozen python analysis/census/supplement.py data/analysis/supplement-2026-12
```

Original census: follow the commands in [analysis/census/README.md](../analysis/census/README.md),
replacing the scratch directories with `data/analysis/census-2026-12`, `.../followup` and
`.../pr-shape` under it, and passing `--base data/analysis/census-2026-12` to `pr_shape.py`.
Publishing overwrites `analysis/census/public/`; the November files remain in Git.

Then the combined page:

```bash
uv run --frozen python analysis/census/complete.py data/analysis/census-2026-12 data/analysis/supplement-2026-12 data/analysis/complete-2026-12
```

## Check before reading results

- Responses within 7 days and merges within 30 days are incomplete for late December until
  late January.
- December is a holiday month; compare with December 2025, not with November 2026.
- Still tied to November: the written findings in `analysis/census/RESULTS.md`, and the Linux
  comparison with Epoch (July to September 2026) in the follow-up report.
