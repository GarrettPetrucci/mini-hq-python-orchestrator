# Source module map

Generated from Python AST on November 15, 2026. Line numbers identify the preserved source, not a Git commit.

| Module | Classes / top-level functions |
| --- | --- |
| [mini_hq/__init__.py](../mini_hq/__init__.py) | Package metadata |
| [mini_hq/__main__.py](../mini_hq/__main__.py) | InstanceLock (L12); main (L40) |
| [mini_hq/acceptance.py](../mini_hq/acceptance.py) | _Permit (L16); ManualAcceptance (L23); owner_binding (L12) |
| [mini_hq/acceptance_client.py](../mini_hq/acceptance_client.py) | ManualAcceptanceSession (L15) |
| [mini_hq/activity_ui.py](../mini_hq/activity_ui.py) | PresentationReader (L14); RunDetailPanel (L108); ActivityCenter (L228); detail_sections (L54); activity_table_row (L211) |
| [mini_hq/adapters.py](../mini_hq/adapters.py) | InspectionError (L10); InspectionAdapter (L16); ProductionAdapter (L76) |
| [mini_hq/background.py](../mini_hq/background.py) | BackgroundHost (L36); address (L19); request (L24) |
| [mini_hq/board_presenter.py](../mini_hq/board_presenter.py) | SectionCards (L157); board_timestamp (L19); board_context_label (L32); production_table_fields (L36); board_calendar_week (L75); board_sections (L87) |
| [mini_hq/board_runtime.py](../mini_hq/board_runtime.py) | RuntimeHistoryCache (L114); object_value (L12); timestamp (L20); seconds_value (L27); duration_label (L31); execution_duration (L38); runtime_cells (L106) |
| [mini_hq/board_visuals.py](../mini_hq/board_visuals.py) | visual_timestamp (L21); recorded_steps (L34); pipeline_activity (L72); step_runtime (L92); project_pipeline_data (L104); visual_records (L145); visual_view (L193); project_visuals (L238); selected_visual (L276); output_folder (L305) |
| [mini_hq/config.py](../mini_hq/config.py) | load_config (L7); load_operations (L29); operation_period (L49); save_app (L61); validate_period (L68) |
| [mini_hq/controller.py](../mini_hq/controller.py) | Controller (L18) |
| [mini_hq/data_bridge.py](../mini_hq/data_bridge.py) | run (L5); main (L15) |
| [mini_hq/data_controller.py](../mini_hq/data_controller.py) | DataAutomationMixin (L12) |
| [mini_hq/data_policy.py](../mini_hq/data_policy.py) | setting (L27); authorized (L32); slot_key (L37); occurrences (L41); legacy_consumed (L83); presentation (L109) |
| [mini_hq/data_runs.py](../mini_hq/data_runs.py) | DataAdapter (L20); verified_receipt (L6) |
| [mini_hq/department_catalog.py](../mini_hq/department_catalog.py) | Entry (L40); validate_catalog (L56); catalog (L89); entry_for (L101); display_number (L106); reject_pending (L111); board_operations (L116); manual_visual_operation (L132) |
| [mini_hq/diagnostics.py](../mini_hq/diagnostics.py) | redact (L9); _trace_context (L24); compact_output (L41); read_log (L50); process_evidence (L76); reports (L126) |
| [mini_hq/gui.py](../mini_hq/gui.py) | Application (L26); status_rows (L22) |
| [mini_hq/monitoring.py](../mini_hq/monitoring.py) | parse_time (L17); progress_percent (L25); object_value (L37); assigned_employee (L48); verified_execution (L56); execution_label (L64); elapsed_seconds (L81); duration_label (L96); display_time (L100); run_presentation (L105); scheduler_presentation (L154); completed_execution (L195); period_label (L203); issue_projection (L217); operation_summary (L272); activity_snapshot (L288); run_details (L312); department_rows (L330); legacy_dashboard_data (L341); progress_label (L368); evidence_for (L375); next_schedule (L402); freshness (L426); dependency_status (L447); operation_rows (L472); operation_history (L535); operations_board_snapshot (L553); tv_model (L715); tv_from_snapshot (L719) |
| [mini_hq/npc.py](../mini_hq/npc.py) | Wanderer (L11); Employee (L83); AnimatedSprite (L157); EmoteSprite (L194) |
| [mini_hq/operation_probe.py](../mini_hq/operation_probe.py) | inspect_operation (L14) |
| [mini_hq/operation_runner.py](../mini_hq/operation_runner.py) | StepOutput (L32); WriterBusy (L236); utcnow (L28); producer_references (L62); reusable (L97); refresh_again (L112); full_pipeline (L140); manual_visual_plan (L226); execution_numbers (L232); producer_lease (L241); publication_state (L259); writer_state (L275); dispatch (L285); main (L354) |
| [mini_hq/operations_ui.py](../mini_hq/operations_ui.py) | OperationsBoard (L16); VisualRunChoice (L327); InjuryPhase (L360); OperationDetails (L374); default_manual_injury_phase (L318) |
| [mini_hq/owner.py](../mini_hq/owner.py) | OwnerIdentity (L120); digest (L16); release_sources (L20); release_id (L25); _code_hash (L29); loaded_code (L46); process_identity (L87); pipe_server_pid (L111) |
| [mini_hq/periods.py](../mini_hq/periods.py) | calendar_for (L10); season_start (L14); weekly_slot (L24); resolve (L29); next_tuesday (L67); update_display_period (L76) |
| [mini_hq/profiles.py](../mini_hq/profiles.py) | ProfileAdapter (L40); authorized (L17); request_id (L24); verified_receipt (L31) |
| [mini_hq/profiles_bridge.py](../mini_hq/profiles_bridge.py) | clean_writer (L8); run (L19); main (L49) |
| [mini_hq/rankings_window.py](../mini_hq/rankings_window.py) | read (L13); sha (L14); aware (L15); contained (L19); week_start (L23); authority (L28); candidate (L74); require_window (L93) |
| [mini_hq/readiness.py](../mini_hq/readiness.py) | validate (L12); probe (L32) |
| [mini_hq/readonly_probe.py](../mini_hq/readonly_probe.py) | read_only_guard (L14); inspect (L26) |
| [mini_hq/scene.py](../mini_hq/scene.py) | Fit (L8); RoomRenderer (L60); fit_image (L17); tv_box (L25); configured_box (L29); tv_hit (L35); hotspot_hit (L39); tv_lines (L45) |
| [mini_hq/scheduling.py](../mini_hq/scheduling.py) | daily_slot (L24); evaluate (L35); reconcile (L52); weekly_plan (L63) |
| [mini_hq/startup.py](../mini_hq/startup.py) | StartupManager (L10) |
| [mini_hq/statistics_bridge.py](../mini_hq/statistics_bridge.py) | authenticate (L8); inspect_saved (L17); verified_envelope (L29) |
| [mini_hq/store.py](../mini_hq/store.py) | Store (L16); utcnow (L12) |
| [mini_hq/subprocess_adapter.py](../mini_hq/subprocess_adapter.py) | OperationAdapter (L14) |
| [mini_hq/tray.py](../mini_hq/tray.py) | Tray (L11) |
| [mini_hq/weekly.py](../mini_hq/weekly.py) | WeeklyAdapter (L21); automation_enabled (L17) |
| [mini_hq/weekly_bridge.py](../mini_hq/weekly_bridge.py) | SourceUnavailable (L20); retry_safe_failure (L24); emit (L36); no_pending_writes (L40); source_availability (L51); publication (L85); verify_completion (L92); run (L128); main (L184) |

The private inventory additionally covers 23 test/helper files and 16 tools. All 40 application modules and all 23 tests/helpers are preserved byte-for-byte. Original tools, runtime artifacts, source snapshots and 397 unnecessary/intermediate asset files are excluded. Thirty active visual assets are included under the owner’s attestation; see the source-accounting and asset manifests.
