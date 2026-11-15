"""Activity table presentation/navigation over disposable state; no producers."""
import json
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import patch
from test_activity import ActivityFixture,NOW
from mini_hq.activity_ui import activity_table_row
from mini_hq.monitoring import run_presentation,activity_snapshot
from mini_hq.gui import Application
from mini_hq.config import ROOT
from ui_helpers import wait_for


class ActivityTableProjectionTests(ActivityFixture):
    def test_modes_strict_verification_and_failed_outcomes(self):
        for mode,verified,state,expected in [
            ('real',True,'SUCCESS','Verified'),('real',False,'SUCCESS','Unknown'),
            ('real',False,'FAILED','Failed'),('read_only',True,'SUCCESS','Complete'),
            ('demo',True,'SUCCESS','Complete')]:
            with self.subTest(mode=mode,verified=verified,state=state):
                run=self.seed(mode=mode,verified=verified,state=state)
                view=run_presentation(self.store.run(run),self.operations,self.app,NOW)
                values,tag=activity_table_row(view)
                self.assertEqual(values[5],expected)
                self.assertEqual(tag=='verified',mode=='real' and verified and state=='SUCCESS')
                self.assertNotIn('Abby',values)
        run=self.seed(result=json.dumps(dict(execution_verified=1,execution_state='completed')))
        values,tag=activity_table_row(run_presentation(self.store.run(run),self.operations,self.app,NOW))
        self.assertEqual(values[5],'Unknown');self.assertNotEqual(tag,'verified')

    def test_running_queued_waiting_approval_and_weekday(self):
        for option,(state,expected) in enumerate([('RUNNING','Running'),('QUEUED','Queued'),('WAITING_FOR_DEPENDENCY','Waiting'),('APPROVAL_REQUIRED','Approval required')],1):
            run=self.seed(option=option,state=state,started_at='2026-10-23T06:18:00+00:00' if state=='RUNNING' else None)
            values,_=activity_table_row(run_presentation(self.store.run(run),self.operations,self.app,NOW))
            self.assertEqual(values[5],expected)
            self.assertTrue(values[3].startswith('Fri, Oct 23'))
        run=self.seed(option=5,state='RUNNING')
        view=run_presentation(self.store.run(run),self.operations,self.app,NOW)
        self.assertEqual(activity_table_row(view,False)[0][5],'Running (unconfirmed)')

    def test_option_numbers_use_registry_mapping_not_run_id(self):
        self.seed(option=14)
        for option in range(1,15):
            run_id=self.seed(option=option)
            view=run_presentation(self.store.run(run_id),list(reversed(self.operations)),self.app,NOW)
            values,_=activity_table_row(view)
            self.assertEqual(values[0],f'#{run_id}')
            self.assertEqual(values[1],f'{option:02d}')
            self.assertNotEqual(run_id,option)

    def test_legacy_and_unknown_operation_ids_do_not_guess_option(self):
        for operation_id in (None,'unknown_stable_id'):
            run_id=self.seed(operation_id=operation_id,parameters=json.dumps(dict(season=2026,week=7,option=1)))
            view=run_presentation(self.store.run(run_id),self.operations,self.app,NOW)
            values,_=activity_table_row(view)
            self.assertEqual(values[1],chr(0x2014))



class ActivityTableWidgetTests(ActivityFixture):
    def open(self):
        root=tk.Tk();root.withdraw();app=Application(root,self.app,self.workflows,self.controller,self.store)
        app.open_activity();center=app.activity_center
        wait_for(root,lambda:center.snapshot is not None)
        return root,app,center

    def test_empty_and_pending_states_without_fake_progress(self):
        root,app,center=self.open()
        try:
            self.assertEqual(center.running_label.cget('text'),'No operations currently running.')
            for option,state in enumerate(('QUEUED','WAITING_FOR_DEPENDENCY','APPROVAL_REQUIRED'),1):self.seed(option=option,state=state)
            center.refresh(activity_snapshot(self.store,self.operations,self.app,self.observed,NOW))
            self.assertIn('No operations currently running.',center.running_label.cget('text'))
            values=[center.active_tree.item(i,'values') for i in center.active_tree.get_children()]
            self.assertEqual({v[2] for v in values},{'Queued','Waiting','Approval required'})
            self.assertTrue(all(v[3]=='-' for v in values));self.assertNotIn('%',str(values))
            self.seed(option=4,state='RUNNING')
            center.refresh(activity_snapshot(self.store,self.operations,self.app,self.observed,NOW))
            self.assertTrue(center.running_label.cget('text').startswith('1 running'))
            self.assertIsNone(center.detail)
        finally:app.close()

    def test_selection_double_click_enter_and_view_details_are_read_only(self):
        first=self.seed();second=self.seed(state='FAILED',verified=False)
        root,app,center=self.open()
        try:
            self.assertEqual(center.tree.get_children(),(str(second),str(first)))
            before=self.store.rows('SELECT * FROM runs')
            with patch.object(self.controller,'submit') as submit:
                center.tree.selection_set(str(first));root.update()
                self.assertIsNone(center.detail)
                box=center.tree.bbox(str(first));center.open_row(SimpleNamespace(y=box[1]+box[3]//2),center.tree)
                wait_for(root,lambda:center.detail.content and 'execution_verified' in center.detail.content[2])
                self.assertEqual(center.selected_run,first)
                self.assertIn('Not recorded',center.detail.content[0])
                center.tree.selection_set(str(second));center.open_row(None,center.tree)
                wait_for(root,lambda:center.detail.status.cget('text').startswith('FAILED'))
                self.assertEqual(center.selected_run,second)
                center.open_details();submit.assert_not_called()
            self.assertEqual(before,self.store.rows('SELECT * FROM runs'))
        finally:app.close()

    def test_search_and_history_page_cursor_are_independent(self):
        ids=[self.seed(mode='demo' if i%2 else 'real') for i in range(85)]
        root,app,center=self.open()
        try:
            center.search.set('Demo');root.update()
            self.assertTrue(all(center.tree.item(i,'values')[4]=='Demo' for i in center.tree.get_children()))
            center.history_page(True)
            wait_for(root,lambda:app.presentation['history_before']==center.history_before)
            self.assertEqual(center.history_before,ids[5])
            center.search.set('');root.update()
            self.assertEqual(center.tree.get_children(),tuple(str(i) for i in reversed(ids[:5])))
            center.history_page(False)
            wait_for(root,lambda:app.presentation['history_before'] is None and len(center.tree.get_children())==80)
        finally:app.close()

    def test_open_old_run_outside_page_does_not_reset_during_poll(self):
        old=self.seed()
        for _ in range(81):self.seed()
        root,app,center=self.open()
        try:
            self.assertFalse(center.tree.exists(str(old)))
            app.open_activity(run_id=old)
            self.assertIsNone(center.detail)
            center.open_details()
            wait_for(root,lambda:center.detail and center.detail.content and center.detail.title.cget('text').startswith('#'+str(old)))
            self.assertEqual(center.selected_run,old)
        finally:app.close()

    def test_issue_linkage_acknowledgment_and_geometry(self):
        failed=self.seed(state='FAILED',verified=False)
        self.store.transition(failed,'FAILED','fixture failure',error='fixture source hold')
        self.store.problem('fixture unlinked issue')
        root,app,center=self.open();geometry=[]
        try:
            self.assertIn('2 outstanding',center.attention_label.cget('text'))
            center.select_attention(open_details=True);root.update()
            for width,height in [(680,600),(1120,780)]:
                center.window.geometry(f'{width}x{height}');root.update()
                self.assertEqual(tuple(center.tree.xview()),(0.,1.))
                self.assertEqual(tuple(center.tree['columns']),('run','option','process','date','mode','result'))
                self.assertEqual(center.tree.heading('option','text'),'Option #')
                self.assertLessEqual(center.footer.winfo_rooty()+center.footer.winfo_height(),center.window.winfo_rooty()+height)
                geometry.append(dict(size=[width,height],history_xview=list(center.tree.xview())))
            linked=next(i for i in center.snapshot['attention'] if i['run_id']==failed)
            center.issue_tree.selection_set(str(linked['id']));center.issue_selected()
            wait_for(root,lambda:center.detail.content and 'fixture source hold' in center.detail.content[0])
            center.acknowledge.invoke()
            wait_for(root,lambda:len(app.presentation['attention'])==1)
            self.assertEqual(self.store.run(failed)['state'],'FAILED')
            self.assertEqual(len(self.store.rows('SELECT * FROM attention')),2)
            (ROOT/'runtime/activity_center_simple_table/layout_geometry.json').write_text(json.dumps(geometry,indent=2))
        finally:app.close()

    def test_open_and_reopen_never_automatically_open_run_details(self):
        run=self.seed()
        self.store.problem('fixture outstanding issue')
        root,app,center=self.open()
        try:
            with patch.object(self.controller,'submit') as submit:
                self.assertIsNone(center.detail)
                app.open_activity(run_id=run);root.update()
                self.assertEqual(center.selected_run,run);self.assertIsNone(center.detail)
                app.open_activity(attention=True);root.update()
                self.assertIsNotNone(center.selected_issue);self.assertIsNone(center.detail)
                self.assertIsNone(center.issue_window)
                center.select_run(run);center.open_details()
                wait_for(root,lambda:center.detail.content and 'Recorded worker' in center.detail.content[0])
                center.detail_window.destroy();app.open_activity(run_id=run);root.update()
                self.assertFalse(center.detail_window.winfo_exists())
                center.open_details();self.assertTrue(center.detail_window.winfo_exists())
                root.update()  # Drain deferred ttk theme events before fixture destruction.
                submit.assert_not_called()
        finally:app.close()
