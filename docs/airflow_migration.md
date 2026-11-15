# Airflow migration — planned only

Mini HQ is a completed historical custom orchestrator. The planned successor is Apache Airflow for scheduling, pipeline dependencies, retry coordination, monitoring and workflow history. FFP retains football extraction, transformations, identities, verification and publication. No Airflow installation, DAG or cutover exists in this portfolio snapshot. No dbt work is included.

```mermaid
flowchart LR
  subgraph HIST["Historical implemented system"]
    HQ["Mini HQ: UI / schedules / history"] --> OLD["Existing FFP Python operations"]
  end
  subgraph FUT["Planned only: not implemented or accepted"]
    AIR["Apache Airflow: schedules / dependencies / monitoring"] --> NEW["Compatible FFP Python operations"]
  end
```

## Contracts to settle before implementation

1. Inventory required 2001–2007 and 3001–3004 paths using [operations](operations.md) and [scheduling](scheduling.md); confirm which website/inactive operations should remain out of scope.
2. Confirm the installed FFP `main.run_operations` signature, selective flag, producer-owned ON_DEMAND path and shared statistics behavior. A default menu invocation can expand visual follow-ups; preserve explicit selection.
3. Reconfirm required schedules, Eastern/DST behavior, season calendar, reporting-versus-completed weeks, deadline windows, bounded catch-up and historical consumed occurrences against the approved current runtime.
4. Decide whether the orchestrator will run in WSL2 or Docker/Linux, and how it will execute Windows-dependent FFP entrypoints or reach a compatible worker. This is an unresolved deployment question, not a tested recommendation. Inventory drive paths, `pythonw.exe`, native leases, named pipes and exact separate Python environments.
5. Define shared-source generation and reuse semantics for 2006/2007 and visual prerequisites. Keep source identity, profile/master mapping compatibility and publication contracts inside FFP.
6. Classify failures before enabling retries: no-writer contention/deferment versus an admitted writer, post-commit error, verification failure and interrupted unknown outcome. Do not blindly replay a successful/uncertain publication.
7. Preserve producer writer exclusion, publication journals, evidence binding and output authentication. Airflow task success alone must not replace those contracts.
8. Plan mutual exclusion so Mini HQ and Airflow cannot both submit the same occurrence. Cutover needs explicit ownership transfer and approved shutdown of the old automatic path, not two active schedulers sharing a timestamp.

## Migration acceptance before retirement

Start with offline contracts and fixtures. With separate authorization, demonstrate each required real workflow, prerequisites, artifact verification, failure/recovery behavior, schedule/deadline/DST parity, deduplication, restart handling and history/monitoring coverage. Compare to retained accepted Mini HQ runs without claiming an old result validates a new orchestrator. Define rollback and evidence retention, then obtain explicit cutover/retirement approval. Mini HQ must remain preserved until parity is verified; this freeze does not disable it.
