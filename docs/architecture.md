# Architecture inventory

Inspected November 15, 2026 from the current files, not from a Git revision. The project has no `.git` metadata. This source snapshot can differ from staged release reports or the code last loaded by an owner; no owner process was probed or started.

## Components and relationships

| Component | Actual source and responsibility |
| --- | --- |
| Entry | `mini_hq/__main__.py:main`, `InstanceLock`; `launch.ps1` and `launch.vbs` use the project virtual environment |
| Office | `gui.py:Application`, `scene.py:RoomRenderer`, `npc.py:Employee`; Pillow artwork/geometry and Tk event callbacks |
| Board and activity | `operations_ui.py`, `activity_ui.py`; background-reader snapshots and explicit details navigation |
| View models | `monitoring.py`, `board_presenter.py`, `board_runtime.py`, `board_visuals.py`; period-scoped history, duration and output projections |
| Registry | `config.py:load_operations`, `config/operations.json`; 16 execution entries; `department_catalog.py` maps 17 presentation entries including 3002 |
| Controller | `controller.py:Controller` plus `data_controller.py:DataAutomationMixin`; admission, worker futures, schedule ticks, persistence and drain |
| Current execution | `subprocess_adapter.py:OperationAdapter` runs `operation_runner.py`; one FFP interpreter child, two drained streams and a shared OS byte lease |
| Period/policy | `periods.py`, `data_policy.py`, `rankings_window.py`; producer report calendar and deadline-aware occurrences |
| State | `store.py:Store`; one synchronized SQLite connection, WAL, JSONL event files, uniqueness indexes and restart handling |
| Owner lifecycle | `background.py:BackgroundHost`, `owner.py:OwnerIdentity`, `readiness.py`, `tray.py`, `startup.py`; authenticated Windows pipe, native tray and explicit startup management |
| Dedicated historical adapters | `weekly.py`, `weekly_bridge.py`, `profiles.py`, `profiles_bridge.py`, `data_runs.py`, `data_bridge.py`; request-bound output authentication retained in source |
| Inspection/plans | `adapters.py:InspectionAdapter` invokes `readonly_probe.py`; `ProductionAdapter.execute` is deliberately non-executable; `operation_probe.py` checks saved outputs |
| Scoped acceptance | `acceptance.py`, `acceptance_client.py`; explicit owner/session-bound acceptance support retained, never invoked for this snapshot |
| Shared statistics | `statistics_bridge.py` transports contract checks and verifies a producer envelope; FFP implements the statistical work |

The detailed [module map](module_map.md) lists all 40 application Python files and their source symbols. `config/workflows.json` groups operations into six workflow definitions. Workflow-level `production_enabled` remains false; native operation execution uses a separate registry/admission path. A false workflow production flag does not prove that every operation is disabled.

## Current and historical boundaries

The current controller constructs `OperationAdapter`. Its normal real-request route is `_submit_operation` → `_advance_operation` → `launcher.execute`. The stronger dedicated Weekly/Profile/Data adapters remain in the tree and explain earlier authenticated results; they must not be described as the active path for every current operation. `ProductionAdapter` is a retained planning interface, not the subprocess launcher.

Some source comments and older README statements still describe an earlier lock state or automatic visual expansion. Executable branches take precedence: current ordinary FFP calls explicitly pass `include_visual_followups=False`, and `operation_scheduling_tick` has no automatic 2004→2005 loop. The examined FFP `main.py:run_operations` supports this selective flag and the explicit 3004 ON_DEMAND route. That external source was inspected only; it is not redistributed.

There are no observed external queues, web services, Airflow components or cloud orchestration services in this architecture. SQLite stores coordination metadata, not the underlying football data warehouse.

## Persistence and observability

`Store.__init__` creates/migrates metadata, backs up older schema versions and enables WAL. It defines 13 tables: `background_settings`, `attention`, `reconciliation`, `workflows`, `runs`, `events`, `schedules`, `schedule_slots`, `inspections`, `run_dependencies`, `operations`, `operation_schedules`, `operation_inspections`. These names are derived from code, not a new connection to production SQLite.

Runs retain mode, parameters, operation identity, trigger, queued/started/ended times, progress kind, verification state, result/error and parent/dependency identifiers. Events also append JSONL records. The adapter opens stdout/stderr destinations before spawn, drains concurrently, waits even after progress callbacks fail, and records stream-persistence errors. `background_errors.log` captures startup failures. All runtime records, keys and logs are excluded from the public tree.

## Verification scope

Source structure and the selected offline tests are newly checked. Real historical executions are supported by retained logs and prior acceptance receipts, described in [verified results](verified_results.md). The office, schedule configuration and log-detail windows were not opened in this audit. Screenshots are saved captures, not current host verification. The final release includes 30 active assets under the owner’s AI-generation attestation. Isolated renderer loading does not establish full GUI/background-host portability or FFP acceptance.
