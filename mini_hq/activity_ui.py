"""Read-only Activity Center and a reusable run detail panel (no execution actions)."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText
from .board_runtime import RuntimeHistoryCache

from .monitoring import (activity_snapshot,run_details,operation_rows,display_time,
                         object_value,WEBSITE_STAGES,legacy_dashboard_data,operations_board_snapshot)


class PresentationReader:
    """One background reader; cached values are disposable views, never execution state."""
    def __init__(self,store,operations,app,controller):
        self.store,self.operations,self.app,self.controller=store,operations,app,controller
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='hq-presentation')
        self.future=None
        self.closed=False
        self.runtime_cache=RuntimeHistoryCache()

    def request(self,run_id=None,board=None,legacy=None,history_before=None):
        if self.closed or self.future is not None:
            return False
        # Settings and Tk variables are captured on the UI thread, not read by workers.
        app=dict(self.app)
        period_input=(app.get('display_period_mode','automatic'),app.get('season'),app.get('week'))
        def read():
            now=datetime.now(timezone.utc)
            from .periods import update_display_period
            update_display_period(app,now)
            snapshot=activity_snapshot(self.store,self.operations,app,self.controller,now,history_before)
            detail=run_details(self.store,run_id,self.operations,app,now) if run_id is not None else None
            board_view=operations_board_snapshot(self.store,self.operations,board,app,snapshot,now,runtime_cache=self.runtime_cache) if board else None
            rows=board_view['rows'] if board_view else operation_rows(self.store,self.operations,board['parameters'],board['mode'],now,app,snapshot['scheduler']) if board else None
            dashboard=legacy_dashboard_data(self.store,list(self.controller.workflows.values()),self.operations,legacy) if legacy else None
            return dict(snapshot=snapshot,detail=detail,display_period_input=period_input,display_period={k:app.get(k) for k in ('season','week','display_period_error')},board=board,board_rows=board_view['rows'] if board_view else rows,
                        board_view=board_view,legacy=dashboard)
        self.future=self.executor.submit(read)
        return True

    def poll(self):
        if self.future is None or not self.future.done():
            return None
        future,self.future=self.future,None
        return future.result()

    def close(self):
        self.closed=True
        self.executor.shutdown(wait=True,cancel_futures=True)


def detail_sections(detail,scheduler):
    view,run,summary=detail['view'],detail['run'],detail['summary']
    lines=['STATUS',f"Run #{view['run_id']} · {view['operation']}",
           f"Operation #: {view.get('display_number','—')}",
           f"Outcome: {view['state']}",
           f"Mode: {view['actual_mode']} · request state: {view['request_state']}",
           '', 'EMPLOYEE',f"Current assignment: {view['employee']}",
           f"Recorded worker for this run: {view['recorded_worker']}",
           'Current assignment does not establish who performed an earlier run.',
           '', 'EXECUTION PERIOD',view['period'],
           'Execution week: '+('Not applicable (season-wide master)' if 'season-wide master' in view['period'] else str(view.get('execution_week') or 'Unknown')),
           f"Trigger: {view['trigger']}",
           '', 'CURRENT ACTIVITY',
           f"Elapsed: {view['elapsed']} · "+('Progress not measured' if view['percent'] is None else f"{view['percent']}%"+(' simulated' if view['actual_mode']=='demo' else ' of inspection' if view['actual_mode']=='read_only' else ' measured')),
           f"Stage: {view['stage']}"]
    if view['waiting_reason']:
        lines+=['Waiting reason: '+view['waiting_reason']]
    if view['error']:
        lines+=['','Error: '+str(view['error'])]
    process=object_value(run.get('result'))
    if process.get('launcher')=='subprocess':
        execution=object_value(process.get('execution'))
        lines+=['','PROCESS RESULT',f"Exit code: {execution.get('exit_code','Unknown')}",
                f"Standard output: {execution.get('stdout_path','Not recorded')}",
                f"Standard error: {execution.get('stderr_path','Not recorded')}"]
    lines+=['', 'TIMESTAMPS',f"Requested: {display_time(view['requested_at'])}",
            f"Started: {display_time(view['started_at'])}",f"Ended: {display_time(view['ended_at'])}",
            f"Last real attempt for this period: {display_time(summary['last_attempt'])}",
            f"Last verified real execution for this period: {display_time(summary['last_verified_execution'])}",
            '', 'VERIFICATION',f"Verification state: {view['verification']}",
            'Verified real execution: '+('Yes' if view['verified'] else 'Not established for this run'),
            f"Saved-publication freshness: {summary['freshness']}",
            f"Evidence last checked: {display_time(summary['evidence_checked_at'])}",
            'Publication age and evidence checks are separate from execution timestamps.',
            '',scheduler['summary'],scheduler['next_label'],
            'Other operations retain production restrictions. Generic inspection/demo intervals are separate.']
    events=['Execution log reference: '+view['log_path'],
            'Latest 500 retained events for this run (oldest first):','']
    for event in detail['events']:
        events += [f"{display_time(event['timestamp'])} [{event['level']}] {event['state']}",event['message']]
        data=object_value(event.get('data'))
        if data:
            events += [json.dumps(data,indent=2,ensure_ascii=False)]
        events+=['']
    evidence=dict(execution_result=object_value(run.get('result')) or 'No execution result recorded',
                  cached_saved_publication=summary['evidence'] or 'Unknown — no cached authenticated evidence',
                  timestamps_utc={key:run.get(key) for key in ('created_at','queued_at','started_at','ended_at')})
    stages=(summary['evidence'] or {}).get('website_tracking')
    if stages:
        lines+=['','Website lifecycle — local synchronization does not establish public deployment:']
        lines += [label+': '+str(stages.get(key,'Unknown')) for key,label in WEBSITE_STAGES]
    return '\n'.join(lines),'\n'.join(events),json.dumps(evidence,indent=2,ensure_ascii=False)


class RunDetailPanel(ttk.Frame):
    """Shared operation/run detail surface, ready for the later board redesign."""
    HEADINGS=('STATUS','EMPLOYEE','EXECUTION PERIOD','CURRENT ACTIVITY','TIMESTAMPS','VERIFICATION')
    def __init__(self,parent):
        super().__init__(parent,padding=(14,8))
        self.title=ttk.Label(self,text='Select an operation or run',font=('Segoe UI',14,'bold'),wraplength=510)
        self.title.pack(anchor='w',pady=(0,8))
        self.status=ttk.Label(self,text='',font=('Segoe UI',11,'bold'),wraplength=510)
        self.status.pack(anchor='w',pady=(0,8))
        self.live_facts=ttk.Label(self,text='',font=('Segoe UI',11),wraplength=950,justify='left')
        self.live_facts.pack(anchor='w',fill='x',pady=(0,6))
        self.tabs=ttk.Notebook(self)
        self.tabs.pack(fill='both',expand=True)
        self.texts=[]
        for title in ('Summary','Terminal Output','Technical Details'):
            frame=ttk.Frame(self.tabs)
            self.tabs.add(frame,text=title)
            text=ScrolledText(frame,wrap='word',height=12,bg='#152332',fg='#dbe7ef',
                              font=('Segoe UI',10) if title=='Summary' else ('Consolas',10),
                              relief='flat',padx=12,pady=12,insertbackground='#dbe7ef')
            text.pack(fill='both',expand=True)
            text.configure(state='disabled')
            self.texts.append(text)
        self.texts[0].tag_configure('section',foreground='#efbc77',font=('Segoe UI',10,'bold'),spacing1=7,spacing3=3)
        self.copy_report=None
        actions=ttk.Frame(self);actions.pack(fill='x',before=self.tabs,pady=(0,8))
        self.copy_button=ttk.Button(actions,text='Copy Diagnostics',command=self.copy_diagnostics,state='disabled')
        self.copy_button.pack(side='right',padx=(8,0))
        self.technical_button=ttk.Button(actions,text='Show Technical Details',command=self.toggle_technical)
        self.technical_button.pack(side='right')
        self.technical_visible=False
        self.tabs.hide(2)
        self.current_run=None
        self.previous_state=None
        self.content=None
        self.previous_run=None
        self.bind('<Configure>',self.resize)

    def resize(self,event):
        if event.widget is self:
            for label in (self.title,self.status,self.live_facts):label.configure(wraplength=max(160,event.width-28))

    def show(self,detail,scheduler):
        if not detail:
            return
        from .diagnostics import reports
        sections,self.copy_report=reports(detail)
        self.copy_button.configure(text='Copy Diagnostics' if detail['view']['request_state']=='FAILED' else 'Copy Summary',state='normal')
        self.title.configure(text=f"#{detail['view']['run_id']} · {detail['view']['operation']}")
        view=detail['view']
        if view.get('producer_step'):
            self.title.configure(text=f"Run #{view['run_id']} \u2014 {view['operation']}")
        color='#89e0c2' if view['verified'] or view['state']=='Completed (exit 0)' or (view.get('producer_step') and view['request_state']=='SUCCESS') else '#ff9e98' if view['request_state'] in ('FAILED','INTERRUPTED') or view['state']=='UNVERIFIED COMPLETION' else '#7cbfff' if view['request_state']=='RUNNING' else '#a0b6c7'
        self.status.configure(text=view['state'] if view.get('producer_step') else view['state']+' \u00b7 '+view['mode'],foreground=color)
        from .board_runtime import duration_label
        self.live_facts.configure(text=(f"Operation {view['display_number']} · {view['display_period']} · Run #{view['run_id']}\n"
            f"Started: {display_time(view['started_at'])}   |   Elapsed: {duration_label(view['elapsed_seconds'])}\n"
            f"Latest output: {display_time(detail['diagnostics'].get('latest_output_at')) if detail['diagnostics'].get('latest_output_at') else 'No output received'}"))
        if view.get('producer_step'):
            self.live_facts.configure(text='Last Ran: '+view['last_ran_label']+'\nRuntime: '+duration_label(view['elapsed_seconds']))
        new_run=self.current_run!=view['run_id']
        failed_now=view['request_state']=='FAILED' and self.previous_state!='FAILED'
        self._sections(sections)
        if new_run or failed_now:
            self.tabs.select(1 if view['request_state'] in ('FAILED','RUNNING') else 0)
            if view['request_state']!='RUNNING':
                for text in self.texts:text.yview_moveto(0)
        self.current_run=view['run_id']
        self.previous_state=view['request_state']

    def copy_diagnostics(self):
        if self.copy_report:
            self.clipboard_clear();self.clipboard_append(self.copy_report)

    def toggle_technical(self):
        self.technical_visible=not self.technical_visible
        frame=self.tabs.tabs()[2]
        if self.technical_visible:self.tabs.add(frame,text='Technical Details');self.tabs.select(frame)
        else:self.tabs.hide(frame)
        self.technical_button.configure(text='Hide Technical Details' if self.technical_visible else 'Show Technical Details')

    def message(self,title,content):
        self.copy_report=None;self.copy_button.configure(state='disabled');self.current_run=None
        self.title.configure(text=title)
        self.status.configure(text='ATTENTION REQUIRED' if title.startswith('Critical issue') else '',foreground='#ff9e98')
        self.live_facts.configure(text='')
        self._sections((content,'',''))

    def _sections(self,sections):
        previous=self.content or ('','','')
        for text,old,new in zip(self.texts,previous,sections):
            if old==new:
                continue
            position=text.yview()[0];follow=text.yview()[1]>=.99
            text.configure(state='normal');text.delete('1.0','end');text.insert('1.0',new);text.configure(state='disabled')
            if text is self.texts[0]:
                for number,line in enumerate(new.splitlines(),1):
                    if line in self.HEADINGS:text.tag_add('section',f'{number}.0',f'{number}.end')
            if text is self.texts[1] and follow:text.see('end')
            else:text.yview_moveto(position)
        self.content=sections


def activity_table_row(run,observed=True):
    """Concise view of an existing run projection; no execution or authentication."""
    from .board_presenter import board_timestamp
    mode={'real':'Real','read_only':'Inspection','demo':'Demo'}.get(run['actual_mode'],'Unknown')
    state=run['request_state']
    result={'RUNNING':'Running' if observed else 'Running (unconfirmed)',
            'QUEUED':'Queued','WAITING_FOR_DEPENDENCY':'Waiting','APPROVAL_REQUIRED':'Approval required',
            'FAILED':'Failed','CANCELLED':'Cancelled','INTERRUPTED':'Interrupted','DISABLED':'Skipped' if run['state'].startswith('SKIPPED') else 'Disabled'}.get(state,'Unknown')
    if state=='SUCCESS':
        result='Completed' if run['state']=='Completed (exit 0)' else 'Verified' if run['actual_mode']=='real' and run['verified'] else 'Complete' if run['actual_mode'] in ('read_only','demo') else 'Unknown'
    tag='verified' if result in ('Verified','Completed') else 'failed' if state in ('FAILED','INTERRUPTED') else 'active' if state=='RUNNING' else 'neutral'
    date=board_timestamp(run['started_at'] or run['requested_at']) or 'Unknown'
    # Canonical presentation metadata never replaces raw operation/run identity.
    option_label=run.get('display_number') or '\u2014'
    return (f"#{run['run_id']}",option_label,run['operation'],run.get('display_period','Unknown'),date,mode,result),tag


class ActivityCenter:
    """Simple active/history tables over the unchanged asynchronous reader."""
    def __init__(self,application):
        self.application=application;self.selected_run=None;self.selected_issue=None;self.pending_ack=None
        self.items={};self.snapshot=None;self.history_before=None;self.history_back=[]
        self.detail_window=None;self.detail=None;self.issue_window=None;self.issue_tree=None
        self.acknowledge=None;self.pending_attention=False
        self.window=tk.Toplevel(application.root);self.window.title('Mini HQ - Activity Center')
        self.window.geometry('1120x780');self.window.minsize(680,600)
        self.window.configure(bg='#0c1420')
        body=ttk.Frame(self.window,padding=14);body.pack(fill='both',expand=True)
        header=ttk.Frame(body);header.pack(fill='x',pady=(0,10))
        ttk.Label(header,text='ACTIVITY CENTER',font=('Segoe UI',18,'bold'),foreground='#efbc77').pack(side='left')
        ttk.Button(header,text='Operations Board',command=application.open_operations_board).pack(side='right')
        attention=ttk.Frame(body);attention.pack(fill='x',pady=(0,8))
        self.attention_label=ttk.Label(attention,foreground='#ff9e98');self.attention_label.pack(side='left')
        self.issues_button=ttk.Button(attention,text='View issues',command=lambda:self.select_attention(open_details=True))
        self.issues_button.pack(side='right')
        self.health=ttk.Label(body,text='',foreground='#a0b6c7');self.health.pack(anchor='w')
        ttk.Label(body,text='CURRENTLY RUNNING',foreground='#efbc77',font=('Segoe UI',10,'bold')).pack(anchor='w',pady=(8,3))
        self.running_label=ttk.Label(body,text='Loading activity...',foreground='#a0b6c7');self.running_label.pack(anchor='w')
        self.active_tree=self.make_table(body,('process','type','state','elapsed'),('Process','Type','State','Elapsed'),4)
        self.active_tree.bind('<<TreeviewSelect>>',lambda e:self.selection_changed(source=self.active_tree))
        self.active_tree.bind('<Configure>',lambda e:self.fit_columns(self.active_tree,e,(.48,.12,.25,.15)))
        controls=ttk.Frame(body);controls.pack(fill='x',pady=(12,8))
        ttk.Label(controls,text='EXECUTION HISTORY',foreground='#efbc77',font=('Segoe UI',10,'bold')).pack(side='left')
        self.search=tk.StringVar(self.window)
        ttk.Entry(controls,textvariable=self.search,width=19).pack(side='left',padx=8)
        self.older=ttk.Button(controls,text='Older',command=lambda:self.history_page(True));self.older.pack(side='right')
        self.newer=ttk.Button(controls,text='Newer',command=lambda:self.history_page(False),state='disabled');self.newer.pack(side='right',padx=4)
        self.tree=self.make_table(body,('run','option','process','period','date','mode','result'),('Run','Option #','Process','Period','Date / Time','Type','Result'),12,expand=True)
        self.tree.bind('<Configure>',lambda e:self.fit_columns(self.tree,e,(.055,.06,.25,.18,.21,.085,.16)))
        self.tree.bind('<<TreeviewSelect>>',self.selection_changed)
        footer=ttk.Frame(body);self.footer=footer;footer.pack(fill='x',pady=(8,0))
        ttk.Label(footer,text='Times Eastern. Search filters the current history page.',foreground='#a0b6c7').pack(side='left')
        ttk.Button(footer,text='View Details',command=self.open_details).pack(side='right')
        for tree in (self.tree,self.active_tree):
            tree.bind('<Double-1>',lambda e,t=tree:self.open_row(e,t))
            tree.bind('<Return>',lambda e,t=tree:self.open_row(None,t))
        self.search.trace_add('write',lambda *args:self.render_history())
        if application.presentation:self.refresh(application.presentation)
        application.request_presentation(force=True)

    def make_table(self,parent,columns,headings,height,expand=False):
        style=ttk.Style(self.window);style.configure('ActivityTable.Treeview',rowheight=35,font=('Segoe UI',10))
        style.configure('ActivityTable.Treeview.Heading',font=('Segoe UI',10,'bold'))
        frame=ttk.Frame(parent);frame.pack(fill='both' if expand else 'x',expand=expand,pady=(4,0))
        tree=ttk.Treeview(frame,columns=columns,show='headings',height=height,selectmode='browse',style='ActivityTable.Treeview')
        for key,label in zip(columns,headings):
            tree.heading(key,text=label);tree.column(key,width=100,minwidth=25,stretch=False,anchor='w' if key in ('process','date','period') else 'center')
        scroll=ttk.Scrollbar(frame,orient='vertical',command=tree.yview);tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y');tree.pack(fill='both',expand=True)
        for tag,color in [('verified','#89e0c2'),('failed','#ff9e98'),('active','#7cbfff'),('neutral','#a0b6c7')]:tree.tag_configure(tag,foreground=color)
        tree.tag_configure('odd',background='#152332')
        return tree

    @staticmethod
    def fit_columns(tree,event,ratios):
        for key,ratio in zip(tree['columns'],ratios):tree.column(key,width=max(25,int((event.width-4)*ratio)))

    def refresh(self,snapshot):
        self.snapshot=snapshot;observed=snapshot['scheduler']['observed']
        self.health.configure(text='' if observed else 'Controller health unobserved; active states are recorded.')
        self.active_tree.configure(height=max(1,min(4,len(snapshot['active']))))
        running=[r for r in snapshot['active'] if r['request_state']=='RUNNING']
        pending=len(snapshot['active'])-len(running)
        self.running_label.configure(text=(f'{len(running)} running' if running else 'No operations currently running.')+(f'   {pending} queued / waiting / approval' if pending else ''))
        self.update_table(self.active_tree,[(str(r['run_id']),(r['operation'],activity_table_row(r,observed)[0][5],activity_table_row(r,observed)[0][6],r['elapsed'] if r['request_state']=='RUNNING' else '-'),'active') for r in snapshot['active']])
        issues=snapshot['attention'];self.attention_label.configure(text=f'{len(issues)} outstanding issue'+('s' if len(issues)!=1 else '') if issues else 'No outstanding issues',foreground='#ff9e98' if issues else '#a0b6c7')
        self.issues_button.configure(state='normal' if issues else 'disabled')
        if self.selected_issue:
            previous_issue=self.selected_issue
            self.selected_issue=next((i for i in issues if i['id']==self.selected_issue['id']),None)
            if self.selected_issue is None and previous_issue['run_id'] is None and self.detail_window and self.detail_window.winfo_exists():
                self.detail.message('Issue no longer outstanding','Issue #'+str(previous_issue['id'])+' remains retained in attention history.')
        if self.issue_tree and self.issue_tree.winfo_exists():self.render_issues()
        if self.pending_ack is not None and self.pending_ack.done():
            try:self.pending_ack.result()
            except Exception as exc:
                self.ensure_detail();self.detail.message('Acknowledgment unavailable',str(exc))
            self.pending_ack=None
        self.update_acknowledgment();self.render_history()
        if self.pending_attention and issues:
            self.pending_attention=False;self.select_attention(open_details=True)

    @staticmethod
    def update_table(tree,rows):
        wanted={iid for iid,_,_ in rows}
        for iid in tree.get_children():
            if iid not in wanted:tree.delete(iid)
        for index,(iid,values,tag) in enumerate(rows):
            tags=(tag,'odd') if index%2 else (tag,)
            if tree.exists(iid):tree.item(iid,values=values,tags=tags);tree.move(iid,'','end')
            else:tree.insert('','end',iid=iid,values=values,tags=tags)

    def render_history(self):
        if not self.snapshot:return
        snapshot=self.snapshot;ready=snapshot.get('history_before')==self.history_before
        self.newer.configure(state='normal' if ready and self.history_back else 'disabled')
        self.older.configure(state='normal' if ready and snapshot.get('history_has_older') else 'disabled')
        self.items={};rows=[];query=self.search.get().strip().casefold()
        for run in snapshot['history'] if ready else ():
            values,tag=activity_table_row(run,snapshot['scheduler']['observed'])
            if query in ' '.join(values).casefold():
                iid=str(run['run_id']);rows.append((iid,values,tag));self.items[iid]=dict(run_id=run['run_id'],view=run)
        self.update_table(self.tree,rows)

    def history_page(self,older):
        snapshot=self.snapshot
        if not snapshot or snapshot.get('history_before')!=self.history_before:return
        if older and snapshot['history'] and snapshot.get('history_has_older'):
            self.history_back.append(self.history_before);self.history_before=snapshot['history'][-1]['run_id']
        elif not older and self.history_back:self.history_before=self.history_back.pop()
        else:return
        self.render_history();self.application.request_presentation(force=True)

    def find_run(self,run_id):
        if not self.snapshot:return None
        return next((r for r in self.snapshot['active']+self.snapshot['history']+self.snapshot['verified'] if r['run_id']==run_id),None)

    def selection_changed(self,event=None,source=None):
        source=source or self.tree;selection=source.selection()
        if not selection:return
        run_id=int(selection[0])
        if run_id==self.selected_run and self.selected_issue is None:return
        self.selected_run=run_id;self.selected_issue=None;self.update_acknowledgment()
        if self.detail and self.detail_window.winfo_exists():self.detail.message(f'Loading run #{run_id}','Retrieving saved events and evidence.')
        self.application.request_presentation(force=True)

    def select_run(self,run_id,open_details=False):
        run=self.find_run(run_id)
        if not run:
            # Explicit TV navigation can target history outside the current page;
            # the existing reader can retrieve that ID directly without paging it in.
            self.selected_run=run_id;self.selected_issue=None
        else:
            tree=self.tree if self.tree.exists(str(run_id)) else self.active_tree if self.active_tree.exists(str(run_id)) else None
            if tree:tree.selection_set(str(run_id));tree.see(str(run_id))
            self.selected_run=run_id;self.selected_issue=None
        self.update_acknowledgment()
        if open_details:self.open_details()
        self.application.request_presentation(force=True)

    def open_row(self,event,tree):
        iid=tree.identify_row(event.y) if event else next(iter(tree.selection()),None)
        if iid:self.select_run(int(iid),open_details=True)

    def ensure_detail(self):
        if self.detail_window is None or not self.detail_window.winfo_exists():
            self.detail_window=tk.Toplevel(self.window);self.detail_window.title('Mini HQ - Run Details');self.detail_window.geometry('920x700')
            self.detail=RunDetailPanel(self.detail_window);self.detail.pack(fill='both',expand=True)
        self.detail_window.deiconify();self.detail_window.lift()

    def open_details(self):
        if self.selected_run is None and self.selected_issue is None:return
        self.ensure_detail()
        if self.selected_issue:self.issue_message()
        else:self.detail.message(f'Loading run #{self.selected_run}','Retrieving saved run, events and evidence.')
        self.application.request_presentation(force=True)

    def show_detail(self,detail,scheduler):
        if not self.detail_window or not self.detail_window.winfo_exists():return
        if detail and detail['view']['run_id']==self.selected_run:
            self.detail.show(detail,scheduler)
            if self.selected_issue:
                sections=list(self.detail.content)
                sections[0]='UNACKNOWLEDGED ATTENTION\n'+self.selected_issue['message']+'\nCreated: '+display_time(self.selected_issue['created_at'])+'\n\n'+sections[0]
                self.detail._sections(tuple(sections))

    def select_attention(self,open_details=False):
        if not self.snapshot or not self.snapshot['attention']:
            self.pending_attention=open_details;return
        self.selected_issue=self.snapshot['attention'][0];self.selected_run=self.selected_issue['run_id']
        if open_details:
            self.ensure_issues();self.issue_tree.selection_set(str(self.selected_issue['id']));self.issue_selected()
        self.update_acknowledgment()

    def ensure_issues(self):
        if self.issue_window is None or not self.issue_window.winfo_exists():
            self.issue_window=tk.Toplevel(self.window);self.issue_window.title('Mini HQ - Outstanding Issues');self.issue_window.geometry('860x460');self.issue_window.minsize(600,330)
            body=ttk.Frame(self.issue_window,padding=12);body.pack(fill='both',expand=True)
            self.issue_tree=self.make_table(body,('issue','run','message'),('Issue','Linked run','Message'),5,expand=True)
            self.issue_tree.bind('<Configure>',lambda e:self.fit_columns(self.issue_tree,e,(.1,.13,.77)))
            self.issue_tree.bind('<<TreeviewSelect>>',self.issue_selected)
            self.acknowledge=ttk.Button(body,text='Acknowledge selected issue (history retained)',command=self.acknowledge_selected,state='disabled');self.acknowledge.pack(anchor='w',pady=8)
            self.footnote=ttk.Label(body,text='Acknowledgment clears attention; execution history is retained.',wraplength=560,foreground='#a0b6c7');self.footnote.pack(anchor='w')
        self.render_issues();self.issue_window.deiconify();self.issue_window.lift()

    def render_issues(self):
        self.update_table(self.issue_tree,[(str(i['id']),(f"#{i['id']}",f"#{i['run_id']}" if i['run_id'] else '-',i['message']),'failed') for i in self.snapshot['attention']])

    def issue_selected(self,event=None):
        selected=self.issue_tree.selection()
        if not selected:return
        self.selected_issue=next((i for i in self.snapshot['attention'] if str(i['id'])==selected[0]),None)
        if not self.selected_issue:return
        self.selected_run=self.selected_issue['run_id'];self.ensure_detail();self.issue_message();self.update_acknowledgment()
        self.application.request_presentation(force=True)

    def issue_message(self):
        issue=self.selected_issue
        content=issue['message']+'\n\nCreated: '+display_time(issue['created_at'])
        content+='\n\nLoading linked run details...' if issue['run_id'] else '\n\nNo run is linked to this controller issue.'
        self.detail.message(f"Critical issue #{issue['id']}",content)

    def update_acknowledgment(self):
        if self.acknowledge and self.acknowledge.winfo_exists():
            self.acknowledge.configure(state='normal' if self.selected_issue and self.pending_ack is None else 'disabled')

    def acknowledge_selected(self):
        if not self.selected_issue or self.pending_ack is not None:return
        self.pending_ack=self.application.view_reader.executor.submit(self.application.store.acknowledge,self.selected_issue['id'])
        self.update_acknowledgment();self.application.request_presentation(force=True)
