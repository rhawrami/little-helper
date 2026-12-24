# Foundational open source through November 2026

[Census overview](public/census.html) · [PR and issue census](public/census.html?report=review) · [Commit case studies](public/census.html?report=cases) · [Contributor and policy study](public/census.html?report=followup) · [PR size and type](public/census.html?report=pr-shape) · [Data schema](SCHEMA.md)

The reports share one HTML file that works offline when opened from a checkout. Its Parquet links point to the adjacent files. All results use the common cutoff of December 1, 2026 at 00:00 UTC.

## What changed

The first-pass cohort contains 1,104 of the 1,179 projects, each with at least 12 active months in January 2019–November 2022. Comparing December 2025–November 2026 with the previous twelve months:

- Non-bot commit volume increased **26%**. Of 1,009 projects with prior-year commits, **633 (62.7%)** grew. The median increase was **23.1%**. The median for projects aged 10–19 years at the December 2022 baseline was **28.3%**, versus **13.3%** for those under five years. Genre and stack results are exploratory because only 145 census projects have a curated or unambiguous description-based genre.
- The email-only count of first-time Git author records rose from **23,061 to 36,989**. With within-project name and email matching, it went from **20,674 to 34,177**. The increase remains visible under both identity definitions.
- First-time GitHub PR openers rose from **27,652 to 57,975** account–project records. First recorded GitHub merges grew from **14,051 to 22,843** account–project records by merge date. First-time issue filers fell from **45,891 to 35,874**. For December–October opening cohorts with full follow-up, first PRs merged within 30 days at **27.7%**, down from **34.9%**. Later PRs went from **68.3% to 64.0%**.
- Overall PR intake increased about **50%**. The share of eligible PRs receiving a human response within seven days fell from **64.2% to 58.3%** across comparable December–October opening cohorts.
- AI-related `Assisted-by` trailers appeared on **17,348** commits in the latest year, up from **4** in the prior year. Linux accounted for **6,201** of the latest year's recorded commits. Rechecking the archived SVN imports recovered **38** in Apache HTTP Server and **one** in APR-util. These commits were already visible in the broader message-marker series.

The overview also shows changed-file composition and annotated stable release tags for Linux, curl, NumPy, and zlib. These projects recorded 26 tags in the latest year and 28 in the prior one under the project-specific tag rules. Tag dates proxy release cadence in this small sample.

## Linux and the Epoch series

On July–September 2026, Epoch's public series averages **394.3 newcomers per month**. Our email-only method gives **467.3**. Grouping by name and email with the kernel's captured `.mailmap` gives **395.0**. For 2015–2024, Epoch and our alias-adjusted results are **122.5** and **122.7** per month. The supplied Epoch snapshot ends after September. Epoch's published series uses a reporting lag and its monthly results can be revised. [Epoch AI’s chart and documentation](https://epoch.ai/data/linux-kernel-new-contributors?view=graph) · [Epoch's public CSV](https://epoch.ai/data/ai-impacts/series/linux-kernel-first-time-contributors-monthly.csv)

Our alias-adjusted Linux July–September cohorts contained **483** newcomers in 2025 and **1,185** in 2026. The share with another qualifying commit on a later day within 60 days rose from **26.5% (128)** to **30.0% (355)**. The corresponding 30-day rates were **19.3%** and **25.1%**. LLVM, Mesa, GCC, FFmpeg, glibc, and NumPy also had more identified newcomers than the same quarter a year earlier, with different return-rate changes. PostgreSQL's Git author fields yielded zero observed newcomers in both windows. A Git-author series has limited coverage of contribution credit in workflows where the committer applies patches under their own author identity.

The most common Linux first-patch directory was `drivers`, touched by 623 first commits in July–September 2026. The monthly median first commit changed 7–8 included lines, compared with 12–13 for established contributors. These comparisons describe the cohort of landed commits. The upstream `.mailmap` used here is pinned to [the captured Linux revision](https://github.com/torvalds/linux/blob/db76e4b3b62c3466ba829ce49da26324be6ae1f2/.mailmap). Name matches can combine distinct people. Undocumented aliases can split one person. Outside Linux, the sensitivity series joins exact normalized emails and multi-part names from the captured history.

## Did the share addressing earlier issues fall?

The observed proxy moved **up**. For known non-bot accounts in the established cohort with collected GitHub issues, **29.3%** of PRs mentioned a validated prior issue in the latest twelve months, up from **22.0%**. The explicit-closing-keyword measure rose from **14.0% to 21.2%**. Requiring the issue to be at least seven days older gave **12.3% to 17.5%**. The broad measure rose among first PRs and among later PRs. Of **380** projects with at least 30 eligible PRs and at least 95% archived-text coverage in each year, **92** declined. The median project gained **7.0 percentage points**. Among eligible Git commits, the broad reference measure went from **9.3% to 10.9%**.

The PR measure parses the earliest archived title and description, verifies that each reference resolves to a collected issue, and requires the issue to predate the PR. Git commit references use the commit message. Missing tracker coverage, informal coordination, and unobserved links limit interpretation. Only **1.5%** of the latest year's eligible PR texts were captured within seven days of opening, so this is evidence about archived descriptions. Issue closure counts are a separate outcome. The measure “no observed link to a prior issue” leaves room for legitimate initiative, documentation, and work coordinated away from an issue. [GitHub’s linking documentation](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/linking-a-pull-request-to-an-issue)

## What changed around policy events?

The study records **12 manually reviewed policy edits** and **236 first observed agent instruction files**. The instruction-file scan uses recognized filenames and excludes vendored and dependency directories. Node.js first enters that series in August 2026 with its own `AGENTS.md`. For each reviewed policy edit, the event date is the first first-parent integration of that revision into the observed default branch. The public event table links the revision and preserves the integrated commit hash.

Comparators are drawn from projects with the same review regime and similar six-month pre-event Git and PR activity. Counts are expressed as percentage changes from the pre-event mean. Response, merge, and linked-issue rates use percentage-point moves. The chart shows the treated change minus matched comparator change, with event month omitted from the matched estimates. The post window stops at the next reviewed policy event or the freeze.

There is no common direction across the early disclosure cases. PR opening changes relative to comparators are positive for ESLint and SciPy and negative for NumPy and OpenSSL under this design. Linux landed a change removing its recommended `Assisted-by` format on October 21. Its observed AI-related trailers fell from **173 per 1,000** October commits to **61 per 1,000** in November. There is one fully observed post month and insufficient comparable mailing-list projects for that matched estimate. TypeScript's November 17 change made disclosure optional when AI assists PR writing while retaining limits on undirected activity. It has zero full post months in this freeze.

These are exploratory event comparisons. Policy changes can respond to incoming contributions, controls can adopt unmeasured policies, and written policy changes can directly alter the visibility of the indicators. The verified set contains narrower disclosure relaxations. It does not establish a broad ban-to-allow reversal with enough post-event data to estimate a response.

## PR descriptions, diffs, and purpose

The PR size study processes **2,727,445 PRs across 1,020 projects** opened from January 2016 through November 2026. For PRs opened by known non-bot accounts in the established cohort, the two twelve-month windows compare as follows:

| Measure | Dec 2024–Nov 2025 | Dec 2025–Nov 2026 |
|---|---:|---:|
| PRs | 261,111 | 408,757 |
| Median description characters | 368 | 732 |
| Median files changed | 2 | 3 |
| Median additions + deletions | 40 | 59 |
| 90th percentile additions + deletions | 576 | 693 |
| Median source-file additions + deletions | 10 | 14 |

Among **405** established projects with at least 30 qualifying PRs in each window, median description length rose in **364**, median total changed lines rose in **327**, and median source-file changed lines rose in **275**. Omitting PR snapshots with an update recorded after the freeze leaves latest-year medians of **709** description characters and **57** total changed lines.

In the latest year, PRs classified as features had a median diff of **226** changed lines, versus **50** for bug fixes and **12** for documentation. About **57%** of known non-bot PRs in the established cohort stayed unclassified. Counts and medians within the inferred classes describe the observed labels, titles, and path evidence. Among PRs with visible AI markers, median description and diff sizes were **1,123 characters** and **82 changed lines**, versus **690** and **57** for those with no detected marker. Differences in project and work mix can affect that comparison.

Description lengths include Markdown and templates. GitHub’s change counts describe the archived patch. Source-file estimates include comments and whitespace in recognized language files, excluding tests, docs, builds, generated code, and vendored paths. About **99.9%** of the latest-year PRs in this cohort had archived files and line totals that reconciled to GitHub’s PR totals. The plots group PRs by opening date. Size and type fields come from the archived snapshot, so edits after submission can affect the measured shape.

## Review outcomes and sample sensitivity

For the matched December–August PR opening cohorts, the share still open at 90 days rose from **9.0% to 11.4%** and the share closed without merging rose from **22.2% to 25.5%**. The share merged within 90 days fell from **68.8% to 63.1%**. Among PRs merged within 90 days, median changed lines rose from **37 to 49**. The pooled source-file additions-to-deletions ratio rose from **1.25 to 1.78**, while it moved from **1.76 to 1.74** in the November 2022 Debian subset. These patch measures describe archived PR diffs.

Accounts whose first observed PR was in December 2024 or later contributed **78%** of the increase in known non-bot PRs across the two full study years. Earlier accounts that submitted PRs in both years averaged **31** PRs per account–project record in the prior year and **38** in the latest year. Among Git authors whose first qualifying commit fell in June–August, the share with another qualifying commit within 90 days rose from **24.4% to 29.1%**. The share active specifically on days 61–90 rose from **7.6% to 8.7%**.

Each cell shows the observed change and the central 95% of 2,000 paired project bootstrap draws. The Debian subset uses projects with a high or dominant dependency tier in the November 2022 snapshot. The largest-project check ranks by prior-period commits for the Git outcome and prior-period PR openings for the PR outcomes.

| Outcome | Established cohort | 2022 Debian subset | Excluding the 10 largest |
|---|---:|---:|---:|
| First-time Git author growth | +65.3% [54.6%, 76.2%] | +73.4% [54.5%, 88.7%] | +60.1% [50.7%, 69.8%] |
| PRs open at 90 days, pooled | +2.43 pp [1.66, 3.33] | +1.53 pp [0.30, 2.63] | +2.81 pp [1.89, 3.70] |
| PRs open at 90 days, equal project weight | +2.91 pp [1.91, 3.95] | +3.04 pp [0.79, 5.41] | +2.94 pp [1.86, 4.03] |
| Merged PR size, median paired project change | +10.5 lines [7.75, 13] | +4 lines [3, 7] | +11 lines [7, 13.5] |

The equal-weight open rate and merged-size comparison use projects with at least 30 relevant PRs in each period. The bootstrap keeps both periods together for each project and measures sensitivity within the selected census. [Summary CSV](public/paired_project_bootstrap_summary.csv) · [Resampled estimates](public/paired_project_bootstrap_draws.parquet) · [Excluded projects](public/paired_project_bootstrap_exclusions.csv)

## Commit case studies

- **Apache HTTP Server.** Commits rose from **174 to 1,426**. The spring jump began before the October 26 move from SVN and a read-only GitHub mirror to GitHub merging. The corrected trailer series identifies **38** AI-naming `Assisted-by` commits of **266** commits with broader AI markers. The PR dashboard marks the workflow change. [Apache developer notes](https://httpd.apache.org/dev/devnotes.html)
- **LAPACK.** Commits rose from **99 to 659** and first-parent events from **40 to 235**. The **142** visible AI markers came through coauthor trailers. [LAPACK commit history](https://github.com/Reference-LAPACK/lapack/commits)
- **FFmpeg.** Commits rose from **3,983 to 7,455**. October and November accounted for **2,374** commits and **300 of the 341** latest-year AI markers. The restriction on AI-generated patches applies to patches sent with vulnerability reports. The general developer guide offers optional AI review. [FFmpeg security reporting](https://ffmpeg.org/security.html) · [Developer guide](https://ffmpeg.org/developer.html)
- **Node.js.** Commits rose from **2,327 to 3,806**. Visible AI attribution appeared on **631** commits, including **617** with an AI-naming `Assisted-by` trailer. The project published its contribution guidance in August 2026. [Node.js AI guidelines](https://github.com/nodejs/node/blob/main/doc/contributing/ai-guidelines.md)
- **Boost superproject.** Non-bot commits other than pointer-only updates rose from **14 to 34**. In the last four twelve-month windows, pointer-only counts were **539, 659, 631, and 682**. These counts follow changes in the pinned versions of libraries. Individual library histories fall outside this census row. [Boost update workflow](https://github.com/boostorg/boost/blob/master/.github/workflows/commit-bot.yml)

The PR and issue census covers **1,020 GitHub PR projects** and **972 GitHub issue projects**. The issue outcome panel reports archived last-closure dates, closure reasons, and closure within 30 days of opening. Some issues re-opened after an earlier closure, so archived last-closure dates can omit earlier events.

## Publication and reproduction

The public directory uses aggregate tables, public project metadata, and commit citations. It contains no repository archive credentials, private storage identifiers, raw text, account logins, or email addresses. Epoch’s series is redistributed with attribution under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), as documented on the source page. Embedded visualization libraries are [D3 and Observable Plot](third_party/) with their upstream notices.

The [rebuild guide](README.md) lists the pipeline commands and the [schema guide](SCHEMA.md) explains the join keys and fields.
