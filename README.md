# Mini HQ — Custom Python Workflow Orchestrator

A Windows desktop application that schedules, launches, and monitors a separate Python data-processing platform. Mini HQ combines a Tkinter interface with a background controller, subprocess isolation, SQLite execution history, and safeguards against overlapping producer runs.

**Historical custom workflow orchestrator.** This portfolio snapshot was prepared November 15, 2026 and is retained for engineering reference. The newer [DEN Fantasy Analytics](https://github.com/GarrettPetrucci/den-fantasy-analytics) portfolio documents the later Airflow-based orchestration approach; this repository remains a separate historical implementation.

## Engineering at a glance

- Python/Tkinter desktop UI with a single background controller and Windows local IPC.
- Calendar-based scheduling, explicit dependency admission, subprocess isolation, durable SQLite run history and concurrency safeguards.
- Monitoring, failure evidence and graceful shutdown that avoid presenting interrupted work as successful.

## Project overview

Mini HQ gave Den Fantasy Football Projects (FFP) a common place to request work, observe progress, and inspect previous runs. The office scene is a visual entry point into an Operations Board and Activity Center. The engineering focus is coordination across application boundaries: keeping the UI responsive, owning one background controller, serializing producer work, and preserving useful evidence after failures.

FFP owns extraction, football calculations, player identity validation, rankings, injury analysis, visualization generation, and publication. Mini HQ coordinates those operations; it does not implement the football transformations.

## Screenshots

![Mini HQ office interface](screenshots/office_view.png)

The real office interface provides the visual entry points to monitoring and operations. Artwork was AI-generated according to the owner; the captured Week 10 label and issue counts are historical UI state.

![Operations Board showing historical Week 8 requests](screenshots/operations_board.png)

The real Operations Board shows reporting-week selection, employee labels, recorded durations, manual controls, disabled website operations, and both completed and failed requests. Displayed controls and dates are captured UI state, not a current authorization or proof of every output's correctness.

![Activity Center with successful and failed real run history](screenshots/activity_center.png)

The real Activity Center shows run identifiers, operation numbers, request periods and terminal results, including failed runs. It shows no currently running operation at capture. These screenshots contain no visible private paths or credentials and were copied unchanged. The office screenshot and 30 active visual assets are now included under the owner’s provenance attestation; see [asset review](docs/asset_provenance.md) and [license scope](LICENSE_SCOPE.md).

## Features

- Tkinter office, Operations Board, Activity Center, run details and attention reporting.
- A background owner with an authenticated Windows named pipe, native tray and drain-on-exit behavior.
- Calendar-derived recurring operation policies plus independent demo/read-only interval schedules.
- Explicit operation selection, manual visual pipelines, and overlap checks across shared work.
- A worker pool separated from Tk rendering; one real producer lane.
- SQLite requests, events, settings, occurrence cursors, dependency links and inspection history.
- Concurrent stdout/stderr draining and retained subprocess timing/error evidence.

See the [operation inventory](docs/operations.md) for enabled source capabilities, inactive legacy entries and the special manual path for 3002. Registration does not imply that a job is currently running or automatically authorized.

## Architecture

```mermaid
flowchart LR
  UI["Tkinter office / Operations Board / Activity Center"] --> HOST["BackgroundHost: one owner + tray + named pipe"]
  HOST --> CTRL["Controller + DataAutomationMixin"]
  CLOCK["Calendar and occurrence policies"] --> CTRL
  REG["Operation registry + presentation catalog"] --> CTRL
  CTRL <--> DB[("SQLite metadata + JSONL events")]
  CTRL --> ADAPTER["OperationAdapter: worker + stream capture"]
  ADAPTER --> CHILD["operation_runner.py: child-owned lease"]
  CHILD --> FFP["Separate FFP main.run_operations"]
  FFP --> OUTPUT["FFP-owned data / reports / publication"]
  DB --> UI
```

[Architecture](docs/architecture.md) explains the current thin-launcher route and the retained dedicated verification adapters used by earlier accepted runs. The [module map](docs/module_map.md) names the actual classes and functions.

## Operation execution

A confirmed manual request or eligible authorized occurrence enters the existing controller. Admission checks period, configuration, overlap and ownership-related conditions. A worker launches the configured FFP interpreter with the local `operation_runner.py` script. That child holds an OS byte lease, checks producer writer state and calls FFP's selective interface. Mini HQ drains both output streams, records elapsed time and persists the terminal outcome.

Ordinary thin-launcher success means the child completed with exit code zero. Its result normally carries `execution_verified=False`. Earlier dedicated adapters authenticated request-bound completion receipts; those stronger historical results are labeled separately. See [execution lifecycle](docs/execution_lifecycle.md) and [retained evidence](docs/verified_results.md).

## Scheduling and dependencies

Implemented policies include weekly Tuesday 09:00 Eastern work, Wednesday/Saturday profile and injury windows, a rankings window, and a shared statistics dependency path. A persisted per-operation switch and global pause govern automatic admission. The safe interval scheduler only accepts demo/read-only modes. Manual visual requests select Full Pipeline or Visual Only, using explicit sequences and bounded data reuse. **Current runtime settings were not queried for this snapshot.** The latest saved November 15 record reported scheduling paused; this is historical evidence.

[Scheduling documentation](docs/scheduling.md) separates current code, retained historical policy and staged/uninstalled release claims.

## Reliability and safety

Single-instance ownership, authenticated local IPC, database uniqueness indexes, atomic occurrence consumption, a shared child lease, producer-owned writer locks and graceful draining address different concurrency boundaries. On interrupted execution, Mini HQ records uncertainty instead of inventing a successful outcome. Exit-code success and authenticated data publication remain distinct. These safeguards are preserved in the exported source.

## Tech stack

Python 3.11; Tkinter/ttk; Pillow 11.3.0; tzdata 2025.2; SQLite through Python's `sqlite3`; standard-library threads, futures, subprocesses, JSON and logging; Windows named pipes and native tray APIs through `ctypes`. The only pip requirements listed by the project are Pillow and tzdata. FFP has its own environment and dependencies.

## Running locally

**This is a source portfolio snapshot, not a standalone football platform.** The 30 active room/prop/animation assets are included and their renderer loading is checked in isolation without FFP. Full native GUI/background-host startup and end-to-end FFP execution are not certified. FFP and its private runtime data remain excluded. Do not point this snapshot at production merely to explore it.

For source review and offline tests on Windows with an existing Python 3.11 installation:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config/app.example.json config/app.json
.\.venv\Scripts\python.exe -I -B tools/validate_portfolio.py
```

Dependencies must be installed by the reader; no dependency downloads were performed during this freeze. The validation script uses only disposable local test state and blocks network and subprocess execution. It does not launch the GUI or scheduler host.

For a later compatible local runtime: configure `source_project` and `source_interpreter` in the ignored `config/app.json` for a compatible separate FFP checkout, and review its producer contracts/calendar before executing anything. The existing entrypoints are `launch.vbs`, `launch.ps1`, and `python -B -m mini_hq`; these launch the application host and were **not run** in this audit. The CLI `--inspect` can record inspection state and should not be used as a write-free test of the live runtime. This export supplies no production database, controller key or approvals.

## Testing

The reviewed command is `python -I -B tools/validate_portfolio.py`. It checks syntax, relative package imports, config/catalog consistency, Markdown links and export exclusions, then runs 17 existing isolated period and demo/history/concurrency tests. See [validation](docs/validation.md) for actual results and retained transcript. No full-suite pass or new producer acceptance is claimed. Some older tests expect 14 registry entries or a previous room size; tests that require a private producer environment cannot establish portable acceptance here. The release also checks all bundled image bytes and exercises room/prop/avatar/emote rendering without the private backend.

## Engineering lessons

Process success is useful but weaker than output authentication. An in-process admission lock does not replace a child-owned OS lease. A reporting week must remain separate from the completed game week. Persistent attempts and conservative restart behavior matter when replay could publish twice. A rich desktop interface also creates maintenance work beyond orchestration itself. [Engineering decisions](docs/engineering_decisions.md) ties these lessons to source and evidence.

## Why migrate to Airflow

The next planned step is to move scheduling, dependency execution, retry coordination, monitoring and workflow history into Airflow while keeping FFP's Python operations and publication rules. The motivation is to focus future work on data engineering and a shared orchestration platform. No Airflow installation, DAG, cutover or retirement is included here. [Migration plan](docs/airflow_migration.md) records the unresolved contracts and parity requirements.

## Project status and distribution

Completed historical custom orchestrator; Airflow migration planned. Three real screenshots and 30 active asset files are included. Original software is [MIT-licensed](LICENSE); images have a separate [license boundary](LICENSE_SCOPE.md), based on the owner’s AI-generation attestation. Dependencies retain their own [licenses](THIRD_PARTY_NOTICES.md). A clean initial local commit and snapshot tag are prepared; public GitHub publication requires separate approval. See [release review](docs/release_review.md) and [publication steps](docs/publication.md).
