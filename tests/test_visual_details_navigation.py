"""UI/navigation fixtures only; Explorer is always mocked."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import tkinter as tk
from test_operations_board import BoardFixture
import test_visual_board_visibility as visibility
from mini_hq.board_visuals import VISUALS,VISUAL_NAMES,output_folder,visual_timestamp
from mini_hq.department_catalog import PENDING_ID
from mini_hq.operations_ui import OperationsBoard
from mini_hq.diagnostics import reports

class VisualNavigationTests(BoardFixture):
    step=visibility.VisualBoardTests.step
    row=visibility.VisualBoardTests.row

    def folder(self,dataset='weekly_consensus_rankings',suffix='2026/week_07',version='v001',at='2026-10-23T17:59:00+00:00'):
        project=Path(self.app['source_project']);parts=Path(suffix).parts
        public=project/'data'/parts[0]/dataset/Path(*parts[1:])/version
        public.mkdir(parents=True,exist_ok=True)
        if at:
            private=project/dataset/'_internal/publications'/suffix/version
            private.mkdir(parents=True,exist_ok=True)
            (private/'render_manifest.json').write_text(json.dumps(dict(published_at=at)),encoding='utf-8')
        return public

    def test_saved_run25_simple_labels_and_retained_version(self):
        project=visibility.PROJECT
        log=(project/'runtime/logs/run_000025_280bba9177d84366810557f0a57912c1.stdout.log').read_text(encoding='utf-8')
        journal=[json.loads(line) for line in (project/'runtime/logs/run_000025.jsonl').read_text().splitlines() if line]
        saved=json.loads((Path(__file__).resolve().parents[2]/'saved_run25_output_metadata.json').read_text())
        original='C:\\Users\\gp521\\Documents\\Garrett_Stuff\\fantasy_football_projects'
        log=log.replace(original,self.app['source_project'])
        folder=self.folder(suffix='2026/week_08',at=saved['published_at'])
        self.step(11,log,id=25,started_at=journal[0]['timestamp'],ended_at=journal[-1]['timestamp'])
        payload=self.payload(operation_id='build_consensus_rankings');selected=payload['selected']
        self.assertEqual(selected['row']['table']['last_ran'],'Nov 1, 3:55 PM\nWeek 8')
        self.assertEqual(selected['history']['runs'][0]['output_folder'],str(folder.resolve()))
        detail=selected['run_detail'];summary,terminal,technical=reports(detail)[0]
        self.assertIn('Nov 1, 2026',summary);self.assertIn('Completed',summary)
        for phrase in ('Parent','context','producer step','REAL'):self.assertNotIn(phrase,summary)
        self.assertIn('containing execution start',technical);self.assertIn('2003',technical)
        self.assertIn('[3001]',terminal)
        self.assertIsNone(detail['view']['started_at']);self.assertIsNone(detail['view']['elapsed_seconds'])

    def test_all_visuals_share_simple_names_and_automatic_labels(self):
        for identifier,(number,_,_) in VISUALS.items():
            option={'3001':11,'3002':1,'3003':4,'3004':4}[number]
            self.step(option,f'[{number}] Visual [RUNNING]\n[{number}] Visual [OK]\n')
            selected=self.payload(operation_id=identifier)['selected'];view=selected['run_detail']['view']
            self.assertEqual(view['operation'],VISUAL_NAMES[number]);self.assertEqual(view['state'],'Completed')
            self.assertIn('(Automatic)',selected['row']['table']['next_run'])
            self.assertIsNone(view['started_at']);self.assertIsNone(view['elapsed_seconds'])
            self.assertNotIn('Parent',selected['row']['table']['last_ran'])

    def test_direct_recorded_versions_for_each_visual(self):
        for identifier,(number,_,_) in VISUALS.items():
            dataset={'3001':'weekly_consensus_rankings','3002':'weekly_fantasy_charts','3003':'weekly_injury_reports','3004':'weekly_injury_reports'}[number]
            suffix='2026/week_07'+('/afc_west' if number=='3003' else '/saturday' if number=='3004' else '/projected_ppr_vs_overprojection' if number=='3002' else '')
            folder=self.folder(dataset,suffix,at=None)
            line=('Published fresh immutable rankings and synchronized current: '+str(folder/'consensus_rankings.html') if number=='3001' else
                  'Published complete projected_ppr_vs_overprojection package: '+str(folder/'index.html') if number=='3002' else 'Version:\n'+str(folder))
            self.step({'3001':11,'3002':1,'3003':4,'3004':4}[number],f'[{number}] Visual [RUNNING]\n{line}\n[{number}] Visual [OK]\n')
            selected=self.payload(operation_id=identifier)['selected']
            self.assertEqual(selected['history']['runs'][0]['output_folder'],str(folder.resolve()))

    def test_current_never_substitutes_newer_or_ambiguous_versions(self):
        folder=self.folder('weekly_fantasy_charts','2026/week_07/projected_ppr_vs_overprojection')
        current=folder.parent/'current';current.mkdir()
        run=self.step(1,f'[3002] Charts [RUNNING]\nPublished complete projected_ppr_vs_overprojection package: {current / "index.html"}\n[3002] Charts [OK]\n')
        identifier=PENDING_ID
        self.assertEqual(self.payload(operation_id=identifier)['selected']['history']['runs'][0]['output_folder'],str(folder.resolve()))
        self.folder('weekly_fantasy_charts','2026/week_07/projected_ppr_vs_overprojection','v002','2026-10-24T12:00:00+00:00')
        self.assertEqual(self.payload(operation_id=identifier)['selected']['history']['runs'][0]['output_folder'],str(folder.resolve()))
        folder.rmdir()
        self.assertIsNone(self.payload(operation_id=identifier)['selected']['history']['runs'][0]['output_folder'])
        self.folder('weekly_fantasy_charts','2026/week_07/projected_ppr_vs_overprojection')
        self.folder('weekly_fantasy_charts','2026/week_07/projected_ppr_vs_overprojection','v003')
        self.assertIsNone(self.payload(operation_id=identifier)['selected']['history']['runs'][0]['output_folder'])

    def test_unknown_development_and_outside_paths_unavailable(self):
        self.step(4,'[3003] AFC [RUNNING]\n[Injury development] Week 7 Saturday scoped render saved internally.\n[3003] AFC [OK]\n')
        self.assertIsNone(self.payload(operation_id='render_afc_west_injuries')['selected']['history']['runs'][0]['output_folder'])
        folder=self.directory/'outside/v001';folder.mkdir(parents=True)
        record=dict(number='3001',parent_run={},output_paths=[str(folder)])
        self.assertIsNone(output_folder(record,self.app))
        record['output_paths']=['relative/v001'];self.assertIsNone(output_folder(record,self.app))

    def test_selection_opens_details_double_click_opens_exact_folder(self):
        folder=self.folder(at=None)
        run=self.step(11,f'[3001] Rankings [RUNNING]\nPublished fresh immutable rankings and synchronized current: {folder / "consensus_rankings.html"}\n[3001] Rankings [OK]\n')
        root=tk.Tk();root.withdraw();app=Mock(root=root,app=self.app,controller=self.controller)
        board=OperationsBoard(app)
        try:
            board.choose('build_consensus_rankings');board.tree.selection_set('build_consensus_rankings')
            detail=board.open_details();payload=self.payload(operation_id='build_consensus_rankings');board.apply_snapshot(payload);root.update_idletasks()
            self.assertEqual(detail.operation_title.cget('text'),'3001 \u2014 Consensus Rankings')
            self.assertEqual(detail.run_detail.status.cget('text'),'Completed')
            self.assertEqual(detail.run_detail.title.cget('text'),f'Run #{run} \u2014 Consensus Rankings')
            self.assertEqual(detail.history_tree.item(str(run))['text'],f'Run #{run} \u2014 Consensus Rankings')
            self.assertEqual(detail.history_tree.item(str(run))['values'][1],'Oct 23, 2026')
            with patch('mini_hq.operations_ui.os.startfile') as explorer,patch('mini_hq.operations_ui.messagebox.showinfo') as message:
                detail.history_tree.selection_set(str(run));detail.history_selected()
                self.assertEqual(detail.selected_run,run);explorer.assert_not_called()
                with patch.object(detail.history_tree,'identify_row',return_value=str(run)):
                    detail.history_open(SimpleNamespace(y=1))
                explorer.assert_called_once_with(str(folder.resolve()),'explore');message.assert_not_called()
                self.assertTrue(detail.run_detail.tabs.tabs()[1])
                detail.run_detail.tabs.select(1);self.assertEqual(detail.run_detail.tabs.index(detail.run_detail.tabs.select()),1)
                folder.rmdir();explorer.reset_mock()
                with patch.object(detail.history_tree,'identify_row',return_value=str(run)):
                    detail.history_open(SimpleNamespace(y=1))
                explorer.assert_not_called();message.assert_called_once()
        finally:board.close();root.update_idletasks();root.destroy()

    def test_double_click_unknown_reports_unavailable_without_explorer(self):
        self.step(1,'[3002] Charts [OK]\n')
        root=tk.Tk();root.withdraw();app=Mock(root=root,app=self.app,controller=self.controller);board=OperationsBoard(app)
        try:
            board.choose(PENDING_ID);board.tree.selection_set(PENDING_ID);detail=board.open_details()
            payload=self.payload(operation_id=PENDING_ID);board.apply_snapshot(payload);root.update_idletasks()
            run=detail.history_tree.get_children()[0]
            with patch('mini_hq.operations_ui.os.startfile') as explorer,patch('mini_hq.operations_ui.messagebox.showinfo') as message,patch.object(detail.history_tree,'identify_row',return_value=run):
                detail.history_open(SimpleNamespace(y=1));explorer.assert_not_called()
                self.assertEqual(message.call_args.args[:2],('Output folder unavailable','Output folder unavailable'))
        finally:board.close();root.update_idletasks();root.destroy()

    def test_date_formatter_uses_eastern_and_no_invented_times(self):
        self.assertEqual(visual_timestamp(None),'Unavailable')
        self.assertEqual(visual_timestamp('2026-11-01T20:55:29+00:00'),'Nov 1, 3:55 PM')
        self.assertEqual(visual_timestamp('2026-11-01T20:55:29'),'Unavailable')

    def test_malformed_or_unrecorded_version_metadata_is_unavailable(self):
        folder=self.folder();private=Path(self.app['source_project'])/'weekly_consensus_rankings/_internal/publications/2026/week_07/v001/render_manifest.json'
        current=folder.parent/'current';current.mkdir()
        record=dict(number='3001',parent_run=dict(started_at='2026-10-23T17:58:00+00:00',ended_at='2026-10-23T18:00:00+00:00'),output_paths=[str(current/'consensus_rankings.html')])
        for text in ('[]','{invalid','{}'):
            private.write_text(text,encoding='utf-8');self.assertIsNone(output_folder(record,self.app))
        record['parent_run']['ended_at']=None
        self.assertIsNone(output_folder(record,self.app))

    def test_nonvisual_double_click_keeps_terminal_action(self):
        detail=object.__new__(__import__('mini_hq.operations_ui',fromlist=['OperationDetails']).OperationDetails)
        detail.pending_selection='refresh_weekly_data';detail.history_selected=Mock()
        with patch('mini_hq.operations_ui.os.startfile') as explorer:
            detail.history_open(SimpleNamespace(y=1));explorer.assert_not_called()
        detail.history_selected.assert_called_once_with(terminal=True)

    def test_schedules_status_and_sort_meanings_match_installed_projection(self):
        from copy import deepcopy
        import importlib.util
        from mini_hq.board_visuals import project_visuals
        from mini_hq.monitoring import activity_snapshot
        from test_activity import NOW
        original=visibility.PROJECT/'mini_hq/board_visuals.py'
        spec=importlib.util.spec_from_file_location('mini_hq._installed_visual_projection',original)
        installed=importlib.util.module_from_spec(spec);spec.loader.exec_module(installed)
        for observed,paused,draining in ((True,False,False),(False,False,False),(True,True,False),(True,False,True)):
            self.observed.paused=paused;self.observed.draining=draining
            scheduler=activity_snapshot(self.store,self.operations,self.app,self.observed if observed else None,NOW)['scheduler']
            with patch('mini_hq.board_visuals.project_visuals'):
                rows=self.payload(observed=observed)['rows']
            old=deepcopy(rows);new=deepcopy(rows)
            installed.project_visuals(self.store,old,self.operations,self.app,scheduler,NOW)
            project_visuals(self.store,new,self.operations,self.app,scheduler,NOW)
            for identifier in VISUALS:
                before=self.row(identifier,dict(rows=old))['table'];after=self.row(identifier,dict(rows=new))['table']
                for key in ('last_sort','next_sort','status','run_time_seconds','previous_run_time_seconds'):
                    self.assertEqual(before[key],after[key])
