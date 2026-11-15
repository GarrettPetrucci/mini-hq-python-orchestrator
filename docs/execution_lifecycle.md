# Operation execution lifecycle

Current route: `Controller.submit(..., mode='real')` delegates to `DataAutomationMixin._submit_operation`; visual requests use `submit_visual`. Automatic admission additionally requires `data_policy.authorized` and respects global pause. Manual requests require explicit confirmation and may run while automatic scheduling is paused. Draining closes both admission routes.

```mermaid
flowchart TD
  T["Confirmed manual request or eligible occurrence"] --> A["Validate operation / period / authorization / overlaps"]
  A --> Q["Store.enqueue_operation: atomic occurrence + queued run"]
  Q --> C["Controller capacity: one real producer lane"]
  C --> X["Worker starts configured FFP interpreter"]
  X --> L["Child acquires shared OS byte lease"]
  L --> W["Producer writer/publication safety checks"]
  W --> F["FFP selective run_operations"]
  F --> O["Drain stdout + stderr; capture steps and elapsed time"]
  O --> B{"Outcome"}
  B -->|"exit 75"| RETRY["Queue: writer busy"]
  RETRY --> C
  B -->|"exit zero and streams persisted"| S["SUCCESS / process_exit"]
  B -->|"exception or nonzero exit"| E["FAILED with error evidence"]
  S --> HIST["SQLite result + events + Activity Center"]
  E --> HIST
```

Admission under `dispatch_lock` validates operation/manual support, required period/phase, enabled department, conflicting pending work and retained non-replayable contexts. `Store.enqueue_operation` consumes the occurrence and inserts the run in one transaction. Unique active-operation and active-department indexes complement the controller's deduplication. These are different boundaries from the child lease.

`OperationAdapter.execute` calls the configured producer interpreter with `-I -B -u -X utf8`, the absolute local runner path, project, operation number, period and lease. It uses the FFP directory as working directory, no shell and a closed stdin. A worker handles stream capture; the Tk event loop remains separate. A child-owned `weekly_producer.lease` survives parent-side observation and lasts until execution exits. Existing producer writer markers and incomplete-publication artifacts can block dispatch. FFP retains its own locking and publication validation.

Ordinary completion records `execution_state='completed'`, `exit_code=0` and `verification_state='process_exit'`. It does **not** independently authenticate every output. Statistics requests additionally require `statistics_bridge.verified_envelope`; successful statistics results use `verification_state='verified'`. The retained dedicated adapters use request/period/context-bound receipts with separate authentication and can recognize a committed publication despite a later producer error. These are not interchangeable success definitions.

`OperationAdapter` recognizes exit 75 as writer contention and returns the existing run to QUEUED. This is not a general retry of a failed publisher. Other nonzero exits or stream-persistence errors become failures. Restart recovery retains unstarted queued subprocess work for reevaluation and records started/interrupted work as failed with unknown producer outcome. It does not certify the child died or blindly replay its publication. Inspect writer ownership before any later conflicting request.

The log/receipt interface provides diagnostics, not permission. `readiness.py` can authenticate pipe peer, process identity, held owner lock and loaded/disk release; `acceptance.py` contains scoped historical acceptance machinery. No IPC, readiness probe, owner restart, producer or runtime recovery was performed for the freeze.
