# Operation registry and FFP integration inventory

`department_catalog.py:CONTRACT` maps stable presentation numbers to registry identities and legacy options. `config/operations.json` contains 16 execution entries; the presentation catalog has 17 including 3002. The original README’s “14” count is historical.

| Number | Catalog label | HQ ID / legacy option | Registry production capability | Actual route / limitation |
| --- | --- | --- | --- | --- |
| 1001 | Build / Refresh Static Website | `build_legacy_website` / 13 | false | Registered website plan/inspection; production disabled, no current thin-launcher dispatch |
| 1002 | Update Den Fantasy Website | `sync_den_website` / 14 | false | Registered website plan/inspection; production disabled, no current thin-launcher dispatch |
| 2001 | Refresh Completed Weekly Data | `refresh_weekly_data` / 1 | true | Current OperationAdapter → child → FFP main.run_operations; automatic admission requires persisted grant |
| 2002 | Refresh Player Profiles | `refresh_player_profiles` / 2 | true | Current OperationAdapter → child → FFP main.run_operations; automatic admission requires persisted grant |
| 2003 | Refresh Consensus Rankings | `refresh_rankings_sources` / 11 | true | Current OperationAdapter → child → FFP main.run_operations; automatic admission requires persisted grant |
| 2004 | Refresh Injury Data | `refresh_injury_data` / 3 | true | Current OperationAdapter → child → FFP main.run_operations; automatic admission requires persisted grant |
| 2005 | Prepare Injury Stories | `prepare_injury_stories` / 4 | true | Current OperationAdapter → child → FFP main.run_operations; automatic admission requires persisted grant |
| 2006 | Player Usage (shared 2006/2007 refresh) | `refresh_player_usage` / native or manual-only | true | Shared FFP statistics route; one refresh group. Source capability present; latest retained installation/activation not verified |
| 2007 | Defense vs. Position (shared 2006/2007 refresh) | `refresh_defense_vs_position` / native or manual-only | true | Shared FFP statistics route; one refresh group. Source capability present; latest retained installation/activation not verified |
| 3001 | Build & Open Consensus Rankings | `build_consensus_rankings` / 12 | false | Explicit manual visual request; no independent automatic clock schedule |
| 3002 | Generate Weekly Fantasy Charts | `catalog:3002` / native or manual-only | No registry entry | Catalog-only/pending for generic submit; explicit manual visual sentinel supports Full Pipeline / Visual Only |
| 3003 | Create AFC West Injury Visuals | `render_afc_west_injuries` / 5 | false | Explicit manual visual request; no independent automatic clock schedule |
| 3004 | Create All-Team Injury Report | `render_all_team_injuries` / 6 | false | Explicit manual visual request; no independent automatic clock schedule |
| 10001 | Build Best PPR Weekly Team | `build_best_team` / 7 | false | Inactive legacy entry; no current thin-launcher dispatch |
| 10002 | Create Best PPR Team Visual | `render_best_team` / 8 | false | Inactive legacy entry; no current thin-launcher dispatch |
| 10003 | Calculate Team Target Share | `calculate_target_share` / 9 | false | Inactive legacy entry; no current thin-launcher dispatch |
| 10004 | Create Target Share Visuals | `render_target_share` / 10 | false | Inactive legacy entry; no current thin-launcher dispatch |

FFP names 2001 Weekly Performance, 2002 Player Profiles, 2003 Consensus Rankings, 2004 Official Injury Data, 2005 Injury Beneficiary Intelligence / Prepare Injury Stories, 2006 Player Usage and 2007 Defense vs Position describe producer responsibilities; HQ labels can be shorter. Catalog employee labels are presentation metadata, not evidence of separate worker processes or additional animated employees.

1001 builds the legacy static website and 1002 updates the separate Den website in the FFP menu. Those external menu paths do not establish a current enabled Mini HQ publisher. No website execution was attempted.

The examined FFP `main.py` defines `run_operations` and `_run_processes`, translates stable IDs through its operation registry, and supports `include_visual_followups=False`, `statistics_mode` and `on_demand_mode`. HQ passes stable operation numbers and explicit period/phase choices. FFP implements calculations, source-generation behavior, lock/publication rules and output verification. Its source is external and excluded from this export.

All JSON registry definitions and dependencies are retained in the five exported configuration files. Their flags are source capability metadata, not a readback of active runtime schedules. See [scheduling](scheduling.md) for actual dependency paths and [verified results](verified_results.md) for historical acceptance limits.
