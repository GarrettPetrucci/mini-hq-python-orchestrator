# Verified functionality and retained execution evidence

This is a retrospective summary prepared November 15, 2026 from current source, six retained JSONL logs, real saved screenshots and existing acceptance records. No new football operation, producer authentication, database query or publication was executed. Public [field-level evidence](../evidence/historical_execution_summary.json) retains exact terminal event timestamps and hashes of private source logs.

| Operation / run | Historical date (Eastern) | Actual retained outcome | Recorded elapsed time | Strength and limitation |
| --- | --- | --- | --- | --- |
| 2001 / #4 | October 23, 2026, about 02:18 | SUCCESS, execution_verified=true, verification_state=verified | 32.513306 s total; 31.787407 s child | Reporting Week 7 / completed game Week 6. Existing October 23 acceptance record links committed journal, publication/source checks and protected prior weeks. No new reauthentication in this audit. |
| 2002 / #7 | October 28, 2026, 14:54–15:00 | SUCCESS, execution_verified=true, authenticated receipt | 356.500195 s total | Season 2026 profile refresh. Prior activation record documents independent post-exit receipt authentication and 847 players; that count is historical report evidence, not a fresh data query. |
| 2005 / #12 | October 28, 2026, about 20:30 | FAILED, review_required, execution_verified=false | 114.046255 s total | Demonstrates conservative failure representation, not successful publication. |
| 3001 / #54 | November 4, 2026, about 00:11–00:13 | SUCCESS, exit 0, execution_verified=false | 165.922 s child | Launch/monitor/process completion evidence. No independent dashboard data verification claimed. |
| 3004 / #73 | November 7, 2026, about 16:08–16:12 | SUCCESS, exit 0, execution_verified=false | 231.328 s child | Launch/monitor/process completion evidence. The Activity screenshot labels reporting Week 9 / Saturday; the selected log result lacks that period, so it is not invented in the JSON extract. |
| 2001 / #74 | November 11, 2026, about 16:34–16:35 | FAILED, exit 1, execution_verified=false | 50.328 s child | Captured failed producer step for season 2026 / reporting Week 10. Does not invalidate the earlier accepted run or establish current readiness. |

The first-running and terminal event timestamps may differ by milliseconds from database transition or child start/end times. The evidence JSON labels those clock sources; no synthetic exact start/end is substituted. Source log hashes and whitelisted extracts are retained; raw private logs are not public. Original private records examined include `2026-10-23_option1_production_acceptance.md`, `2026-10-28_player_profiles_activation.md`, the November 3 unified-execution record and the November 15 installation-hold record. Their original linked runtime receipts remain in the working project rather than being redistributed.

## Capability classification

| Classification | Evidence and scope |
| --- | --- |
| Implemented and newly checked offline | Python syntax, local relative import structure, config/catalog identities, Markdown paths, 17 selected existing period/demo/history/concurrency cases in isolated state; actual outcomes in [validation](validation.md) |
| Implemented with historical real evidence | 2001/#4 and 2002/#7 authenticated completion; 3001/#54 and 3004/#73 mechanical process completion; actual failed #12/#74 |
| Implemented but insufficiently verified for this release | Full native GUI/background-host acceptance; all current FFP paths end to end; shared statistics production activation; current ON_DEMAND behavior; current host readiness and schedule settings |
| Historical/retained components | Dedicated Weekly/Profile/Data receipt adapters and scoped acceptance code; earlier policy tables and inactive legacy operations; source presence does not prove current use |
| Planned | Airflow successor and eventual verified retirement/cutover |
| Discussed but not evidenced as implemented here | Airflow DAGs, dbt, distributed workers/queues, cloud orchestration; multiple active independent office employees (current config/renderer uses one Small Abby avatar) |

The screenshots show real interface history, including failures, unavailable website entries and automatic-off statistics. They do not show a schedule editor, raw logs or output verification receipts. No claim is made that every operation was verified together or that the exported source can autonomously reproduce all private data products.
