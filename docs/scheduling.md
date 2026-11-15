# Scheduling and dependencies

`Controller._loop` ticks dispatch and scheduling on a background thread; the Tk UI renders snapshots independently. Production occurrences are computed by `data_policy.py` from the producer report calendar. The older `scheduling.py` policy table and dedicated adapter support remain in source; they must not be substituted for the current `DataAutomationMixin.operation_scheduling_tick` route.

| Current source policy | Implemented timing or condition |
| --- | --- |
| 2001 Weekly Performance | Tuesday 09:00 America/New_York; enumerates distinct eligible reporting weeks from 2 through current week |
| 2002 Player Profiles | Wednesday/Saturday 09:00, same-day cutoff 23:59:00; season-wide producer semantics |
| 2003 Rankings | Tuesday 14:30–18:30; Wednesday catch-up starts 09:00, with later same-week bounds at original UTC slot +72h; `rankings_window.py`/FFP impose additional source/event boundaries |
| 2004 Injury intake | Wednesday/Saturday 20:30–23:30 with explicit WEDNESDAY/SATURDAY phase |
| 2005 Injury stories | No independent automatic submission loop in current scheduler; explicit manual dependency requires latest successful matching 2004 within six hours |
| 2006/2007 Statistics | Source contains a single shared switch and catch-up dependency after successful real 2001 carrying producer input references; retry spacing 15 minutes. Latest retained November 10 release record says coordinated installation not performed and automatic switch off. Source presence alone does not establish production installation or activation. |
| 3001–3004 visuals | Explicit manual Full Pipeline/Visual Only; no independent clock schedule in current route |
| 1001/1002 website | Registered, production-disabled, no current thin-launcher dispatch |

These are source capabilities and saved release observations. No live settings, scheduling tables, producer readiness or current host were queried. A configured capability is not a persisted execution grant. `data_policy.authorized` combines supported identity, registry production flag and a literal true setting. Global pause/drain blocks automatic scheduling. The latest saved November 15 installation-hold record reports paused scheduling and empty pending runs; its original observation is not a promise about future state.

```mermaid
flowchart TD
  CAL["FFP reporting calendar + aware Eastern clock"] --> OCC["Eligible distinct occurrences / deadlines"]
  OCC --> GATE["Registry + persisted switch + pause/drain checks"]
  GATE --> USED["Consumed history/cursors? No automatic replay"]
  USED --> STORE["Atomic enqueue + occurrence identity"]
  STORE --> LANE["Existing single producer lane"]
  MAN["Manual visual choice"] --> PLAN["Explicit prerequisites or visual only"]
  PLAN --> REUSE["Matching input identities + age checks + user choice"]
  REUSE --> LANE
  LANE --> FFP["FFP owns validation, locks and publication"]
```

## Explicit visual sequences

`operation_runner.VISUAL_FULL` defines:

| Visual | Full Pipeline order |
| --- | --- |
| 3001 | 2001 → 2003 → 3001 |
| 3002 | 2001 → 2003 → 2004 → 3002 |
| 3003 | 2001 → 2003 → 2004 → 2005 → 3003 |
| 3004 | 2003 → 2004 → 2005 → 3004 |

Visual Only selects only the requested visual. 3002 has no ordinary execution-registry entry; `manual_visual_operation` supplies a narrowly scoped manual visual sentinel. Generic `submit`/inspection/demo/scheduling reject its pending aliases. Thus its catalog-pending state does not mean no manual implementation exists, and a screenshot showing 3002 history does not prove a recurring 3002 job.

Full pipelines normally use `full_pipeline` and `reusable`: matching successful number/season/week/phase, identical producer input references, age under 12 hours; intake must also be the latest attempt and at most six hours old. Existing user Yes/No refresh choices are rechecked after the dialog. Failed/expired/incompatible evidence does not establish reuse. For 3004 ON_DEMAND the current source delegates the entire request to FFP's `on_demand_mode`, bypassing HQ reuse-history decisions; the November 9 record describes staging, not verified production acceptance of this branch.

The separate interval scheduler stores per-workflow/operation configurations and consumes UTC slots, accepts only demo/read-only schedule modes, summarizes missed slots without replay and uses Eastern weekdays. Its demo dependency graph is validated for cycles and demonstrates dependency waiting/failure propagation. It is not evidence of a generic production DAG engine with arbitrary retries.

Reporting week W and completed game week W−1 are explicit concepts in `periods.py`. Week 1 has no completed regular-season week; Week 19 is outside the reviewed automatic contract. Missing season calendars block automatic resolution. FFP owns producer source availability and football semantics.
