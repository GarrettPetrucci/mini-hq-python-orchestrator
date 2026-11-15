"""Tk desktop room and a separate operations window."""
import json
import gc
import time
import tkinter as tk
from tkinter import ttk, messagebox
from tkinter.scrolledtext import ScrolledText
from PIL import ImageTk
from .config import ROOT, save_app, validate_period,load_operations
from .department_catalog import display_number
from .scene import RoomRenderer, tv_hit, hotspot_hit
from .monitoring import tv_from_snapshot,progress_label,department_rows
from .activity_ui import PresentationReader,ActivityCenter
from .npc import Employee,AnimatedSprite,EmoteSprite
from .periods import update_display_period


COLORS = {'bg': '#0c1420', 'panel': '#152332', 'text': '#dbe7ef', 'muted': '#a0b6c7',
          'accent': '#89e0c2', 'error': '#ff9e98'}


def status_rows(store, workflows, mode,operations=None):
    return department_rows(store,workflows,mode,operations if operations is not None else load_operations())


class Application:
    def __init__(self, root, app, workflows, controller, store, project_root=ROOT):
        self.root, self.app, self.workflows = root, app, workflows
        self.controller, self.store, self.project_root = controller, store, project_root
        update_display_period(self.app)
        self.tv_epoch=time.monotonic();self.tv_signature=None
        self.renderer = RoomRenderer(project_root, app)
        # Cyclic GC can otherwise finalize old Tk variables on a reader thread.
        # Refcounting stays normal; collect cycles explicitly on Tk's thread.
        self.gc_was_enabled=gc.isenabled()
        gc.disable()
        self.last_gc=time.monotonic()
        self.dashboard = None
        self.settings = None
        self.operations_board = None
        self.activity_center = None
        self.presentation = None
        self.view_reader=PresentationReader(store,list(controller.operations.values()),app,controller)
        self.last_view_request=0
        self.view_dirty=True
        self.automation_copy=tk.StringVar(root,value='2001 automation: loading · controller health unobserved')
        self.last_table_second = None
        self.selected_run = None
        self.legacy_plan_visible=False
        self.last_revision = None
        self.render_key = None
        self.resize_callback = None
        self.closing = False
        self._style()
        root.title('Mini HQ')
        root.geometry('%dx%d' % tuple(app['window_size']))
        root.minsize(480, 300)
        root.configure(bg=COLORS['bg'])
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.canvas = tk.Canvas(root, bg=COLORS['bg'], highlightthickness=0)
        self.canvas.pack(fill='both', expand=True)
        self.room_item = self.canvas.create_image(0, 0, anchor='nw')
        self.npc=None
        self.npc_callback=None
        self.npc_photo_source=None
        if app.get('small_abby',{}).get('enabled',False):
            self.npc=Employee(app['small_abby'])
            self.npc_sprite=AnimatedSprite(project_root,app['small_abby'],app['reference_size'])
            self.npc_item=self.canvas.create_image(0,0,anchor='s',tags=('small_abby',))
            self.emote_sprite=EmoteSprite(project_root,app['small_abby']['emotes'],app['reference_size'])
            self.emote_item=self.canvas.create_image(0,0,anchor='s',state='hidden',tags=('employee_emote',))
            self.emote_photo_source=None
            self.npc_last_tick=time.monotonic()
            self.npc_callback=root.after(100,self._npc_tick)
        self.canvas.bind('<Configure>', self._resize)
        self.canvas.bind('<Button-1>', self._room_click)
        self.canvas.bind('<Motion>', self._hover)
        root.bind('<Map>', lambda event: self.render(force=True))
        toolbar = ttk.Frame(root, padding=(8, 3))
        toolbar.pack(fill='x')
        ttk.Label(toolbar, text='MINI HQ', foreground=COLORS['accent']).pack(side='left')
        ttk.Button(toolbar, text='Legacy', command=self.open_dashboard).pack(side='right', padx=2)
        ttk.Button(toolbar, text='Activity', command=self.open_activity).pack(side='right', padx=2)
        ttk.Button(toolbar, text='Settings', command=self.open_settings).pack(side='right', padx=2)
        ttk.Button(toolbar, text='Refresh', command=self.inspect_all).pack(side='right', padx=2)
        ttk.Button(toolbar, text='Demo', command=lambda: self.open_dashboard('demo')).pack(side='right', padx=2)
        self.poll_callback=self.root.after(250, self._poll)

    def _style(self):
        style = ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('.', background=COLORS['bg'], foreground=COLORS['text'], font=('Segoe UI', 9))
        style.map('.', background=[('pressed','#315561'),('active','#294455')],
            foreground=[('disabled',COLORS['muted']),('pressed',COLORS['text']),('active',COLORS['text'])])
        style.configure('TButton', padding=(7, 4), background=COLORS['panel'])
        style.map('TButton', background=[('pressed','#315561'),('active', '#294455')])
        style.configure('TEntry', fieldbackground=COLORS['panel'], foreground=COLORS['text'])
        style.configure('TCombobox', fieldbackground=COLORS['panel'], foreground=COLORS['text'],arrowcolor=COLORS['text'])
        style.map('TCombobox', background=[('pressed','#315561'),('active','#294455')],fieldbackground=[('readonly', COLORS['panel'])], foreground=[('readonly', COLORS['text'])])
        style.configure('Treeview', background=COLORS['panel'], fieldbackground=COLORS['panel'], foreground=COLORS['text'], rowheight=27)
        style.configure('Treeview.Heading', background='#213447', foreground=COLORS['text'])
        style.map('Treeview', background=[('selected', '#315561')])
        style.configure('TNotebook.Tab', background=COLORS['panel'], padding=(12, 6))
        style.map('TNotebook.Tab', background=[('selected', '#315561')])

    def _resize(self, event):
        if self.resize_callback:
            self.root.after_cancel(self.resize_callback)
        def finish_resize():
            self.resize_callback=None
            self.render(force=True)
        self.resize_callback = self.root.after(80, finish_resize)

    def render(self, force=False):
        if self.root.state() in ('iconic','withdrawn') or self.closing:
            return
        size = (max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height()))
        clock=time.monotonic()
        signature=(tuple(i['id'] for i in self.presentation['attention']),tuple(r['run_id'] for r in self.presentation.get('recent_successes',[])),tuple(r['run_id'] for r in self.presentation['active'])) if self.presentation else None
        if signature!=self.tv_signature:self.tv_signature=signature;self.tv_epoch=clock
        age=clock-self.tv_epoch
        model=tv_from_snapshot(self.presentation,page=int(age//5.5)) if self.presentation else dict(
            header='LOADING ACTIVITY',kind='loading',entries=[],animate=False,health='Controller health unobserved')
        model['fade']=round(min(1,(age%5.5)/.35),2) if model.get('kind')!='running' else 1
        self.current_tv_model=model
        frame=int(clock/0.8)%10 if model['animate'] else 0
        period=dict(season=self.app['season'],week=self.app['week'])
        key=(size,json.dumps(model,sort_keys=True),tuple(period.values()),frame)
        if force or key != self.render_key:
            self.photo = ImageTk.PhotoImage(self.renderer.render(size,model,period=period,animation_frame=frame), master=self.root)
            self.canvas.itemconfigure(self.room_item, image=self.photo)
            self.render_key = key
        self._position_npc()

    def _position_npc(self):
        if self.npc is None:
            return
        viewport=(max(1,self.canvas.winfo_width()),max(1,self.canvas.winfo_height()))
        image,feet=self.npc_sprite.project(self.renderer.original.size,viewport,self.npc.position,self.npc.bob,
            state=self.npc.animation_state,seconds=self.npc.animation_time,
            walk_phase=self.npc.walk_phase)
        if image is not self.npc_photo_source:
            self.npc_photo=ImageTk.PhotoImage(image,master=self.root)
            self.npc_photo_source=image
            self.canvas.itemconfigure(self.npc_item,image=self.npc_photo)
        self.canvas.coords(self.npc_item,*feet)
        if self.npc.emote:
            image,anchor=self.emote_sprite.project(self.renderer.original.size,viewport,self.npc.position,
                self.app['small_abby']['height'],self.npc.emote)
            if image is not self.emote_photo_source:
                self.emote_photo=ImageTk.PhotoImage(image,master=self.root);self.emote_photo_source=image
                self.canvas.itemconfigure(self.emote_item,image=self.emote_photo)
            self.canvas.coords(self.emote_item,*anchor);self.canvas.itemconfigure(self.emote_item,state='normal')
        else:self.canvas.itemconfigure(self.emote_item,state='hidden')

    def _npc_tick(self):
        if self.closing or self.npc is None:
            return
        now=time.monotonic()
        elapsed=now-self.npc_last_tick
        self.npc_last_tick=now
        if self.root.state() in ('iconic','withdrawn'):
            self.npc_callback=self.root.after(500,self._npc_tick)
            return
        self.npc.advance(elapsed)
        self._position_npc()
        # Cached sprite updates only; all office props remain static.
        self.npc_callback=self.root.after(33 if self.npc.moving else 125,self._npc_tick)

    def _hit(self, event):
        return tv_hit(self.app, self.renderer.original.size,
                      (self.canvas.winfo_width(), self.canvas.winfo_height()), event.x, event.y)

    def _room_click(self, event):
        if self._hit(event):
            model=getattr(self,'current_tv_model',{})
            self.open_activity(run_id=model.get('primary_run_id'),attention=bool(model.get('attention')) and model.get('primary_run_id') is None)
        elif self._board_hit(event):
            self.open_operations_board()

    def _board_hit(self,event):
        return hotspot_hit(self.app,'postit_board',self.renderer.original.size,
            (self.canvas.winfo_width(),self.canvas.winfo_height()),event.x,event.y)

    def open_attention(self):
        self.open_activity(attention=True)

    def open_activity(self,run_id=None,attention=False):
        if self.activity_center and self.activity_center.window.winfo_exists():
            self.activity_center.window.deiconify()
            self.activity_center.window.lift()
        else:
            self.activity_center=ActivityCenter(self)
        if attention:
            self.activity_center.select_attention()
        elif run_id is not None:
            self.activity_center.select_run(run_id)
        self.request_presentation(force=True)

    def request_presentation(self,force=False):
        self.view_dirty=self.view_dirty or force
        board=self.operations_board;detail=getattr(board,'detail',None)
        windows=[self.root]+[view.window for view in (board,self.activity_center,detail) if view]
        if self.activity_center:windows += [w for w in (self.activity_center.detail_window,self.activity_center.issue_window) if w]
        visible=any(window.winfo_exists() and window.state() not in ('iconic','withdrawn') for window in windows)
        if self.closing or (not self.view_dirty and time.monotonic()-self.last_view_request<(1 if visible else 5)):
            return
        center=self.activity_center
        selected=center.selected_run if center and center.window.winfo_exists() else None
        board=self.operations_board
        detail=getattr(board,'detail',None)
        board_visible=board and board.window.winfo_exists() and (board.window.state() not in ('iconic','withdrawn') or
            (detail and detail.window.winfo_exists() and detail.window.state() not in ('iconic','withdrawn')))
        board_request=board.request_state() if board_visible else None
        legacy=self.legacy_selection() if self.dashboard and self.dashboard.winfo_exists() and self.dashboard.state() not in ('iconic','withdrawn') else None
        history_before=center.history_before if center and center.window.winfo_exists() else None
        if self.view_reader.request(selected,board_request,legacy,history_before):
            self.last_view_request=time.monotonic()
            self.view_dirty=False

    def open_operations_board(self):
        if self.operations_board and self.operations_board.window.winfo_exists():
            self.operations_board.window.deiconify()
            self.operations_board.window.lift()
            self.operations_board.refresh()
        else:
            from .operations_ui import OperationsBoard
            self.operations_board=OperationsBoard(self)
        self.request_presentation(force=True)

    def _hover(self, event):
        self.canvas.configure(cursor='hand2' if self._hit(event) or self._board_hit(event) else '')

    def _poll(self):
        if self.closing:
            return
        try:
            result=self.view_reader.poll()
            if result:
                current_period=(self.app.get('display_period_mode','automatic'),self.app.get('season'),self.app.get('week'))
                if result.get('display_period_input')==current_period:
                    self.app.update(result.get('display_period') or {})
                self.presentation=result['snapshot']
                scheduler=self.presentation['scheduler']
                self.automation_copy.set(scheduler['summary']+'\n'+scheduler['next_label'])
                revision=self.presentation['revision']
                self.last_revision=revision
                center=self.activity_center
                if center and center.window.winfo_exists():
                    center.refresh(self.presentation)
                    center.show_detail(result['detail'],scheduler)
                    if center.selected_run is None and center.selected_issue is None:
                        if self.presentation['attention']:
                            center.select_attention()
                        else:
                            primary=tv_from_snapshot(self.presentation).get('primary_run_id')
                            if primary is not None:center.select_run(primary)
                board=self.operations_board
                if board and board.window.winfo_exists() and result['board'] and result['board']==board.request_state():
                    board.apply_snapshot(result['board_view'])
                if result['legacy'] and self.dashboard and self.dashboard.winfo_exists() and result['legacy']['selection']==self.legacy_selection():
                    self.apply_dashboard(result['legacy'])
        except Exception as exc:
            self.automation_copy.set('Activity unavailable · controller health unobserved: '+str(exc))
            # Retain known outstanding attention even if a read fails.
            if self.presentation:
                self.presentation['scheduler']=dict(self.presentation['scheduler'],observed=False,health='Activity read unavailable',next_eligibility=None,
                    next_label='Next eligibility unconfirmed',summary='Controller health unobserved')
            if self.activity_center and self.activity_center.window.winfo_exists():
                self.activity_center.health.configure(text='Activity read unavailable · controller health unobserved')
        # Only the tiny screen changes during indeterminate work; resized artwork is cached.
        self.render()
        self.request_presentation()
        if time.monotonic()-self.last_gc>10:
            gc.collect()
            self.last_gc=time.monotonic()
        self.poll_callback=self.root.after(100, self._poll)

    def _parameters(self):
        if self.dashboard and self.dashboard.winfo_exists():
            return validate_period(dict(season=self.season.get(), week=self.week.get()))
        return dict(season=self.app['season'], week=self.app['week'])

    def inspect_all(self):
        try:
            parameters = self._parameters()
            for operation in self.controller.operations.values():
                self.controller.submit(operation['id'], 'read_only', parameters)
        except (ValueError, PermissionError) as exc:
            messagebox.showerror('Inspection', str(exc), parent=self.root)

    def open_dashboard(self, mode=None):
        if self.dashboard and self.dashboard.winfo_exists():
            if mode:
                self.mode.set(mode)
                self.refresh_dashboard()
            self.dashboard.deiconify()
            self.dashboard.lift()
            return
        window = self.dashboard = tk.Toplevel(self.root)
        window.title('Mini HQ — Operations')
        window.geometry('1050x760')
        window.minsize(800, 600)
        window.configure(bg=COLORS['bg'])
        body = ttk.Frame(window, padding=14)
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='OPERATIONS', font=('Segoe UI', 18, 'bold')).pack(anchor='w')
        ttk.Button(body,text='Department Operations Board',command=self.open_operations_board).pack(anchor='e')
        ttk.Label(body, text='DEMO = simulation  •  READ ONLY = saved-output authentication  •  REAL 2001 = post-it board',
                  foreground=COLORS['accent']).pack(anchor='w', pady=(0, 10))
        controls = ttk.Frame(body)
        controls.pack(fill='x')
        self.mode = tk.StringVar(value=mode or 'read_only')
        ttk.Label(controls, text='Mode').pack(side='left')
        combo = ttk.Combobox(controls, textvariable=self.mode, values=('read_only', 'demo', 'real'), width=12, state='readonly')
        combo.pack(side='left', padx=6)
        combo.bind('<<ComboboxSelected>>', lambda e: self.refresh_dashboard())
        self.season, self.week = tk.StringVar(value=str(self.app['season'])), tk.StringVar(value=str(self.app['week']))
        for title, variable, width in [('Season', self.season, 7), ('Week', self.week, 4)]:
            ttk.Label(controls, text=title).pack(side='left', padx=(8, 2))
            ttk.Entry(controls, textvariable=variable, width=width).pack(side='left')
        ttk.Button(controls, text='Inspect all', command=self.inspect_all).pack(side='right')
        self.worker_tree = ttk.Treeview(body, columns=('name', 'state', 'message'), show='headings', height=6, selectmode='browse')
        for column, title, width in [('name','Workflow',190), ('state','State',180), ('message','Latest event',530)]:
            self.worker_tree.heading(column, text=title)
            self.worker_tree.column(column, width=width, minwidth=100)
        self.worker_tree.pack(fill='x', pady=10)
        self.worker_tree.bind('<<TreeviewSelect>>', lambda e: self._workflow_details())
        actions = ttk.Frame(body)
        actions.pack(fill='x')
        ttk.Button(actions, text='Inspect selected', command=self._inspect_selected).pack(side='left', padx=(0, 6))
        self.outcome = tk.StringVar(value='success')
        ttk.Label(actions, text='Demo outcome').pack(side='left')
        ttk.Combobox(actions, textvariable=self.outcome, values=('success', 'failure', 'approval'), state='readonly', width=10).pack(side='left', padx=6)
        ttk.Button(actions, text='Run demo', command=self._demo).pack(side='left')
        self.with_dependency = tk.BooleanVar(value=False)
        ttk.Checkbutton(actions, text='Website demo requests rankings', variable=self.with_dependency).pack(side='left', padx=6)
        ttk.Button(actions, text='View execution plan', command=self._plan).pack(side='right')
        ttk.Label(body, text='Run history — select a run to inspect progress, errors, stdout/stderr and log location',
                  foreground=COLORS['muted']).pack(anchor='w', pady=(12, 4))
        run_frame = ttk.Frame(body)
        run_frame.pack(fill='x')
        self.run_tree = ttk.Treeview(run_frame, columns=('id', 'mode', 'worker', 'state', 'progress', 'created'), show='headings', height=5)
        for column, title, width in [('id','#',45), ('mode','Mode',90), ('worker','Workflow',180), ('state','State',180), ('progress','Progress',70), ('created','Started (UTC)',220)]:
            self.run_tree.heading(column, text=title)
            self.run_tree.column(column, width=width, minwidth=40)
        scrollbar = ttk.Scrollbar(run_frame, orient='vertical', command=self.run_tree.yview)
        self.run_tree.configure(yscrollcommand=scrollbar.set)
        self.run_tree.pack(side='left', fill='x', expand=True)
        scrollbar.pack(side='right', fill='y')
        self.run_tree.bind('<<TreeviewSelect>>', lambda e: self._select_run())
        approvals = ttk.Frame(body)
        approvals.pack(fill='x', pady=5)
        ttk.Button(approvals, text='Approve selected demo', command=lambda: self._approve(True)).pack(side='left')
        ttk.Button(approvals, text='Reject selected demo', command=lambda: self._approve(False)).pack(side='left', padx=6)
        ttk.Label(approvals, text='Real actions: post-it board · other adapters remain guarded', foreground=COLORS['muted']).pack(side='right')
        tabs = ttk.Notebook(body)
        tabs.pack(fill='both', expand=True, pady=(5, 0))
        self.details = self._text_tab(tabs, 'Details / logs')
        self.verified = self._text_tab(tabs, 'Last inspection / verified output')
        self.activity = self._text_tab(tabs, 'Activity / errors')
        self.schedule_text = self._text_tab(tabs, 'Schedules / missed slots')
        self.refresh_dashboard()

    def _text_tab(self, notebook, name):
        frame = ttk.Frame(notebook)
        notebook.add(frame, text=name)
        text = ScrolledText(frame, wrap='word', background=COLORS['panel'], foreground=COLORS['text'],
                            insertbackground=COLORS['text'], font=('Consolas', 10), relief='flat', padx=10, pady=8)
        text.pack(fill='both', expand=True)
        text.configure(state='disabled')
        return text

    @staticmethod
    def _replace(widget, content):
        if getattr(widget,'_hq_content',None)==content:
            return
        position = widget.yview()
        widget.configure(state='normal')
        widget.delete('1.0', 'end')
        widget.insert('1.0', content)
        widget.configure(state='disabled')
        widget.yview_moveto(position[0])
        widget._hq_content=content

    def legacy_selection(self):
        try:
            parameters=self._parameters()
        except ValueError:
            parameters=None
        return dict(mode=self.mode.get(),workflow=self._selected_workflow(),parameters=parameters,run_id=self.selected_run)

    def refresh_dashboard(self):
        self.request_presentation(force=True)

    def apply_dashboard(self,data):
        for workflow, name, state, message in data['workers']:
            values = (name, state, message)
            if self.worker_tree.exists(workflow):
                self.worker_tree.item(workflow, values=values)
            else:
                self.worker_tree.insert('', 'end', iid=workflow, values=values)
        if not self.worker_tree.selection():
            self.worker_tree.selection_set(self.workflows[0]['id'])
        runs = data['runs']
        identifiers = {str(r['id']) for r in runs}
        for item in self.run_tree.get_children():
            if item not in identifiers:
                self.run_tree.delete(item)
        for index, run in enumerate(runs):
            operation=self.controller.operations.get(run.get('operation_id'))
            label=f"#{display_number(operation)} {operation['short_name']}" if operation else run['workflow']+' (legacy)'
            values = (run['id'], run['mode'], label, run['state'], progress_label(run), run['created_at'])
            if self.run_tree.exists(str(run['id'])):
                self.run_tree.item(str(run['id']), values=values)
            else:
                self.run_tree.insert('', index, iid=str(run['id']), values=values)
        events = data['events']
        self._replace(self.activity, '\n\n'.join(f"{e['timestamp']} [{e['mode'] or 'system'}] {e['workflow'] or ''} {e['level']} {e['state'] or ''}\n{e['message']}" for e in events))
        schedules = data['schedules']
        slots = data['slots']
        self._replace(self.schedule_text, self.automation_copy.get()+'\n'
                      '2001 policy: Tuesday 09:00 America/New_York; source validation required.\n'
                      'Generic demo/read-only intervals below are separate; missed intervals are not caught up.\n'
                      'Other operations retain their existing production restrictions.\n\n' + json.dumps(dict(schedules=schedules, slots=slots), indent=2))
        self._replace(self.verified,json.dumps(data['evidence'],indent=2,ensure_ascii=False))
        if not self.legacy_plan_visible:
            self._replace(self.details,json.dumps(data['detail'],indent=2,ensure_ascii=False))

    def _selected_workflow(self):
        selected = self.worker_tree.selection()
        return selected[0] if selected else self.workflows[0]['id']

    def _workflow_details(self):
        self.legacy_plan_visible=False
        self.request_presentation(force=True)

    def _select_run(self):
        selected = self.run_tree.selection()
        if selected:
            self.selected_run = int(selected[0])
            self._show_run(self.selected_run)

    def _show_run(self, run_id):
        self.selected_run=run_id
        self.legacy_plan_visible=False
        self.request_presentation(force=True)

    def _inspect_selected(self):
        try:
            self.controller.submit(self._selected_workflow(), 'read_only', self._parameters())
            self.mode.set('read_only')
            self.refresh_dashboard()
        except (ValueError, PermissionError) as exc:
            messagebox.showerror('Inspection', str(exc), parent=self.dashboard)

    def _demo(self):
        try:
            parameters = dict(self._parameters(), outcome=self.outcome.get(), rankings_requested=self.with_dependency.get())
            self.controller.submit(self._selected_workflow(), 'demo', parameters)
            self.mode.set('demo')
            self.refresh_dashboard()
        except (ValueError, PermissionError) as exc:
            messagebox.showerror('Demo', str(exc), parent=self.dashboard)

    def _approve(self, approved):
        try:
            if not self.selected_run:
                raise ValueError('Select a pending demo run first')
            self.controller.approve(self.selected_run, approved)
            self.refresh_dashboard()
        except (ValueError, PermissionError) as exc:
            messagebox.showinfo('Demo approval', str(exc), parent=self.dashboard)

    def _plan(self):
        try:
            parameters = dict(self._parameters(), phase='WEDNESDAY')
            workflow = self.controller.workflows[self._selected_workflow()]
            plans = [self.controller.production.plan(workflow['id'], entry['action'], parameters) for entry in workflow['entrypoints']]
            self.selected_run = None
            self.legacy_plan_visible=True
            self._replace(self.details, 'DISABLED PRODUCTION PLANS — discovery only; no command executed\n'
                          'Example injury phase: WEDNESDAY; current open phase must be validated at execution.\n\n' + json.dumps(plans, indent=2))
        except (ValueError, KeyError) as exc:
            messagebox.showerror('Execution plan', str(exc), parent=self.dashboard)

    def open_settings(self):
        if self.settings and self.settings.winfo_exists():
            self.settings.deiconify()
            self.settings.lift()
            return
        window = self.settings = tk.Toplevel(self.root)
        window.title('Mini HQ — Settings')
        window.geometry('780x740')
        window.configure(bg=COLORS['bg'])
        frame = ttk.Frame(window, padding=18)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='APPLICATION SETTINGS', font=('Segoe UI', 15, 'bold')).pack(anchor='w', pady=(0, 12))
        if hasattr(self,'background_host'):
            ttk.Button(frame,text='Start with Windows settings...',command=self.background_host.open_startup).pack(anchor='e')
        period_mode=tk.StringVar(window,value=self.app.get('display_period_mode','automatic'))
        ttk.Label(frame,text='Display period: automatic follows the producer NFL calendar; manual retains historical selection.').pack(anchor='w')
        ttk.Combobox(frame,textvariable=period_mode,values=('automatic','manual'),state='readonly').pack(anchor='w')
        variables = {}
        for key, label in [('source_project','Source project (read-only)'), ('source_interpreter','Source Python interpreter'),
                           ('season','Default season'), ('week','Default week')]:
            ttk.Label(frame, text=label).pack(anchor='w')
            variable = variables[key] = tk.StringVar(value=str(self.app[key]))
            ttk.Entry(frame, textvariable=variable).pack(fill='x', pady=(2, 8))
        def save():
            try:
                values = validate_period({k: v.get() for k,v in variables.items()})
                self.app.update(values,display_period_mode=period_mode.get())
                update_display_period(self.app)
                save_app(self.app, self.project_root)
                self.render(force=True)
                if self.dashboard and self.dashboard.winfo_exists():
                    self.season.set(str(self.app['season'])); self.week.set(str(self.app['week']))
                if self.operations_board and self.operations_board.window.winfo_exists():
                    self.operations_board.refresh()
                messagebox.showinfo('Settings', 'Saved. New inspections use these paths and default period.', parent=window)
            except (OSError, ValueError) as exc:
                messagebox.showerror('Settings', str(exc), parent=window)
        ttk.Button(frame, text='Save application settings', command=save).pack(anchor='w')
        ttk.Separator(frame).pack(fill='x', pady=14)
        ttk.Label(frame, text='PERMITTED SCHEDULES', foreground=COLORS['accent']).pack(anchor='w')
        ttk.Label(frame,textvariable=self.automation_copy,foreground=COLORS['muted'],wraplength=720).pack(anchor='w')
        ttk.Label(frame, text='Separate generic intervals below: demo / read-only only · No catch-up · Eastern weekdays').pack(anchor='w')
        schedule_labels={f"{display_number(op)} · {op['name']}":op['id'] for op in self.controller.operations.values()}
        schedule_labels.update({f"Department · {w['name']} (legacy)":w['id'] for w in self.workflows})
        workflow_var = tk.StringVar(value=next(iter(schedule_labels)))
        ttk.Combobox(frame, textvariable=workflow_var, values=list(schedule_labels), state='readonly',width=49).pack(anchor='w', pady=5)
        enabled, mode = tk.BooleanVar(value=False), tk.StringVar(value='read_only')
        interval, days = tk.StringVar(value='60'), tk.StringVar(value='0,1,2,3,4,5,6')
        row = ttk.Frame(frame)
        row.pack(fill='x')
        ttk.Checkbutton(row, text='Enabled', variable=enabled).pack(side='left')
        ttk.Combobox(row, textvariable=mode, values=('read_only','demo'), state='readonly', width=12).pack(side='left', padx=6)
        ttk.Label(row, text='Every minutes').pack(side='left')
        ttk.Entry(row, textvariable=interval, width=7).pack(side='left', padx=6)
        ttk.Label(row, text='Days (Mon=0)').pack(side='left')
        ttk.Entry(row, textvariable=days, width=15).pack(side='left', padx=6)
        def load_schedule(*args):
            target=schedule_labels[workflow_var.get()]
            table,key=('operation_schedules','operation_id') if target in self.controller.operations else ('schedules','workflow')
            saved = json.loads(self.store.rows(f'SELECT config FROM {table} WHERE {key}=?', (target,))[0]['config'])
            enabled.set(saved['enabled']); mode.set(saved['mode']); interval.set(str(saved['interval_minutes']))
            days.set(','.join(map(str,saved['weekdays'])))
        workflow_var.trace_add('write', load_schedule)
        load_schedule()
        def save_schedule():
            try:
                self.controller.save_schedule(schedule_labels[workflow_var.get()], dict(enabled=enabled.get(), mode=mode.get(),
                    interval_minutes=int(interval.get()), weekdays=[int(d.strip()) for d in days.get().split(',')]))
                messagebox.showinfo('Schedules', 'Generic safe-mode interval saved. 2001 production automation is separate.', parent=window)
            except (ValueError, PermissionError) as exc:
                messagebox.showerror('Schedules', str(exc), parent=window)
        ttk.Button(frame, text='Save selected schedule', command=save_schedule).pack(anchor='w', pady=10)
        ttk.Label(frame, text='TV geometry and replaceable artwork: config/app.json\nAll Mini HQ metadata and logs: runtime/\nSmall Abby: visual-only NPC (2001–2002). Run Data Operations from the Operations Board.', foreground=COLORS['muted'],wraplength=720).pack(anchor='w')

    def close(self):
        if self.closing:
            return
        self.closing = True
        if not self.controller.shutdown():
            self.closing = False
            self.root.after(200, self.close)
            return
        for callback in (self.resize_callback,self.poll_callback,self.npc_callback):
            if callback:
                try:
                    self.root.after_cancel(callback)
                except tk.TclError:
                    pass
        self.view_reader.close()
        self.root.destroy()
        gc.collect()
        if self.gc_was_enabled:
            gc.enable()
