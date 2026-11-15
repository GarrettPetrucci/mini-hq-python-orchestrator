"""Compact Operations Board over Stage 1's shared background presentation reader."""
import tkinter as tk
import time
import os
from pathlib import Path
from tkinter import ttk,messagebox,simpledialog
from tkinter.scrolledtext import ScrolledText
from concurrent.futures import ThreadPoolExecutor
from .activity_ui import RunDetailPanel
from .board_runtime import runtime_cells
from .monitoring import display_time,assigned_employee
from .department_catalog import board_operations, display_number, DEPARTMENTS, PENDING_ID
from .board_presenter import SectionCards,board_sections,board_context_label,NAVY,PANEL,AMBER,MINT,CORAL,MUTED


class OperationsBoard:
    """Production summary and Run actions, with cached local execution timers."""
    columns=('number','process','employee','last_ran','run_time','previous_run_time','next_run','status','run')
    def __init__(self,application):
        self.application=application
        self.operations=board_operations(application.controller.operations.values())
        self.registry={op['id']:op for op in self.operations};self.pending_selection=self.operations[0]['id']
        self.rows={};self.payload=None;self.detail=None;self.sort_key='number';self.reverse=False;self.run_buttons={};self.pending_submit=None;self.fit_width=None
        self.runtime_observed_monotonic=time.monotonic();self.runtime_callback=None
        self.window=tk.Toplevel(application.root);self.window.title('Mini HQ - Operations Board')
        self.window.geometry('1480x700');self.window.minsize(680,430);self.window.protocol('WM_DELETE_WINDOW',self.close)
        body=ttk.Frame(self.window,padding=14);body.pack(fill='both',expand=True)
        header=ttk.Frame(body);header.pack(fill='x',pady=(0,10))
        ttk.Label(header,text='OPERATIONS BOARD',foreground=AMBER,font=('Segoe UI',18,'bold')).pack(side='left')
        self.period_label=ttk.Label(header,foreground=MUTED,font=('Segoe UI',10))
        self.period_label.pack(side='right')
        filters=ttk.Frame(body);filters.pack(fill='x',pady=(0,8))
        ttk.Label(filters,text='Department').pack(side='left')
        self.department=tk.StringVar(self.window,value='All departments')
        self.department_filter=ttk.Combobox(filters,textvariable=self.department,
            values=('All departments',*DEPARTMENTS.values()),state='readonly',width=27)
        self.department_filter.pack(side='left',padx=8)
        self.show_inactive=tk.BooleanVar(self.window,value=False)
        ttk.Checkbutton(filters,text='Show inactive',variable=self.show_inactive,command=self.render_index).pack(side='left')
        self.department.trace_add('write',lambda *a:self.render_index())
        controls=ttk.Frame(body);controls.pack(fill='x',pady=(0,10))
        ttk.Label(controls,text='Search').pack(side='left');self.search=tk.StringVar(self.window)
        ttk.Entry(controls,textvariable=self.search,width=30).pack(side='left',padx=8)
        self.manual_season=application.app['season']
        self.manual_week=tk.StringVar(self.window,value=f"{self.manual_season} Week {application.app['week']}")
        ttk.Label(controls,text='Reporting week').pack(side='left',padx=(12,4))
        self.manual_week_selector=ttk.Combobox(controls,textvariable=self.manual_week,
            values=tuple(f'{self.manual_season} Week {week}' for week in range(1,19)),state='readonly',width=16)
        self.manual_week_selector.pack(side='left')
        self.details_button=ttk.Button(controls,text='View Details',command=self.open_details)
        self.details_button.pack(side='right')
        table=ttk.Frame(body);table.pack(fill='both',expand=True)
        style=ttk.Style(self.window);style.configure('BoardTable.Treeview',rowheight=50,font=('Segoe UI',10))
        style.configure('BoardTable.Treeview.Heading',font=('Segoe UI',10,'bold'))
        self.tree=ttk.Treeview(table,columns=self.columns,show='headings',selectmode='browse',style='BoardTable.Treeview')
        for key,label in zip(self.columns,('#','Process','Employee','Last Ran','Run Time','Previous Run Time','Next Run','Status','Run')):
            anchor='w' if key in ('process','employee','last_ran','next_run') else 'center'
            self.tree.heading(key,text=label,anchor=anchor,command=lambda k=key:self.sort(k));self.tree.column(key,minwidth=35,width=100,anchor=anchor)
        def scroll_rows(*args):self.tree.yview(*args);self.place_run_buttons()
        scroll=ttk.Scrollbar(table,orient='vertical',command=scroll_rows)
        horizontal=ttk.Scrollbar(table,orient='horizontal',command=self.tree.xview);horizontal.pack(side='bottom',fill='x')
        def shifted(*args):horizontal.set(*args);self.window.after_idle(self.place_run_buttons)
        def scrolled(*args):scroll.set(*args);self.window.after_idle(self.place_run_buttons)
        self.tree.configure(yscrollcommand=scrolled,xscrollcommand=shifted);scroll.pack(side='right',fill='y');self.tree.pack(fill='both',expand=True)
        for tag,color in [('verified',MINT),('failed',CORAL),('active','#7cbfff'),('neutral',MUTED)]:self.tree.tag_configure(tag,foreground=color)
        self.tree.tag_configure('odd',background=PANEL)
        self.tree.tag_configure('department',foreground=AMBER,background=PANEL,font=('Segoe UI',10,'bold'))
        self.run_feedback=tk.StringVar(self.window,value='Run opens the existing confirmation and phase selection. Times Eastern.')
        ttk.Label(body,textvariable=self.run_feedback,foreground=MUTED).pack(anchor='w',pady=(8,0))
        self.search.trace_add('write',lambda *a:self.render_index())
        self.tree.bind('<<TreeviewSelect>>',self.selection_changed)
        self.tree.bind('<ButtonRelease-1>',self.run_cell)
        self.tree.bind('<Double-1>',self.double_click);self.tree.bind('<Return>',lambda e:self.open_details())
        self.tree.bind('<Configure>',self.resize)
        self.tree.bind('<MouseWheel>',lambda e:self.window.after_idle(self.place_run_buttons),add='+')
        self.tree.bind('<B1-Motion>',lambda e:self.window.after_idle(self.place_run_buttons),add='+')
        self.tree.bind('<ButtonRelease-1>',lambda e:self.window.after_idle(self.place_run_buttons),add='+')
        self.window.bind('<Destroy>',self.runtime_destroyed,add='+')
        self.manual_week.trace_add('write',lambda *a:self.period_changed())
        self.render_index();self.tree.selection_set(self.pending_selection);self.refresh()
        self.runtime_callback=self.window.after(1000,self.runtime_tick)

    def selected(self):return self.pending_selection

    def choose(self,identifier):
        if identifier not in self.registry:return
        self.pending_selection=identifier
        if identifier not in self.tree.get_children():
            self.search.set('');self.department.set('All departments')
            if self.registry[identifier]['inactive']:self.show_inactive.set(True)
            self.render_index()
        self.tree.selection_set(identifier);self.tree.see(identifier)
        self.application.request_presentation(force=True)

    def selection_changed(self,event=None):
        selection=self.tree.selection()
        valid=bool(selection and selection[0] in self.registry)
        self.details_button.configure(state='normal' if valid else 'disabled')
        if selection and not valid:self.tree.selection_remove(*selection)
        if valid and selection[0]!=self.pending_selection:self.choose(selection[0])

    def run_cell(self,event):
        identifier=self.tree.identify_row(event.y)
        if self.tree.identify_column(event.x)=='#9' and identifier in self.registry:
            self.run_operation(identifier)
            return 'break'

    def run_operation(self,identifier):
        if self.pending_submit is not None:return
        op=self.registry[identifier]
        from .operation_runner import VISUAL_FULL, manual_visual_plan
        visual=op['display_number'] in VISUAL_FULL
        if not visual and (op.get('production_enabled') is not True or op['display_number'] not in ('2001','2002','2003','2004','2005','2006','2007')):return
        # Capture the same selected reporting context for every manual operation.
        params=self.parameters()
        statistics=op['display_number'] in ('2006','2007')
        if statistics:
            choice=messagebox.askyesnocancel('Shared statistics', 'Both choices refresh Player Usage and Defense vs. Position together.\nYes: Full Pipeline (reuse verified sources; run missing dependencies only).\nNo: Verified sources only.\nNo independent schedules will be enabled.',parent=self.window,default=messagebox.NO)
            if choice is None:return
            params['statistics_mode']='full' if choice else 'data'
        selection=VisualRunChoice(self.window,op['display_number'],params['season'],params['week']).result if visual else None
        if visual and selection is None:return
        choice=selection['choice'] if visual else None
        self.choose(identifier)
        if visual and (op['display_number'] in ('3003','3004') or (op['display_number']=='3002' and choice=='full')):
            params['phase']=selection['phase']
        if op['display_number']=='2004':
            phase=InjuryPhase(self.window,'Run 2004 — select open phase').result
            if phase is None:return
            params['phase']=phase
        def context():
            if statistics:
                from .adapters import InspectionAdapter
                preview=InspectionAdapter(self.application.controller.app).inspect(identifier,params)
                if 'statistics_plan' not in preview:raise ValueError(preview.get('summary','Statistical source preview failed'))
                return dict(params,statistics_plan=preview['statistics_plan'])
            if op['display_number']=='2005':
                # Ask the existing dependency policy on the reader worker. The
                # controller revalidates it again at admission and execution.
                controller=self.application.controller
                parents=controller.store.rows("SELECT * FROM runs WHERE operation_id='refresh_injury_data' AND mode='real' AND json_extract(parameters,'$.season')=? AND json_extract(parameters,'$.week')=? ORDER BY id DESC",(params['season'],params['week']))
                for parent in parents:
                    try:source=controller._dependency(parent['id'],controller._now(),manual=True)
                    except ValueError:continue
                    return dict(season=source['season'],week=source['week'],phase=source['phase'])
                raise ValueError('Run a successful matching 2004 before 2005. No eligible source period/phase is available.')
            return params
        self.pending_submit=self.application.view_reader.executor.submit(context)
        self.place_run_buttons()
        def poll(confirm=True):
            if not self.window.winfo_exists():return
            if not self.pending_submit.done():self.window.after(100,lambda:poll(confirm));return
            future,self.pending_submit=self.pending_submit,None
            try:
                value=future.result()
                if confirm:
                    text=f"Operation {op['display_number']}: {op['name']}\nSeason: {value['season']} · reporting Week {value['week']}"
                    if visual:
                        text=f"Operation {op['display_number']}: {op['name']}\nManual target: {value['season']} reporting Week {value['week']}"
                    if statistics:text+='\n'+value['statistics_plan'].get('disclosure','Shared statistics')+'\nMode: '+value['statistics_mode']+'\nRequired dependencies: '+str(value['statistics_plan'].get('dependencies',[]))
                    if value.get('phase'):text+='\nPhase: '+value['phase']
                    if visual:text+='\n'+('Full Pipeline' if choice=='full' else 'Visual Only')+': '+' -> '.join(manual_visual_plan(op['display_number'],choice)[1])
                    if messagebox.askyesno('Confirm Run Now',text+'\n\nRun now? Scheduled occurrences remain unchanged.',parent=self.window):
                        if visual:
                            self.pending_submit=self.application.view_reader.executor.submit(self.application.controller.submit_visual,identifier,choice,dict(value,production_confirmed=True))
                        else:
                            self.pending_submit=self.application.view_reader.executor.submit(self.application.controller.submit,identifier,'real',dict(value,production_confirmed=True))
                        self.window.after(100,lambda:poll(False))
                else:
                    self.open_details();self.application.request_presentation(force=True)
            except Exception as exc:messagebox.showerror('Run Now unavailable',str(exc),parent=self.window)
            self.place_run_buttons()
        self.window.after(50,poll)

    def place_run_buttons(self):
        for button in self.run_buttons.values():button.place_forget()
        for identifier in self.tree.get_children():
            op=self.registry.get(identifier)
            if not op or op['display_number'] not in ('2001','2002','2003','2004','2005','2006','2007','3001','3002','3003','3004'):continue
            box=self.tree.bbox(identifier,'run')
            if not box:continue
            row=self.rows.get(identifier) or {}
            busy=any(r.get('actual_mode')=='real' for r in row.get('active',[]))
            allowed=(op.get('production_enabled') is True or op['display_number'] in ('3001','3002','3003','3004')) and getattr(self.application.controller,'accepting',True) and not busy and self.pending_submit is None
            reason='Operation is already queued/running.' if busy else 'Request pending, controller draining or operation disabled.' if not allowed else 'Run '+op['display_number']+' using selected season/week; 2004 selects phase, 2005 inherits its successful source.'
            if identifier not in self.run_buttons:
                self.run_buttons[identifier]=ttk.Button(self.tree,text='Run',command=lambda key=identifier:self.run_operation(key),takefocus=True)
            button=self.run_buttons[identifier]
            button.configure(state='normal' if allowed else 'disabled')
            button.bind('<Enter>',lambda e,text=reason:self.run_feedback.set(text))
            x,y,width,height=box;button.place(x=x+2,y=y+2,width=max(28,width-4),height=max(20,height-4))

    def double_click(self,event):
        if self.tree.identify_column(event.x)=='#9':return 'break'
        identifier=self.tree.identify_row(event.y)
        if identifier in self.registry:self.choose(identifier);self.open_details()

    def open_details(self):
        selection=self.tree.selection()
        if not selection or selection[0] not in self.registry:return
        kind=OperationDetails
        if self.detail and self.detail.window.winfo_exists() and not isinstance(self.detail,kind):self.detail.close()
        if self.detail is None or not self.detail.window.winfo_exists():self.detail=kind(self)
        self.detail.choose(self.selected());self.detail.window.deiconify();self.detail.window.lift()
        return self.detail

    def parameters(self):
        return dict(season=self.manual_season,week=int(self.manual_week.get().rsplit(' ',1)[1]))

    def period_changed(self):
        self.payload=None;self.rows={};self.render_index()
        if self.detail and self.detail.window.winfo_exists():self.detail.period_changed()
        self.refresh()

    def request_state(self):
        if self.detail and self.detail.window.winfo_exists():return self.detail.request_state()
        return dict(parameters=self.parameters(),mode='real',
                    operation_id=self.selected(),history_before=None,include_legacy=False,run_id=None)

    def update_context_label(self):
        self.period_label.configure(text=board_context_label(self.parameters())+' · Times Eastern · Reporting week of request')

    def refresh(self):
        self.update_context_label();self.application.request_presentation(force=True)

    def apply_snapshot(self,payload):
        if not payload or payload.get('parameters')!=self.parameters():return
        self.update_context_label()
        self.runtime_observed_monotonic=time.monotonic()
        self.payload=payload;self.rows={r['operation_id']:r for r in payload['rows']};self.render_index()
        if self.detail and self.detail.window.winfo_exists():self.detail.apply_snapshot(payload)

    def sort(self,key):
        self.reverse=not self.reverse if self.sort_key==key else False;self.sort_key=key;self.render_index()

    def runtime_values(self,table):
        return runtime_cells(table,time.monotonic()-self.runtime_observed_monotonic)

    def runtime_tick(self):
        self.runtime_callback=None
        if not self.window.winfo_exists():return
        # Only Tk values from the cached snapshot are touched here. No DB, owner,
        # presentation request or producer call is made by this one-second clock.
        if self.sort_key in ('run_time','previous_run_time') or self.search.get():
            self.render_index()
        else:
            for identifier in self.tree.get_children():
                if identifier not in self.registry:continue
                table=(self.rows.get(identifier) or {}).get('table',{})
                current,previous=self.runtime_values(table)
                if self.tree.set(identifier,'run_time')!=current:self.tree.set(identifier,'run_time',current)
                if self.tree.set(identifier,'previous_run_time')!=previous:self.tree.set(identifier,'previous_run_time',previous)
        self.runtime_callback=self.window.after(1000,self.runtime_tick)

    def runtime_destroyed(self,event):
        if event.widget is self.window and self.runtime_callback is not None:
            self.window.after_cancel(self.runtime_callback);self.runtime_callback=None

    def table_sort_value(self,op,table,values):
        if self.sort_key=='number':return int(op['display_number'])
        if self.sort_key=='last_ran':return table['last_sort']
        if self.sort_key=='next_run':return table['next_sort']
        if self.sort_key in ('run_time','previous_run_time'):
            label=values[self.columns.index(self.sort_key)]
            if label=='—':return -1
            hours,minutes,seconds=map(int,label.split(':'))
            return hours*3600+minutes*60+seconds
        return str(values[self.columns.index(self.sort_key)]).casefold()

    def render_index(self):
        if not hasattr(self,'tree'):return
        query=self.search.get().strip().casefold();items=[]
        for op in self.operations:
            department=DEPARTMENTS[op['presentation_department']]
            if self.department.get() not in ('All departments',department):continue
            if op['inactive'] and not self.show_inactive.get() and self.department.get()!='Inactive Operations':continue
            row=self.rows.get(op['id']);table=row['table'] if row else dict(last_ran='Loading',next_run='Loading',status='Loading',tag='neutral',last_sort='',next_sort='')
            current,previous=self.runtime_values(table)
            values=(op['display_number'],row.get('display_name',op['name']) if row else op['name'],row['employee'] if row else assigned_employee(op,self.application.app),table['last_ran'],current,previous,table['next_run'],table['status'],'')
            if query not in (' '.join(values)+' '+department+' '+str(op.get('option',''))).casefold():continue
            sort_value=self.table_sort_value(op,table,values)
            items.append((op['presentation_department'],sort_value,int(op['display_number']),op['id'],values,table['tag']))
        for identifier in self.tree.get_children():self.tree.detach(identifier)
        for department,label in DEPARTMENTS.items():
            group=[item for item in items if item[0]==department]
            if not group:continue
            header='department:'+department
            if not self.tree.exists(header):self.tree.insert('','end',iid=header,values=('',label,'','','','','','',''),tags=('department',))
            self.tree.move(header,'','end')
            for index,(_,_,_,identifier,values,tag) in enumerate(sorted(group,key=lambda v:(v[1],v[2]),reverse=self.reverse)):
                tags=(tag,'odd') if index%2 else (tag,)
                if self.tree.exists(identifier):self.tree.item(identifier,values=values,tags=tags)
                else:self.tree.insert('','end',iid=identifier,values=values,tags=tags)
                self.tree.move(identifier,'','end')
        if self.pending_selection not in self.tree.get_children():
            self.tree.selection_remove(*self.tree.selection())
        elif not self.tree.selection():self.tree.selection_set(self.pending_selection)
        self.details_button.configure(state='normal' if self.tree.selection() else 'disabled')
        self.window.after_idle(self.place_run_buttons)

    def resize(self,event):
        if self.fit_width==event.width:self.window.after_idle(self.place_run_buttons);return
        self.fit_width=event.width
        available=max(1,event.width-4)
        minimum=(50,260,145,200,95,130,200,140,75)
        extra=max(0,available-sum(minimum))
        weights=(.01,.27,.11,.19,.03,.04,.19,.12,.04)
        pixels=[base+int(extra*weight) for base,weight in zip(minimum,weights)]
        if available>=sum(minimum):pixels[-1]+=available-sum(pixels)
        for key,width in zip(self.columns,pixels):self.tree.column(key,width=width,stretch=False)
        self.window.after_idle(self.place_run_buttons)

    def close(self):
        if self.detail and self.detail.window.winfo_exists():self.detail.close()
        self.window.destroy()


def default_manual_injury_phase(now=None):
    """UI default by current Eastern weekday, independent of publication windows."""
    from datetime import datetime,timezone
    from zoneinfo import ZoneInfo
    now=now or datetime.now(timezone.utc)
    if now.tzinfo is None:raise ValueError('Timezone-aware clock required')
    return {2:'WEDNESDAY',5:'SATURDAY'}.get(now.astimezone(ZoneInfo('America/New_York')).weekday(),'ON_DEMAND')


class VisualRunChoice(simpledialog.Dialog):
    """Manual mode and phase for the selected reporting period."""
    def __init__(self,parent,number,season,week):
        self.number=number
        super().__init__(parent,f'Run {number} — {season} reporting Week {week}')
    def body(self,parent):
        from .operation_runner import manual_visual_plan, MANUAL_INJURY_PHASES
        self.phase=None
        if self.number in ('3002','3003','3004'):
            tk.Label(parent,text='Injury report phase (Eastern calendar day)').pack(anchor='w',padx=12,pady=(10,2))
            self.phase=tk.StringVar(self,value=default_manual_injury_phase())
            phase_selector=ttk.Combobox(parent,textvariable=self.phase,values=MANUAL_INJURY_PHASES,
                state='disabled' if self.number=='3002' else 'readonly',width=24)
            phase_selector.pack(anchor='w',padx=12)
            self.phase_note=tk.Label(parent,wraplength=540,justify='left')
            self.phase_note.pack(anchor='w',padx=12,pady=6)
            self.phase_note.configure(text='The producer enforces phase availability and protects existing publications.')
        self.choice=tk.StringVar(self,value='')
        if self.number=='3002':
            self.choice.trace_add('write',lambda *a:phase_selector.configure(state='readonly' if self.choice.get()=='full' else 'disabled'))
        for value,label in (('full','Full Pipeline'),('visual','Visual Only')):
            tk.Radiobutton(parent,text=label,variable=self.choice,value=value).pack(anchor='w',padx=12,pady=(10,2))
            text=' -> '.join(manual_visual_plan(self.number,value)[1])
            if value=='visual':text+=' (saved data)'
            tk.Label(parent,text=text,wraplength=540,justify='left').pack(anchor='w',padx=32,pady=(0,6))
        tk.Label(parent,text=('For 3004 ON_DEMAND Full Pipeline, FFP validates the selected week and saved '
            'dependencies, requests intake when needed, and runs full 2005 preparation before rendering. '
            'Visual Only uses saved data. FFP enforces publication rules.' if self.number=='3004' else
            'Producer checks and automatic follow-ups remain unchanged.'),wraplength=540).pack(padx=12,pady=10)
    def validate(self):return self.choice.get() in ('full','visual')
    def apply(self):self.result=dict(choice=self.choice.get(),phase=self.phase.get() if self.phase is not None and not (self.number=='3002' and self.choice.get()=='visual') else None)


class InjuryPhase(simpledialog.Dialog):
    """Only 2004 needs an explicit phase; 2005 inherits its source."""
    def body(self,parent):
        ttk.Label(parent,text='Choose the intended open phase. The producer enforces eligibility.').pack(padx=12,pady=8)
        self.phase=tk.StringVar(self,value='Select phase')
        combo=ttk.Combobox(parent,textvariable=self.phase,values=('WEDNESDAY','SATURDAY'),state='readonly',width=24)
        combo.pack(padx=12,pady=8);return combo
    def validate(self):
        valid=self.phase.get() in ('WEDNESDAY','SATURDAY')
        if not valid:messagebox.showinfo('Select phase','Choose Wednesday or Saturday.',parent=self)
        return valid
    def apply(self):self.result=self.phase.get()


class OperationDetails:
    """One operation's retained history and shared live/saved run viewer."""
    def __init__(self,board):
        self.board=board;self.application=board.application;self.registry=board.registry
        self.pending_selection=board.selected();self.selected_run=None;self.payload=None
        self.history_before=None;self.history_back=[];self.history_count=None
        self.window=tk.Toplevel(board.window);self.window.title('Mini HQ - Operation History')
        self.window.geometry('1160x880');self.window.minsize(850,640)
        self.window.protocol('WM_DELETE_WINDOW',self.close)
        body=ttk.Frame(self.window,padding=16);body.pack(fill='both',expand=True)
        self.operation_title=ttk.Label(body,font=('Segoe UI',16,'bold'),foreground=AMBER)
        self.operation_title.pack(anchor='w')
        self.status_label=ttk.Label(body,font=('Segoe UI',12,'bold'));self.status_label.pack(anchor='w',pady=(5,3))
        self.summary=ttk.Label(body,font=('Segoe UI',11),justify='left',wraplength=1100)
        self.summary.pack(anchor='w',fill='x',pady=(0,10))
        self.panes=ttk.Panedwindow(body,orient='vertical');self.panes.pack(fill='both',expand=True)
        history=ttk.Frame(self.panes);self.panes.add(history,weight=2)
        controls=ttk.Frame(history);controls.pack(fill='x',pady=(0,6))
        ttk.Label(controls,text='EXECUTION HISTORY',font=('Segoe UI',11,'bold'),foreground=AMBER).pack(side='left')
        self.history_hint=ttk.Label(controls,text='Select a run to inspect · Double-click opens terminal',foreground=MUTED,font=('Segoe UI',10))
        self.history_hint.pack(side='left',padx=12)
        self.older=ttk.Button(controls,text='Older',command=lambda:self.history_page(True))
        self.newer=ttk.Button(controls,text='Newer',command=lambda:self.history_page(False))
        style=ttk.Style(self.window)
        style.configure('OperationHistory.Treeview',font=('Segoe UI',11),rowheight=34)
        style.configure('OperationHistory.Treeview.Heading',font=('Segoe UI',10,'bold'))
        table=ttk.Frame(history);table.pack(fill='both',expand=True)
        self.history_tree=ttk.Treeview(table,columns=('period','date','duration','origin','state'),show='tree headings',height=6,selectmode='browse',style='OperationHistory.Treeview')
        for key,label,width in (('#0','Run',70),('period','Period',220),('date','Date / Time (Eastern)',250),('duration','Duration',100),('origin','Origin',100),('state','Result',195)):
            self.history_tree.heading(key,text=label,anchor='w');self.history_tree.column(key,width=width,minwidth=65,anchor='w')
        scroll=ttk.Scrollbar(table,orient='vertical',command=self.history_tree.yview)
        self.history_tree.configure(yscrollcommand=scroll.set);scroll.pack(side='right',fill='y');self.history_tree.pack(fill='both',expand=True)
        for tag,color in (('verified',MINT),('failed',CORAL),('active','#7cbfff'),('neutral',MUTED)):self.history_tree.tag_configure(tag,foreground=color)
        self.history_tree.bind('<<TreeviewSelect>>',self.history_selected)
        self.history_tree.bind('<Double-1>',self.history_open)
        self.empty=ttk.Label(history,text='Loading retained history…',foreground=MUTED,font=('Segoe UI',10));self.empty.pack(anchor='w',pady=5)
        self.viewer=ttk.Frame(self.panes);self.panes.add(self.viewer,weight=3)
        self.run_detail=RunDetailPanel(self.viewer);self.run_detail.pack(fill='both',expand=True)
        self.run_detail.message('Select a run','Saved history and output will appear here. Running work opens automatically.')
        self.window.bind('<Configure>',lambda event:self.summary.configure(wraplength=max(500,event.width-40)) if event.widget is self.window else None)
        self.choose(self.pending_selection)

    def selected(self):return self.pending_selection

    def parameters(self):return self.board.parameters()

    def period_changed(self):
        self.selected_run=None;self.history_before=None;self.history_back=[];self.history_count=None;self.payload=None
        for iid in self.history_tree.get_children():self.history_tree.delete(iid)
        self.status_label.configure(text='Loading')
        self.summary.configure(text='')
        self.run_detail.message('Loading selected reporting week','Retrieving matching retained executions.')

    def request_state(self):
        return dict(parameters=self.parameters(),mode='real',operation_id=self.selected(),history_before=self.history_before,include_legacy=False,run_id=self.selected_run)

    def choose(self,identifier):
        changed=identifier!=self.pending_selection
        self.pending_selection=identifier;self.selected_run=None
        if changed:
            self.history_before=None;self.history_back=[];self.payload=None
            for iid in self.history_tree.get_children():self.history_tree.delete(iid)
            self.run_detail.message('Loading operation history','Retrieving retained attempts and actual producer output.')
        op=self.registry[identifier]
        from .board_visuals import VISUAL_NAMES
        number=op.get('display_number',display_number(op));visual=number in VISUAL_NAMES
        self.operation_title.configure(text=f"{number} \u2014 {VISUAL_NAMES[number]}" if visual else f"{number} / {op['name']}")
        self.history_hint.configure(text='Select a run for details; double-click opens output folder' if visual else 'Select a run to inspect; double-click opens terminal')
        self.history_tree.column('#0',width=260 if visual else 70)
        self.application.request_presentation(force=True)

    def apply_snapshot(self,payload):
        selected=(payload or {}).get('selected')
        if not selected or selected['operation']['id']!=self.selected() or payload.get('parameters')!=self.parameters():return
        self.payload=payload;row=selected['row'];table=row['table']
        self.status_label.configure(text=table['status'],foreground=table['color'])
        from .board_visuals import VISUALS
        visual=selected['operation']['id'] in VISUALS
        self.summary.configure(text=('Last Ran: ' if visual else 'Last execution: ')+table['last_ran'].replace('\n',' — ')+('\nNext Run: ' if visual else '\nNext: ')+table['next_run'].replace('\n',' — '))
        if row.get('manual_availability') is not None:
            self.summary.configure(text=self.summary.cget('text')+'\nManual: '+row['manual_availability']
                +' · Automatic: '+row['automatic_scheduling']
                +'\n2006 and 2007 share one coordinated refresh for both statistical products.')
        self.render_history(selected['history'])
        detail=selected.get('run_detail')
        if detail:self.run_detail.show(detail,dict(payload['scheduler'],summary=board_context_label(self.parameters()),next_label=table['next_run']))
        elif not selected['history']['runs']:self.run_detail.message('No retained run','No reliably attributed execution exists on this history page. Unknown department records are not assigned to an operation.')

    def render_history(self,history):
        from .board_runtime import duration_label
        from .activity_ui import activity_table_row
        wanted={str(run['run_id']) for run in history['runs']}
        for iid in self.history_tree.get_children():
            if iid not in wanted:self.history_tree.delete(iid)
        for index,run in enumerate(history['runs']):
            iid=str(run['run_id']);origin={'manual':'Run Now','scheduled':'Scheduled','catch_up':'Catch-up','dependency':'Dependency'}.get(run['trigger'],run['trigger'])
            _,tag=activity_table_row(run,self.payload['scheduler']['observed'])
            outcome=activity_table_row(run,self.payload['scheduler']['observed'])[0][-1]
            if run.get('producer_step'):
                origin='Automatic';outcome=run['state'];tag='verified' if run['request_state']=='SUCCESS' else tag
            values=(run.get('display_period','Unknown'),(run['run_date'] if run.get('producer_step') else display_time(run.get('started_at') or run.get('requested_at'))),duration_label(run['elapsed_seconds']),origin,outcome)
            label=f"Run #{iid} \u2014 {run['operation']}" if run.get('producer_step') else '#'+iid
            if self.history_tree.exists(iid):self.history_tree.item(iid,text=label,values=values,tags=(tag,))
            else:self.history_tree.insert('',index,iid=iid,text=label,values=values,tags=(tag,))
        self.empty.configure(text='' if wanted else 'No retained executions on this page. Historical unknown operation IDs remain unattributed.')
        if self.history_count!=len(wanted):
            self.history_count=len(wanted)
            height=70+34*max(2,min(7,len(wanted)))
            self.window.after_idle(lambda:self.panes.sashpos(0,height) if self.window.winfo_exists() else None)
        for button in (self.older,self.newer):button.pack_forget()
        if history['has_older']:self.older.pack(side='right')
        if self.history_back:self.newer.pack(side='right',padx=5)

    def history_selected(self,event=None,terminal=False):
        selected=self.history_tree.selection()
        if not selected:return
        run_id=int(selected[0])
        if self.selected_run!=run_id:
            self.selected_run=run_id
            self.run_detail.message('Loading run #'+str(run_id),'Retrieving retained stdout/stderr and diagnostic evidence.')
            self.application.request_presentation(force=True)
        if terminal:self.run_detail.tabs.select(1)

    def history_open(self,event):
        from .board_visuals import VISUALS
        if self.selected() not in VISUALS:
            self.history_selected(terminal=True);return
        # Use the row under the pointer, never a stale detail selection.
        item=self.history_tree.identify_row(event.y)
        if not item:return 'break'
        self.history_tree.selection_set(item);self.history_selected()
        history=(self.payload or {}).get('selected',{}).get('history',{}).get('runs',[])
        run=next((r for r in history if r['run_id']==int(item)),None)
        folder=(run or {}).get('output_folder')
        try:
            if not folder or not Path(folder).is_dir():raise OSError('Output folder unavailable')
            os.startfile(folder,'explore')
        except OSError:
            messagebox.showinfo('Output folder unavailable','Output folder unavailable',parent=self.window)
        return 'break'

    def history_page(self,older):
        history=(self.payload or {}).get('selected',{}).get('history',{})
        if older and history.get('has_older') and history.get('runs'):
            self.history_back.append(self.history_before);self.history_before=history['runs'][-1]['run_id']
        elif not older and self.history_back:self.history_before=self.history_back.pop()
        else:return
        self.selected_run=None;self.application.request_presentation(force=True)

    def close(self):self.window.destroy()
