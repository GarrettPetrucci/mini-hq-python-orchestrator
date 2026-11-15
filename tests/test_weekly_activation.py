"""Offline activation gates. All execution and source availability use fixtures."""
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

from mini_hq.background import BackgroundHost
from mini_hq.config import load_operations
from mini_hq.controller import Controller
from mini_hq.monitoring import operation_rows
from mini_hq.scheduling import weekly_plan
from mini_hq.store import Store
from mini_hq.weekly import OPTION, automation_enabled
from mini_hq.weekly_bridge import run, SourceUnavailable
import test_weekly as fixtures

NOW=fixtures.NOW


class ActivationTests(unittest.TestCase):
    def setUp(self):
        fixtures.WeeklyFixture.setUp(self)
        original=self.controller.weekly.period
        clock=patch.object(self.controller.weekly,'period',side_effect=lambda params,**kw:original(params,now=NOW,**kw))
        clock.start();self.addCleanup(clock.stop)

    tearDown = fixtures.WeeklyFixture.tearDown
    finish = fixtures.WeeklyFixture.finish
    submit = fixtures.WeeklyFixture.submit

    def reconcile(self, evidence, now=NOW):
        done=Future();done.set_result(evidence)
        self.controller.weekly_reconcile_future=done
        self.controller.weekly_scheduling_tick(now)

    def periods(self, now=NOW):
        return weekly_plan(self.app,now)['periods']

    def evidence(self, period, **extra):
        return dict(verified=True,authenticated_saved_output=True,event_week=period['completed_game_week'],
                    execution_verified=False,publications=[dict(authenticated=True,published_at='2026-10-23T06:18:49.590291+00:00')],**extra)

    def test_freshness_uses_publication_clock_and_preserves_execution_history(self):
        self.params.update(week=7)
        success=self.finish(dict(execution_verified=True,execution_state='completed'))
        self.reconcile([(self.periods()[1],self.evidence(self.periods()[1]))])
        row=operation_rows(self.store,load_operations(),self.params,'real',NOW)[0]
        self.assertIn('Completed game Week 6:',row['freshness'])
        self.assertIn('103.7h old',row['freshness'])
        self.assertEqual(row['last_verified_execution'],success['ended_at'])
        failure=self.finish(dict(execution_verified=False,execution_state='failed',error='fixture hold'))
        row=operation_rows(self.store,load_operations(),self.params,'real',NOW)[0]
        self.assertEqual(row['last_attempt'],failure['created_at'])
        self.assertEqual(row['last_verified_execution'],success['ended_at'])
        self.assertIn('Completed game Week 6',row['freshness'])
        self.assertEqual(row['period']['event_week'],6)

    def test_publication_alone_never_creates_execution_success_and_other_period_unknown(self):
        p=self.periods()[1];self.reconcile([(p,self.evidence(p))])
        row=operation_rows(self.store,load_operations(),dict(season=2026,week=7),'real',NOW)[0]
        self.assertEqual(row['last_verified_execution'],'Unknown')
        self.assertEqual(row['status'],'IDLE')
        self.assertNotEqual(row['freshness'],'Unknown')
        self.assertEqual(operation_rows(self.store,load_operations(),dict(season=2026,week=8),'real',NOW)[0]['freshness'],'Unknown')
        self.reconcile([(p,dict(error='hash mismatch',verified=False))])
        self.assertEqual(operation_rows(self.store,load_operations(),dict(season=2026,week=7),'real',NOW)[0]['freshness'],'Unknown')

    def test_demo_and_inspection_success_never_become_production_execution(self):
        for mode in ('demo','read_only'):
            job=self.controller.submit(OPTION,mode,dict(season=2026,week=7))
            self.store.transition(job,'SUCCESS','fixture inspection',result=dict(verified=True,execution_verified=True))
        p=self.periods()[1];self.reconcile([(p,self.evidence(p))])
        row=operation_rows(self.store,load_operations(),dict(season=2026,week=7),'real',NOW)[0]
        self.assertEqual(row['last_verified_execution'],'Unknown')

    def test_persisted_activation_restart_and_other_production_stays_locked(self):
        self.assertFalse(automation_enabled(self.store))
        self.assertTrue(self.controller.set_weekly_automation(True)['enabled'])
        self.store.close();self.store=Store(self.root/'state',self.workflows)
        self.controller=Controller(self.store,self.app,self.workflows,preserve_pending=True)
        self.assertTrue(self.controller.weekly_automation_status()['enabled'])
        for op in load_operations()[1:]:
            self.assertFalse(op['production_enabled'])
            with self.assertRaises(PermissionError):
                self.controller.submit(op['id'],'real',self.params,trigger='catch_up')
        self.assertTrue(all(json.loads(r['config'])['mode']!='real' for r in self.store.rows('SELECT * FROM operation_schedules')))
        self.assertFalse(self.controller.set_weekly_automation(False)['enabled'])

    def test_startup_catchup_skips_saved_and_preserves_distinct_missing_weeks(self):
        self.controller.set_weekly_automation(True)
        periods=self.periods();evidence=[(p,dict(authenticated_saved_output=p['completed_game_week'] not in (7,5),source_ready=True)) for p in periods]
        self.reconcile(evidence)
        job=self.store.recent()[0];params=json.loads(job['parameters'])
        self.assertEqual((params['week'],params['resolved_period']['completed_game_week']),(8,7))
        self.assertEqual(job['trigger'],'catch_up')
        self.controller.weekly_scheduling_tick(NOW+timedelta(minutes=6))
        self.assertEqual(len(self.store.recent()),1)
        self.store.transition(job['id'],'SUCCESS','fixture completion',result=dict(execution_verified=True))
        evidence[0]=(periods[0],dict(authenticated_saved_output=True))
        self.reconcile(evidence,NOW+timedelta(minutes=7))
        self.assertEqual(json.loads(self.store.recent()[0]['parameters'])['week'],6)
        self.assertEqual(len(self.store.rows("SELECT * FROM reconciliation WHERE context!='automatic'")),len(periods))

    def test_deferred_sources_not_consumed_or_failed_then_ready_can_queue(self):
        self.controller.set_weekly_automation(True);p=self.periods()[0]
        self.reconcile([(p,dict(authenticated_saved_output=False,source_ready=False,deferred=True,reason='game unfinished'))])
        self.assertFalse(self.store.recent());self.assertFalse(self.store.problems())
        self.assertTrue(json.loads(self.store.rows("SELECT decision FROM reconciliation WHERE context='2026:8'")[0]['decision'])['deferred'])
        self.reconcile([(p,dict(authenticated_saved_output=False,source_ready=True))],NOW+timedelta(minutes=6))
        self.assertEqual(len(self.store.recent()),1)

    def test_pending_async_reconciliation_coalesces_and_respects_throttle(self):
        self.controller.set_weekly_automation(True)
        future=Future();self.controller.executor=Mock();self.controller.executor.submit.return_value=future
        self.controller.weekly_scheduling_tick(NOW)
        self.controller.weekly_scheduling_tick(NOW+timedelta(seconds=1))
        self.assertEqual(self.controller.executor.submit.call_count,1)
        future.set_result([(p,self.evidence(p)) for p in self.periods()])
        self.controller.weekly_scheduling_tick(NOW+timedelta(seconds=2))
        self.controller.weekly_scheduling_tick(NOW+timedelta(seconds=3))
        self.assertEqual(self.controller.executor.submit.call_count,1)
        self.assertFalse(self.store.recent())

    def test_nine_am_boundary_is_not_delayed_by_five_minute_poll(self):
        before=datetime(2026,10,27,12,59,tzinfo=timezone.utc)
        due=before+timedelta(minutes=1)
        self.controller.set_weekly_automation(True)
        self.reconcile([(p,self.evidence(p)) for p in self.periods(before)],before)
        self.controller.executor=Mock();self.controller.executor.submit.return_value=Future()
        self.controller.weekly_scheduling_tick(due)
        self.assertEqual(self.controller.executor.submit.call_count,1)

    def test_pause_retains_pending_producer_and_resume_does_not_duplicate(self):
        self.controller.set_weekly_automation(True)
        job=self.controller.submit(OPTION,'real',self.params,trigger='catch_up')
        self.controller.pause_scheduling(True);self.controller.tick()
        self.assertEqual(self.store.run(job)['state'],'QUEUED')
        self.controller.pause_scheduling(False);self.controller.tick()
        self.assertEqual(self.store.run(job)['state'],'RUNNING')
        self.assertEqual(self.controller.submit(OPTION,'real',self.params,trigger='catch_up'),job)
        self.assertEqual(len(self.store.recent()),1)

    def test_eligibility_rechecks_after_race_without_retrying_a_writer(self):
        import time
        self.controller.set_weekly_automation(True)
        job=self.controller.submit(OPTION,'real',self.params,trigger='catch_up')
        with patch.object(self.controller.weekly,'execute',return_value=dict(deferred=True,source_ready=False,execution_verified=False,execution_state='deferred')) as execute:
            for _ in range(100):
                self.controller.tick();time.sleep(.002)
                if json.loads(self.store.run(job)['parameters']).get('deferred_until'):break
            self.assertEqual(self.store.run(job)['state'],'QUEUED')
            self.assertEqual(self.store.run(job)['verification_state'],'unknown')
            for _ in range(5):self.controller.tick()
            self.assertEqual(execute.call_count,1)
        self.assertFalse(self.store.problems())
        self.assertNotIn('retry_count',json.loads(self.store.run(job)['parameters']))

    def test_reconcile_publication_metadata_and_deferred_source_cases(self):
        from mini_hq import weekly_bridge as bridge
        args=SimpleNamespace(project=str(self.root),season=2026,report_week=7,completed_week=6,action='reconcile',check_availability=True)
        state=(self.root/'generation',{},dict(generated_at='2026-10-23T06:18:49.590291+00:00'))
        with patch.object(bridge,'no_pending_writes'),patch.object(bridge,'publication',return_value=(state,dict(sha256='fixture'))),patch.object(bridge,'source_availability') as source:
            result=run(args);source.assert_not_called()
            self.assertTrue(result['verified']);self.assertFalse(result['execution_verified'])
            self.assertEqual(result['publications'][0]['published_at'],state[2]['generated_at'])
        for exc in (SourceUnavailable('unfinished'),TimeoutError('temporary source outage')):
            with patch.object(bridge,'no_pending_writes'),patch.object(bridge,'publication',return_value=(None,None)),patch.object(bridge,'source_availability',side_effect=exc):
                self.assertTrue(run(args)['deferred'])
        with patch.object(bridge,'no_pending_writes'),patch.object(bridge,'publication',return_value=(None,None)),patch.object(bridge,'source_availability',side_effect=ValueError('contradictory schedule')):
            with self.assertRaises(ValueError):run(args)

    def test_host_activation_and_effective_status_reuse_existing_controller(self):
        host=BackgroundHost.__new__(BackgroundHost);host.controller=self.controller
        with patch('mini_hq.startup.StartupManager.set_enabled',side_effect=AssertionError('Startup registration forbidden')):
            status=host.handle(dict(command='configure_option1_automation',enabled=True))
        self.assertTrue(status['enabled']);self.assertTrue(status['catch_up'])
        self.assertIs(host.controller,self.controller)
        self.assertFalse(self.store.recent())

    def test_disabled_release_cannot_be_bypassed_by_persisted_enablement(self):
        self.controller.set_weekly_automation(True)
        with patch('mini_hq.weekly.UNATTENDED_ENABLED',False):
            self.assertFalse(automation_enabled(self.store))
            with self.assertRaises(PermissionError):self.controller.set_weekly_automation(True)
            with self.assertRaises(PermissionError):self.controller.submit(OPTION,'real',self.params,trigger='catch_up')

    def test_pending_dispatch_reauthenticates_saved_output_without_writer(self):
        self.controller.set_weekly_automation(True)
        job=self.controller.submit(OPTION,'real',self.params,trigger='catch_up')
        params=json.loads(self.store.run(job)['parameters'])
        with patch.object(self.controller.weekly,'invoke',return_value=dict(authenticated_saved_output=True,execution_verified=False)) as invoke:
            result=self.controller.weekly.execute(params)
        self.assertTrue(result['skipped_authenticated'])
        self.assertFalse(result['execution_verified'])
        self.assertEqual(invoke.call_count,1)
        self.assertEqual(invoke.call_args.args[0],'reconcile')
        done=Future();done.set_result(result)
        self.controller.tick();self.controller.production_jobs[job]=done;self.controller.tick()
        self.assertEqual(self.store.run(job)['state'],'DISABLED')
        self.assertFalse(self.store.problems())
        self.assertEqual(operation_rows(self.store,load_operations(),self.params,'real',NOW)[0]['last_verified_execution'],'Unknown')

    def test_pausing_does_not_prevent_active_producer_finalization_or_drain(self):
        self.controller.set_weekly_automation(True)
        job=self.controller.submit(OPTION,'real',self.params,trigger='catch_up')
        self.controller.tick()
        done=Future();done.set_result(dict(execution_verified=True,execution_state='completed'))
        self.controller.production_jobs[job]=done
        self.controller.pause_scheduling(True);self.controller.begin_drain();self.controller.tick()
        self.assertEqual(self.store.run(job)['state'],'SUCCESS')
        self.assertTrue(self.controller.drained())
