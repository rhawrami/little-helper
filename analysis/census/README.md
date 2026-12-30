# November 2026 census analysis

Open [the public census overview](public/census.html) in a browser from a checkout. The HTML embeds Observable Plot, D3, and the aggregate data and works offline. Its Parquet links assume the datasets are in the same directory. The report accepts date, cohort, age, genre, stack, ecosystem, and project filters and can export the selected project-month rows as CSV. [Project coverage](public/census.html#coverage) counts selected projects with a panel row each month, including zero-commit months, and shows how many recorded a human-classified commit that month.

The same file holds five reports, listed in the bar at the top. Open [the PR and issue census](public/census.html?report=review) for the same project filters applied to GitHub intake, PR response and merge rates, issue closures, first-time accounts, and references to prior issues. Use its GitHub coverage filter to compare projects that have both venues. The report also works offline and exports the selected project-month rows.

The [commit case studies](public/census.html?report=cases) compare Apache HTTP Server, LAPACK, FFmpeg, Node.js, and the Boost superproject.

All five reports share navigation and open offline. In the project search, type a name or ID and use the arrow keys and Enter to choose a suggestion. Select a visible date range, toggle chart series in the legend, or open **Chart data** to inspect and export the plotted values. **Copy view link** keeps the current filter and comparison settings in the report URL. The case studies can overlay a second project, and the PR size report has a dedicated annual view for first-time and returning author cohorts.

## Data products

The [schema guide](SCHEMA.md) maps the analysis Parquets to the canonical Git and GitHub tables and lists the available features.

| File | Grain and purpose |
|---|---|
| `projects.parquet` | One row per census project. Includes fixed-cohort membership, review coverage, age at December 2022, genre, classification provenance, stack, and registry evidence. |
| [`project_selection.parquet`](public/project_selection.parquet) | One row per included project. Records the qualifying significance rule, evidence channels, pre-ChatGPT commit count, and pre-cutoff Debian dependency tier. Join to `projects.parquet` on `project`. |
| `project_month.parquet` | One row per observed project and calendar month, with zero-filled months after the first observed history. Join to `projects.parquet` on `project`. Includes commits, contributor tenure, retention cohorts, attribution, file classifications, PR outcomes and denominators, issues, and release tags. |
| `group_period.parquet` | Totals for the full and fixed cohorts by time period, classification dimension, and group. The periods vary in length. Use `project_months` for exposure and the metric-specific eligible PR counts for review rates. |
| `group_growth.parquet` | Matched, year-over-year commit growth by group. Compares December 2025–November 2026 against December 2024–November 2025. Projects with zero prior-year commits are excluded from growth rates. |
| `assisted_by_tool_month.parquet` | One row per project, month, and parsed tool label. Counts unique commits within each label. A commit can appear in multiple tool rows and generic AI/LLM references have their own labels. |
| `issue_outcome_month.parquet` | One row per covered GitHub issue project and month. Records closure timing and reasons and the 30-day closure numerator and denominator. |
| [`pr_size_project_year_by_cohort.parquet`](public/pr_size_project_year_by_cohort.parquet) | One row per project, December–November window, and PR author cohort. Compares size distributions for first-time and returning GitHub contributors. Includes observation counts and reports percentiles from at least 20 observations per measure. |

The default cohort requires at least 12 active months between January 2019 and November 2022. Main activity uses non-bot-classified, non-merge commits reachable from a collected default branch, deduplicated by SHA within project. Commit time determines the calendar month, with author time as fallback. First-parent counts cover integration events including merges. Bot classification is heuristic.

Boost's scope is the superproject. The pipeline uses gitlink paths from its tree snapshots to count pointer-only commits separately and excludes them from project changes and contributor cohorts. Archived SVN-era messages are reparsed where the normalized trailer index recorded the migration footer. The parser recognizes the original trailer block before the footer and separate review metadata.

Contributors are alias-matched within a project: a shared normalized email or multi-part name joins commits, and Linux also applies its `.mailmap`. Missing emails are omitted from contributor counts, while their commits remain in activity counts. “New” means the first observed qualifying commit month, including history before 2016. Return counts require a later commit within six calendar months and a full observation window. The sum across projects represents contributor–project pairs. The outputs omit identities, GitHub logins, message text, raw labels, and credentials.

PR counts refer to the observed GitHub venue. A human response is a qualifying review or comment from a user account other than the PR author, excluding recognized bots. Merge and response rate denominators use PR opening cohorts with the full stated follow-up. A null denotes an unsupported metric, for example PRs on a mailing-list project. `release_tags` counts annotated stable tags in four projects with checked naming conventions. These are evidence of tag activity. Use separately verified release publication dates to measure shipping at scale.

Project genre comes from the curated candidate map and project config first. A project with no curated layer can be matched by one conservative description rule. Stack groupings are derived from genre. Unknown and ambiguous cases remain unclassified. Registry evidence comes from selection metadata, and project age reflects earliest observed eligible Git history.

The selection table preserves the recorded evidence for the sample. Use `pre_cutoff_debian_dependency_signal` to identify projects that were already highly ranked in the pre-cutoff Debian snapshot. The main inclusion rule draws on multiple sources, some measured in 2026.

## Rebuild locally

From the repo root, follow the normal Spaces setup, then run:

```bash
POLARS_MAX_THREADS=4 uv run --frozen python analysis/census/aggregate.py data/analysis --workers 10 --linux-mailmap data/analysis/followup/linux.mailmap
```

This reads from Spaces and saves only aggregate output and aggregate per-project checkpoints. A retry reuses completed checkpoints for the configured freeze. Use a new output directory if changing metric definitions. For a small trial, pass `--projects` with project IDs and a separate output directory. Rebuild the Parquets from finished checkpoints with `--assemble-only`.

Download the pinned browser libraries once, then render:

```bash
curl -fL https://cdn.jsdelivr.net/npm/d3@7.9.0/dist/d3.min.js -o data/analysis/d3-7.9.0.min.js
curl -fL https://cdn.jsdelivr.net/npm/@observablehq/plot@0.6.19/dist/plot.umd.min.js -o data/analysis/plot-0.6.19.min.js
uv run --frozen python analysis/census/render.py data/analysis --report census
```

The November analysis outputs are local and under the repo’s existing `data/*` ignore rule.

## Public follow-up analysis

`public/census.html` also contains the [contributor, prior-issue, and policy follow-up](public/census.html?report=followup) and [PR size and type](public/census.html?report=pr-shape). `render.py` builds it from the page sources in `templates/`; edit those, not the built file. See [RESULTS.md](RESULTS.md) for findings and [SCHEMA.md](SCHEMA.md) for dataset grains. Published data products are aggregate Parquets. The scratch directory is intentionally ignored because policy screening writes text excerpts for manual review.

After building the base panel and downloading the pinned browser libraries as above:

```bash
mkdir -p data/analysis/followup
curl -fL https://raw.githubusercontent.com/torvalds/linux/db76e4b3b62c3466ba829ce49da26324be6ae1f2/.mailmap -o data/analysis/followup/linux.mailmap
curl -fL https://epoch.ai/data/ai-impacts/series/linux-kernel-first-time-contributors-monthly.csv -o data/analysis/followup/epoch-linux.csv
POLARS_MAX_THREADS=3 uv run --frozen python analysis/census/followup_git.py data/analysis/followup --linux-mailmap data/analysis/followup/linux.mailmap
POLARS_MAX_THREADS=3 uv run --frozen python analysis/census/followup_github.py data/analysis/followup
uv run --frozen python analysis/census/policies.py data/analysis/followup
uv run --frozen python analysis/census/policy_landing.py data/analysis/followup
uv run --frozen python analysis/census/event_study.py data/analysis data/analysis/followup
POLARS_MAX_THREADS=4 uv run --frozen python analysis/census/pr_shape.py data/analysis/pr-shape --workers 12
uv run --frozen python analysis/census/publish.py data/analysis data/analysis/followup data/analysis/followup/epoch-linux.csv analysis/census/public --pr-shape data/analysis/pr-shape
uv run --frozen python analysis/census/issue_activity.py analysis/census/public
uv run --frozen python analysis/census/render.py analysis/census/public --libraries data/analysis
```

The live Epoch CSV can change. The public comparison Parquet preserves the December 2026 observations used here. The Git, GitHub, and PR-size follow-ups reuse checkpoints in their scratch directories. Use a fresh scratch directory after changing metric or identity definitions.

`pr_shape.py` produces the annual author-cohort table from its PR-size checkpoints. `publish.py` copies the aggregate table and builds the selection table from the committed selection decisions and collection plan. See the [schema guide](SCHEMA.md#public-follow-up-parquets) for the window boundaries and denominators.

The agent instruction study accepts recognized instruction filenames and excludes vendored and dependency paths. Use `policies.py --adoption-only` to rerun the adoption scan without producing private policy excerpts.

## Paired project bootstrap

Run `uv run --frozen python analysis/census/pr_outcomes.py data/analysis/peer-followup` to prepare the local PR outcome and merged-patch project-period Parquets, then run `uv run --frozen python analysis/census/bootstrap.py data/analysis/peer-followup`. The bootstrap uses 2,000 draws per outcome and cohort and keeps both periods together when resampling a project. It saves a CSV summary, draw-level Parquet, and the list of excluded projects to the local analysis directory.

Newcomer growth compares December–November windows. PR outcomes and merged patch sizes compare December–August opening cohorts with a full 90 days of follow-up. The equal-project PR rate and paired patch-size change require at least 30 relevant PRs in each period. The largest-project check ranks by prior-year human-classified commits for Git authors and by prior-period PR openings for both PR outcomes.

The [results and downloads](RESULTS.md#review-outcomes-and-sample-sensitivity) include the aggregate bootstrap summary, resampled estimates, and public project exclusions.

## Census supplement

`public/supplement.html` shows the census supplement in the same format. It is in progress while the GitHub crawl runs. Refresh it at any point with:

```bash
uv run --frozen python analysis/census/supplement.py data/analysis/supplement
```

Commit history covers all supplement projects. PR and issue figures use only projects whose crawl is complete, and the rest count as missing. The page opens on the main groups; quiet core and new projects are separate choices in its group filter. When the crawl is finished, run it with `--fresh`, because prior-issue links depend on which projects are included. The release-tag, contributor and policy follow-up, and case-study parts cover chosen census projects, so the supplement page leaves them out.

## Complete set

`public/complete.html` shows the original census and the supplement together, with a methodology tab. Build it
after both sets:

```bash
uv run --frozen python analysis/census/complete.py data/analysis/census-2026-12 data/analysis/supplement-2026-12 data/analysis/complete-2026-12
```

Policy changes, agent-instruction files, release tags and the case studies still cover the original census only.

## Model release lines

The time charts in both pages can mark AI model releases with dashed lines, chosen under "Model releases". `config/model_releases.csv` holds the list, read from the [Epoch Capabilities Index](https://epoch.ai/eci) (Epoch AI, CC BY 4.0) on December 22, 2026, with December releases added on December 30. It covers OpenAI, Anthropic, Google, xAI, DeepSeek, Moonshot and Z.ai.

- `frontier`: the model scored highest among all companies' models of the same weights (open or closed) when it was released. No xAI model has met this.
- The other rows are releases that were their company's best so far within the same weights. They appear when that company is chosen.

Scores are Epoch's current estimates applied to past release dates, so the ranking can differ from what people saw at the time, and Epoch can revise it. Dates are Epoch's, and lines sit at the start of the month or quarter of release. Update the CSV and rerun `render.py` to refresh the lines.

"Companies shown" hides companies, and a view link keeps the choice. Hiding one does not promote another company's model to `frontier`. Names and logos appear above a line only when its neighbors are far enough away; `+1` means one more release in that period. The logo shapes in `company_logos.json` come from [Lobe Icons](https://github.com/lobehub/lobe-icons) (MIT) and only identify the companies.
