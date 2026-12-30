# Little Helper data schema

The November 2026 freeze includes activity before December 1, 2026 UTC. Start with the local analysis Parquets for project-level questions. Use the private canonical tables in Spaces for commit, path, PR, or contributor-cohort questions.

## Analysis Parquets

```mermaid
erDiagram
    PROJECTS ||--o{ PROJECT_MONTH : "project"
    PROJECT_MONTH ||--o{ ASSISTED_BY_TOOL_MONTH : "project and month"
    PROJECTS {
        string project PK
        string name
        string regime
        string genre
        string genre_source
        string stack
        string ecosystem
        date first_commit_month
        string age_at_baseline
        boolean fixed_cohort
    }
    PROJECT_MONTH {
        string project PK
        date month PK
        int commits
        int new_contributors
        int established_contributors
        int assisted_ai
        int prs_opened
        int prs_response_7d
        int release_tags
    }
    ASSISTED_BY_TOOL_MONTH {
        string project PK
        date month PK
        string tool PK
        int commits
    }
```

`group_period.parquet` and `group_growth.parquet` are summaries computed from the project metadata and monthly panel. Their grouping dimensions include genre, stack, age, ecosystem, and data regime. They have no project-level foreign key.

| Feature family | Fields |
|---|---|
| Project metadata | `project`, `name`, `regime`, `genre`, `genre_source`, `stack`, `ecosystem`, `first_commit_month`, `age_at_baseline`, `baseline_active_months`, `baseline_commits`, `fixed_cohort`, `github_prs`, `github_issues`, `release_sample` |
| Commit volume and integration | `commits`, `bot_commits`, `first_parent_events`, `submodule_updates` (Boost superproject pointer-only commits) |
| Contributor tenure | `new_contributors`, `established_contributors`, `new_contributor_commits`, `established_contributor_commits`, `unidentified_commits` |
| Six-month return | `retention_eligible`, `retained_by_6mo` |
| Recorded commit assistance | `assisted_any`, `assisted_ai`, `visible_ai`. The separate tool table breaks down AI-related `Assisted-by` counts by tool, project, and month. |
| File-change composition | `files_source` (other included paths), `files_test`, `files_docs`, `files_build_ci`, `files_excluded`, `lines_changed` |
| PR flow and outcomes | `prs_opened`, `prs_merged`, `prs_mature_7d`, `prs_response_7d`, `prs_mature_30d`, `prs_merged_30d`, `prs_closed_30d` |
| Recorded PR assistance | `prs_marked`, `prs_marked_mature_30d`, `prs_marked_merged_30d` |
| Issues and releases | `issues_opened`, `release_tags` (small annotated stable-tag sample) |

**Interpretation.** `prs_merged` buckets merges by merge month. `prs_merged_30d` and `prs_closed_30d` bucket outcomes by opening month and use `prs_mature_30d` as their denominator. `prs_response_7d` uses `prs_mature_7d`. A null indicates unavailable or inapplicable coverage. A zero indicates no measured event in a covered project-month. Monthly contributor counts summed across months are contributor-months. Newcomers enter once per project under the current email-based identity rule.

## Canonical tables in Spaces

```mermaid
flowchart LR
    P["Project and repository config"] --> G["Git commits · repo + SHA"]
    P --> R["Refs and tree snapshots · repo"]
    P --> GH["GitHub repository facts"]
    GH --> PR["Change proposals · PR ID"]
    GH --> I["Issues · issue ID"]
    G --> F["Commit files · SHA + path"]
    G --> T["Trailers and Git AI markers · SHA"]
    G --> A["Policy and instruction versions · SHA + path"]
    PR --> C["Reviews, comments, files, commits, events, labels · parent ID"]
    I --> IC["Issue comments, events, labels · parent ID"]
    PR --> M["GitHub AI markers · parent and object IDs"]
    I --> M
    PR -. "Optional match via merge_commit or PR commit OID" .-> G
```

The `project` partition is encoded in the object path, `canonical/<table>/project=<id>/part-0.parquet`. Use the project ID and repository key to scope Git joins. Git and GitHub can encode the same repository differently. Use the repository mapping in `config/projects/<id>.yaml` when crossing sources.

| Tables | Grain | Available features |
|---|---|---|
| `commits` | Repository and SHA | Parents, author and committer times and offsets, names and emails, subject and message, bot classification, merge flag, default-branch reachability, first-parent membership |
| `commit_files` | Repository, SHA, and changed path | Added/deleted lines, change type, binary flag, top directory, extension, test/docs/build/CI and vendored/generated flags |
| `trailers`, `ai_markers` | Occurrence on a Git commit | Trailer key and value, including `Assisted-by`, review and sign-off. Marker type, inferred tool, and matched evidence |
| `refs`, `trees` | Repository and ref, or repository, snapshot, and path | Branch/tag name, target, date and annotation flag. Tree paths, types and sizes at default-branch snapshots |
| `policy_files` | Repository, commit SHA, and policy path | Dated policy or instruction-file version, blob hash, size, capped content, default-branch flag, and truncation flag |
| `change_proposals` | GitHub PR ID | Open/close/merge dates, snapshot state and draft flag, author and association, bot/merger, branch and fork evidence, merge commit, changed lines/files and counters |
| `cp_reviews`, `cp_comments` | PR ID and review/comment ID | Submitted/created time, review state, account type and association, review commit OID where present, body length |
| `cp_events`, `cp_files`, `cp_commits`, `cp_labels` | PR ID and event, path, OID, or label | Review request and ready/draft events, close/merge/reopen and force-push events, diff size/path flags, PR commit timestamps, labels |
| `issues`, `issue_comments`, `issue_events`, `issue_labels` | Issue ID and child ID or label | Issue state and resolved reason, dates, author/association, comments, transfers/duplicates and other recorded timeline events |
| `gh_ai_markers`, `gh_repo_facts` | Marker on PR, issue, review or comment, or current repo snapshot | Type, tool and matched evidence. Repository creation, archive/mirror status, issues setting, size, default branch and platform counters |

### Analysis boundaries

- GitHub review and issues are covered where the project uses those venues and is configured for collection. Linux and other mailing-list projects have landed Git history, including review trailers where present. A denominator for all submitted changes requires collecting the relevant review venue.
- GitHub event rows can support timing studies. Some fields such as PR labels, file counts, body-derived AI markers, and Git default-branch reachability reflect the collected snapshot. They can include later edits or later integrations when used in historical comparisons.
- PR-to-commit links can be inferred from merge commit IDs, PR commit OIDs, and commit-message evidence. Squash merges, cherry-picks, and patches reapplied outside GitHub need project-specific validation.
- Canonical identities and text are private research inputs. The analysis Parquets contain aggregate counts and project metadata. Developer hours, actual AI usage without a recorded marker, and downstream release adoption are outside the present data.

See the [report and rebuild guide](README.md), [freeze rules](../../src/little_helper/freeze.py), [Git normalizer](../../src/little_helper/normalize/git.py), and [GitHub normalizer](../../src/little_helper/normalize/github.py).

## Public follow-up Parquets

| Table | Grain | What it measures |
|---|---|---|
| `project_selection` | Included census project | Frozen selection repository and basis, qualifying evidence channels, commit-history cutoff and count, earlier Debian dependency tier, and planned repository count |
| `git_contributor_month` | Project and month | Email-only and alias-matched newcomer counts, established people, newcomer commits, and 30-/60-day return counts and eligible denominators |
| `github_account_month` | Project and month | First PR opening, first recorded merge, and first issue by account; first/later PRs and their 30-day observed merge outcomes |
| `issue_outcome_month` | GitHub issue project and month | Recorded closures by closure month and reason, plus mature openings and closures within 30 days by opening month |
| `pr_issue_month` | Project, PR opening month, and account cohort | Covered PRs, archived descriptions, early captures, validated prior issue references, explicit closing intent, same-versus-different reporter evidence, and observed issue closures |
| `commit_issue_month` | Project and commit month | Eligible default-branch Git commits, validated references to prior GitHub issues, closing intent, and issue closes attributed to a commit |
| `patch_tenure_month`, `patch_directory_month` | Case-study project, month, and tenure, plus top directory in the latter | First-commit and established-commit path counts, size and composition. Directory touch counts can sum to more than the number of commits |
| `epoch_linux_comparison` | Calendar month | Epoch's snapshot alongside our Git email-only and alias-adjusted Linux series |
| `agent_file_adoption` | Project | First observed dated default-branch version of a supported agent instruction file outside vendored or dependency paths |
| `policy_events` | Reviewed policy event | Project, document, change description, edit SHA, integration SHA and date, and public source citation |
| `matched_policy_events`, `policy_event_controls` | Event, and event × matched project | Event classification, post-window size, and comparator memberships |
| `policy_case_month` | Reviewed event, outcome, and relative month | Direct observations for each case, including those with limited comparator coverage |
| `policy_event_month`, `policy_event_summary` | Matched event/outcome/month, and event kind/outcome/month | Treated and comparator changes, descriptive difference, coverage, and pooled distribution |
| `pr_shape_census_quarter` | Census cohort, author segment, PR opening quarter, and type | Counts and 50th/90th percentiles of description size, files changed, total diff and source-file lines |
| `pr_shape_project_quarter` | Project, PR opening quarter, and type | The same summaries for project-level known non-bot accounts |
| `pr_shape_comparison` | Census cohort, author segment, annual window, AI marker scope, and type | Equal-duration size and type comparisons through November 2026 |
| `pr_shape_project_year` | Established-cohort project and annual window | Exact project medians used for paired project comparisons |
| `pr_size_project_year_by_cohort` | Project, annual window start, and author cohort | PR counts and exact p50/p90 estimates for description size, changed files, total diff lines, and source-file diff lines |

Use `project` to join project metadata and `(project, month)` for the undifferentiated monthly series. Filter or aggregate `cohort`, `tenure`, and directory before joining their respective detailed tables to the base panel. The follow-up Git panes use name/email sensitivity estimates. The base panel's contributor counts use the same name and email matching.

`issue_outcome_month` includes issues opened from January 2016 through the freeze. The close date and reason come from the archived issue record, which can omit earlier closures of reopened issues. `issues_closed_30d` uses `issues_mature_30d` as its denominator. An absent project-month indicates unavailable coverage.

PR size columns include `body_chars`, `title_chars`, `files_changed`, `diff_added`, `diff_deleted`, `diff_churn`, `diff_net`, `source_added`, `source_deleted`, `source_churn`, and `source_net`, stored as percentiles and selected totals. `reconciled_source_diffs` supplies the source-file denominator. The `All types` rows are already pooled. Avoid summing them together with the individual type rows.

### Project selection

`project_selection` joins [frozen selection decisions](../../data/selection/census_candidates.csv) and the [collection plan](../../data/selection/census_order.csv). `selection_repo` is the public upstream repository identified during candidate selection. `repositories_in_collection_plan` counts repositories assigned for collection. `t1_channels` and `t2_channels` list the dominant and high evidence channels, respectively. For `basis = gate`, `main_gate_path` records whether the project qualified through dominance with corroboration or through breadth across channels. `default_branch_commits_before_cutoff` measures history before November 30, 2022 UTC. `pre_cutoff_debian_dependency_signal` records a dominant, high, or unrecorded qualifying dependency tier from the November 29, 2022 Debian snapshot. The earlier Debian tier supports sensitivity analyses. The broader selection rule also uses more recent evidence.

### Annual PR size by author cohort

`pr_size_project_year_by_cohort` contains PRs opened from December 2024 through November 2025 and December 2025 through November 2026. Use `window_start` and `window_end_exclusive` as UTC calendar boundaries. `first_pr` is a known non-bot GitHub account’s first observed PR in that project’s archived history. Later PRs from that account are in `returning`. Join to `projects.parquet` on `project` to select the established cohort.

`prs` counts eligible PRs. `prs_with_recorded_ai_marker` and `pr_snapshots_updated_after_freeze` count two attributes of those archived records. Each measure has an `_observed` denominator. Its `_p50` and `_p90` are null below 20 observed values and otherwise use linear interpolation. The `source_churn` denominator includes only PRs whose archived file totals reconcile with the PR diff total. `diff_churn` and `source_churn` count additions plus deletions. Compare rows directly at the project and author-cohort level for within-project changes.
