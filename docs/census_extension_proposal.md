# The census supplement: pending, missed and newer projects

2026-12-21. **Frozen 2026-12-22 (section 4); the original census is unchanged.** Decisions for the
pending projects are in [`census_pending_review.yaml`](../config/selection/census_pending_review.yaml);
every candidate below is in [`extension_candidates.csv`](../data/selection/extension_candidates.csv).
Selection background: [`sample_selection.md`](sample_selection.md).

## Recommendation

Keep the published 1,179 projects frozen as the **original census**. Collect these additions as the **supplement**,
and report the main results with and without it. Most of these gaps were found after seeing the original results, so
the rules use evidence of use, not growth, and the original must stay visible.

| Track | Candidates | How to use it |
|---|---:|---|
| Pending, accept | 38 | Main panel |
| Package-dominant | 313 | Main panel, after removing pieces of larger projects |
| Developer tools | 52 | Main panel; 39 still need their history size confirmed |
| Quiet core | 71 | Separate panel: too few commits for activity trends |
| New, 2020 to Nov 2022 | 82 | Separate panel |
| New, Dec 2022 onward | 28 | Separate panel, each checked by hand |

These are upper limits. The five rule-based tracks hold 544 unique projects.

## 1. The 56 pending projects

38 in, 5 deferred, 8 out, 3 replaced by a successor, 2 on hold. Most were flagged for metadata, not doubt.

| Decision | Projects | Why |
|---|---|---|
| In: licence (20) | SQLite, Redis, Vim, OpenLDAP, krb5, D-Bus, FreeType, ImageMagick, libtiff, libgd, libbsd, lsof, Tcl/Tk, AppArmor, SELinux, nose2, JLine, Jaxen, reline, ruby/json | Free software, but misread or missing from the OSI list. Redis has offered AGPLv3 since 2025 |
| In: mapping (11) | Babel, Next.js, R, NSS, ANTLR 4, Beautiful Soup, gdbm, libtirpc, newt, S-Lang, opencsv (`source`) | The hand mapping is right |
| In: maintained fork (4) | lm-sensors, pyasn1, pyasn1-modules, webjars-locator-core | The fork carries on a project whose original is inactive or superseded |
| In: source change (3) | bash, Ghostscript, help2man | Enough history, but not where we looked |
| Deferred (5) | Mercurial, openpyxl, Docutils, Netpbm, LAME (`svn`) | Eligible, but in Mercurial or Subversion, which the collector cannot read. Excluded for now |
| Replace (3) | FindBugs, JavaMail, JSR 311 | Development moved before the cutoff: SpotBugs, Jakarta Mail, Jakarta REST |
| Hold (2) | GMP, libcanberra | No live upstream history we can read. GMP's mirror has 18,341 earlier commits but stops in February 2025 |
| Out (8) | caniuse-lite, mdn/data, DefinitelyTyped | Data, or a collection of unrelated packages |
| | source-map-js, csstools/normalize.css | Forks with 25 and 34 commits of their own before the cutoff |
| | enum34, ruamel.yaml.clib, xmlto | History gone, or 35 and 93 commits |

- **Licence rule.** Accept a licence approved by OSI, listed as free by the FSF, **or** accepted in
  Debian main. OSI approval alone drops SQLite and Vim. Debian acceptance was not checked project by project.
- **bash** has 192 earlier commits on its default branch, but 1,129 on `devel`. Use `devel`.
- **Collectors.** Mercurial and openpyxl need Mercurial support; Docutils, Netpbm and LAME need Subversion.
- openpyxl shows no commits in the past year. That is a finding, not a reason to drop it.

## 2. Meaningful projects the rule missed

### Package-dominant projects

The original rule asks for a second kind of evidence. For most libraries that means appearing in
2,000 container images, a fixed number that favours npm:

| Registry | Dominant projects | Pass the original rule |
|---|---:|---:|
| npm | 2,248 | 71% |
| Maven | 379 | 42% |
| PyPI | 839 | 35% |
| Go | 1,131 | 31% |
| crates.io | 349 | 19% |
| RubyGems | 557 | 13% |
| Packagist (PHP) | 650 | 3% |
| NuGet (.NET) | 329 | 0% |

This is why Angular, Apache Spark, Kotlin, PHPUnit, SQLAlchemy, Celery, Vue 2 and Mockito are absent.

**New rule:** top 0.1% of the registry in *every* package measure it reports (library dependents,
application dependents, downloads), with the same 300-commit minimum. It adds 313: 78 PHP, 69 Go, 47 Maven,
42 npm, 41 PyPI, 20 Ruby, 12 Rust, 4 .NET.

- The measures are correlated, so this is one strong kind of evidence, not three.
- Go and Maven report no downloads, so they need only two measures.
- 41 read-only pieces of Symfony are already removed. Doctrine (14), Laravel and others need a hand check.
- .NET stays thin: Newtonsoft.Json, Serilog and NUnit still miss. It needs its own threshold.

### Developer tools

Nobody declares a dependency on tmux. **New rule:** count Homebrew's yearly requested installs as a seventh
channel (top 100 dominant, top 500 high), then apply the original rule. It adds 52, including
Ansible, Maven, Neovim, ripgrep, pnpm, tmux, DuckDB and zsh.

- Homebrew mostly reflects macOS developers, users can opt out, and counts are installs, not people.
- The cutoffs matter: top 50/250 adds 20, top 200/1,000 adds 91.
- A tool absent from our pool cannot be added. GitHub CLI, fzf, Podman, Hugo and Zig are examples; the next pool should nominate
  from Homebrew directly.

### Quiet core

1,595 projects failed only on the 300-commit minimum. Lowering it to 100 adds 539, many of them tiny packages.
**New rule:** ignore size if a project has three kinds of evidence, or was in Debian's top 0.5% in 2022.
That gives 71, including bzip2, libyaml, readline, certifi, idna and typing_extensions.

Ask different questions of these: is anyone maintaining them, how fast are fixes, how many people can
release? A few entries are icons or generic names and need a hand check.

### Tested and not recommended

- **Projects important in 2022 but not now.** 176 Debian sources fit, but most of those I looked at are version
  renames (`python3.10`) or packaging tools. This does not cover language packages, where the hindsight problem remains.
- **OSS-Fuzz enrolment.** 164 near-miss projects have it. Useful as a cross-check, but enrolment is an
  application and review process, not evidence of use.
- **Copied-in code** such as stb or Dear ImGui. Dependency data cannot see it. [World of Code](https://arxiv.org/abs/2409.04830)
  tracks copying and is the right source, as separate work.

## 3. Newer projects

Put these in their own panel. They have little or no history before December 2022, so before-and-after
comparisons do not work. Split by first repository date:

| Cohort | Rule | Candidates | Examples |
|---|---|---:|---|
| 2020 to Nov 2022 | Top 0.1% on one package measure **and** three kinds of use, or passes with Homebrew | 82 | Ruff, LangChain, Vitest, Zod, Hono, axum |
| Dec 2022 onward | Top 0.1% on one package measure, then a hand check | 28 | uv, LiteLLM, oxc, Rolldown, MCP SDKs, Narwhals |

The later cohort has a looser rule because rankings lag for young projects: a three-use rule would drop uv, LiteLLM and
both MCP SDKs. Ranking projects only against others of the same age was tested too; it still missed these and favoured
small helper packages.

- **Compare by age, not date.** Line projects up by months since first release, and compare the first 24 months of each cohort
  with those of older projects.
- **Check for spin-offs.** `vite-plugin-react`, `vite-plugin-vue`, `eslint/rewrite` and `langsmith-python` look like
  code moved out of an existing project, not new projects.
- **The size minimum is biased here.** It counts 300 commits in total, so it uses activity we want to study. Do not use this panel to
  claim that new projects are more active. A fixed first-year measure would be better.
- **Survivors only.** All of these succeeded. A fair picture of new projects needs a random sample by start date, including failures.
- **Applications are still missing.** Ollama, llama.cpp, Bun, mise, Zellij and Jujutsu are in Homebrew's top 500 but outside our pool.
  39 such formulae date from 2020 or later. Require a second signal, such as Docker Hub pulls or 30 distribution
  families, before admitting them. vLLM, Zed and Ghostty would need another source again.

## 4. Cleanup rules

Agreed 2026-12-22, applied, and **frozen the same day** with the package (0.1%) and Homebrew (100/500) cutoffs: 585 candidates became **563**. Drops and reasons: `data/selection/supplement_dropped.csv`.
Facts used: `data/selection/supplement_checks.csv`. Settings: `config/selection/supplement_rules.yaml`.

| Rule | What it does | Result |
|---|---|---|
| Pieces | Drop a repository published from a larger project | 6 dropped, including dotnet/dotnet, which is assembled from other repositories |
| Licence | OSI-approved, FSF-free or in Debian main, today | 1 dropped (Liquibase) |
| Not software | Drop icons, fonts, data and documentation; keep type definitions | 10 dropped |
| Size | 300 commits before December 2022, as in the original census. Quiet core exempt; new projects need 300 in total | 3 dropped: jakarta-mail, pigz, sdl2-compat |
| Duplicates | Drop projects already in the original census | 2 dropped: Maven and Jakarta REST |
| Spin-offs | Keep, but leave out of age-based comparisons | 7 labelled |
| Archived | Keep, and record activity since December 2024 | 14 kept |
| Forks | Keep only a fork whose original is inactive | lm-sensors now comes from its original, which is active |

**Recent activity** (commits from 2024-12-01 to 2026-11-30). Report main results for all projects and for active ones only.

| Group | Projects | No commits |
|---|---:|---:|
| Main groups | 393 | 29 |
| Quiet core | 67 | 19 |
| New projects | 103 | 1 |
| Original census | 1,179 | 85 |

Projects hosted outside GitHub mostly use the date of their last commit.

**Data cutoff:** 2026-12-01 00:00 UTC, the same freeze as the original census (`config/study.yaml`). Collection takes everything
that exists when it runs; `little_helper.freeze` drops later items when data are read.

**Collection** started 2026-12-22 on the owner's desktop, uploading to the Space (the owner's exception to droplet-only uploads).
`keep_local` is on there, because otherwise the collector removes local parquet files under `data/raw/`, benchmark inputs included.
As in the original, a GitHub repository described as a mirror is cloned but not crawled. That leaves out about 1,600 krb5 PRs and
Nmap's 1,150 PRs and 2,100 issues, which are worth a later look.

## 5. Order of work

1. Apply the 38 pending decisions and confirm the three successors.
2. Turn the hand checks for pieces, duplicates, spin-offs and renames into written rules: the study's standing rule is that
   inclusion is rule-based, never by hand. Record any exception with its reason.
3. Freeze the supplement list before collecting anything. Then rerun the main results with and without it.
4. Collect the quiet core and new projects as separate panels.
5. Rebuild the pool with Homebrew nominations and per-registry container thresholds.

## Collection time

About **7 days** of continuous crawling for all 563 projects; about 5 for the main-panel tracks alone. GitHub PRs set the pace.

| Step | Volume | Original run | Supplement |
|---|---:|---|---|
| GitHub PRs | ~1.29M | 3.0M in 327 h (9,189/h) | ~137 h |
| GitHub issues | ~0.92M | 2.0M in 49.5 h (41,122/h) | ~23 h |
| Git histories | ~60 to 70 GB | ~18 active hours for 1,205 repositories | ~4 to 8 h, alongside |

- Hours use original timings from repositories of similar size, and exclude outages and rate limits.
- Volumes use counts from 2026-11-19 plus 6%, the growth seen in the original. Tools missing from that probe were counted on 2026-12-22.
- A faster machine does not help: the collector sends one request at a time and waits on GitHub.

### Collection order

Quickest project first, so progress shows early. About 25 projects take half the time, and they come last.
The order is in [`supplement_order.csv`](../data/selection/supplement_order.csv) and `config/sets/supplement.txt`.

| After | Projects finished | Of those, with PR data |
|---:|---:|---:|
| 6 h | 308 | 254 |
| 12 h | 381 | 327 |
| 24 h | 451 | 397 |
| 48 h | 511 | 457 |
| 72 h | 533 | 479 |
| 96 h | 548 | 494 |
| 120 h | 556 | 502 |
| 144 h | 560 | 506 |

- Finished means its GitHub crawl is done; Git histories run alongside in the same order. Projects without a GitHub crawl count as
  finished at once, so use the second column to judge progress.
- **Early results are not representative.** They hold the smallest projects. Do not compare totals or trends until all are in.

## Reproduce

```bash
uv run python -m little_helper.selection.extension
uv run python -m little_helper.selection.supplement   # collection order; needs the original crawl state
```

Needs the ignored selection tables and the Homebrew snapshot in `data/raw/homebrew/2026-12-21/`
([installs](https://formulae.brew.sh/api/analytics/install-on-request/365d.json),
[formulae](https://formulae.brew.sh/api/formula.json)). Repository histories, successor repositories, the Debian
comparison, OSS-Fuzz and the same-age ranking were one-off checks on 2026-12-21, not part of the script.
Homebrew's collection policy: [docs.brew.sh/Analytics](https://docs.brew.sh/Analytics).
