"""Operation section formatting and wrapping cards; no data access or execution."""
import calendar
import json
import tkinter as tk
from tkinter import ttk
from .monitoring import WEBSITE_STAGES,display_time
from .scheduling import POLICIES
from .department_catalog import display_number

NAVY='#0c1420'
PANEL='#152332'
AMBER='#efbc77'
MINT='#89e0c2'
CORAL='#ff9e98'
MUTED='#a0b6c7'
BLUE='#7cbfff'


def board_timestamp(value):
    """Compact Eastern timestamp; never infer a timezone for ambiguous input."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    if not value:return None
    try:
        parsed=datetime.fromisoformat(value)
        if parsed.tzinfo is None:return 'Unconfirmed'
        local=parsed.astimezone(ZoneInfo('America/New_York'))
        return f"{local:%a, %b} {local.day} · {local.hour % 12 or 12}:{local:%M %p} ET"
    except (ValueError,TypeError):return 'Unconfirmed'


def board_context_label(parameters):
    return f"{parameters['season']} SEASON · WEEK {int(parameters['week']):02d}"


def production_table_fields(row,latest,attempt,scheduler):
    """Pure concise production projection; strict shared verification stays authoritative."""
    from .monitoring import verified_execution,object_value
    last=attempt.get('started_at') if attempt else None
    due=scheduler.get('next_eligibility') if row['production_capable'] else None
    if not row['production_capable']:next_run='Not scheduled'
    elif not scheduler.get('enabled'):next_run='Disabled'
    elif scheduler.get('paused') or scheduler.get('draining'):next_run='Not scheduled'
    elif scheduler.get('observed') and scheduler.get('dependency_label'):next_run=scheduler['dependency_label']
    elif not scheduler.get('observed') or not due:next_run='Unconfirmed'
    else:next_run=board_timestamp(due)
    manual=row.get('manual_availability')
    if manual is not None:
        next_run='Automatic: '+row['automatic_scheduling'];due=''
    active=next((r for r in row.get('active',[]) if r['actual_mode']=='real'),None)
    state=active['request_state'] if active else latest['state'] if latest else None
    result=object_value(latest.get('result')) if latest else {}
    if manual is None and not row['production_capable'] and not (row.get('production_integrated') and (latest or active)):status,tag='Not enabled','neutral'
    elif state in ('RUNNING','QUEUED','WAITING_FOR_DEPENDENCY','APPROVAL_REQUIRED'):
        status={'RUNNING':'Running' if scheduler['observed'] else 'Running (unconfirmed)',
                'QUEUED':'Queued','WAITING_FOR_DEPENDENCY':'Waiting','APPROVAL_REQUIRED':'Approval required'}[state];tag='active' if state=='RUNNING' else 'neutral'
    elif manual is not None and state=='SUCCESS':
        # Availability and an exit-zero result are not verified execution.
        status,tag=('Verified','verified') if verified_execution(latest) else ('No refresh needed','neutral') if result.get('skipped_authenticated') is True else ('Unverified','neutral')
    elif latest and result.get('launcher')=='subprocess' and state=='SUCCESS':
        from .monitoring import completed_execution
        status,tag=('Completed','verified') if completed_execution(latest) else ('Failed','failed') if result.get('execution_state')=='failed' or result.get('exit_code') not in (None,0) else ('Unknown','neutral')
    elif latest and verified_execution(latest):status,tag='Verified','verified'
    elif state in ('FAILED','INTERRUPTED'):status,tag=state.title(),'failed'
    elif result.get('skipped_authenticated') is True:status,tag='No refresh needed','neutral'
    elif state=='SUCCESS':status,tag='Unverified','neutral'
    elif manual is not None and latest is None and active is None:status,tag='Manual: '+manual,'neutral'
    else:status,tag='Unknown','neutral'
    color={'verified':MINT,'failed':CORAL,'active':BLUE,'neutral':MUTED}[tag]
    return dict(last_ran=board_timestamp(last) or 'No real run',last_sort=last or '',
                next_run=next_run,next_sort=due if next_run not in ('Not scheduled','Disabled','Unconfirmed') else '',
                status=status,tag=tag,color=color)


def board_calendar_week(value,app):
    """Football week at the execution date, independent of collected data period."""
    from .monitoring import parse_time
    from .periods import resolve,calendar_for
    at=parse_time(value)
    if at is None:return 'Week Unknown'
    try:
        period=resolve(dict(period_semantics='report'),{},calendar=calendar_for(app['source_project']),now=at,selection='automatic')
        return 'Week '+str(period['reporting_week'])
    except (ValueError,OSError,KeyError,TypeError):return 'Week Unknown'


def board_sections(payload):
    selected=payload['selected']
    op,row=selected['operation'],selected['row']
    scheduler=payload['scheduler'];current=row['current'];real=selected['last_real'];last=selected['last_attempt']
    period=row['period'];evidence=row['evidence'] or {}
    completed=op['period_semantics'] in ('completed','completed_legacy')
    scope=('Season-wide master; no execution week' if op['period_semantics']=='season' else
           f"Completed game Week {period['execution_week']}" if completed and period['execution_week'] is not None else
           'No prior completed game week' if completed else f"Reporting Week {period['report_week']}")
    state=(current['state']+' · '+current['mode']) if current else 'Idle · last real request: '+real['state'] if real else 'Idle · no real request for selected period'
    verification=('Completed (exit 0); producer owns validation' if real and real['state']=='Completed (exit 0)' else
                  'Completed; producer step reported success' if real and real['state']=='Completed' else
                  'Verified real execution' if real and real['verified'] else 'Unknown · no verified completion for latest real request')
    activity=(current['stage']+'\n'+current['period']) if current else 'No active request for this operation'
    elapsed=(current['elapsed']+' · '+('Progress not measured' if current['percent'] is None else str(current['percent'])+'% '+('simulated' if current['actual_mode']=='demo' else 'measured'))) if current else 'Not running'
    issue='\n'.join(i['message'] for i in selected['attention'])
    reason=(current or real or {}).get('error') or (current or {}).get('waiting_reason') or 'No recorded failure/waiting reason'
    overview=[('STATUS',[('Operation',f"Operation {display_number(op)} · {op['name']}\n{op['id']}"),('Current state',state),
                ('Production capability',row['capability']),('Verification',verification,MINT if real and real['verified'] else MUTED)]),
        ('EMPLOYEE',[('Current assignment',row['employee']),('Activity',(current or {}).get('employee_activity','Not observed working')),
                    ('Historical attribution','Current assignment does not identify a past worker. See the selected run in History.')]),
        ('EXECUTION PERIOD',[('Selected context',f"{period['season']} · reporting Week {period['report_week']}"),
                            ('Execution scope',scope),('Phase',payload.get('parameters',{}).get('phase') or 'Auto / unspecified'),
                            ('Applicability',period['applicability']+(' · Week 1 legacy fallback preserved' if period['week_one_legacy_fallback'] else ''))]),
        ('CURRENT ACTIVITY',[('Stage',activity),('Elapsed / progress',elapsed),('Failure / waiting',str(reason)),
                            ('Outstanding attention',issue or 'None recorded; historical failures remain in History',CORAL if issue else MUTED)]),
        ('EXECUTION TIMESTAMPS',[('Last attempt (all modes)',display_time(last['requested_at'])+' · '+last['mode'] if last else 'Unknown'),
                               ('Last real execution start',display_time(selected['last_real_start'])),
                               ('Last verified production completion',display_time(row['last_verified_execution']))]),
        ('SAVED PUBLICATION',[('Authentication','Authenticated saved output' if row['saved_authenticated'] else 'Unknown · no authenticated saved output',MINT if row['saved_authenticated'] else MUTED),
                             ('Freshness',row['freshness']),('Last evidence check',display_time(evidence.get('cached_at'))),
                             ('Meaning','Publication age and inspection checks are separate from execution timestamps. Inventory and file existence do not prove execution.')])]
    from .data_policy import SUPPORTED
    if op['id'] in SUPPORTED:
        enabled=row.get('automatic_authorized',scheduler['enabled'] if op['option']==1 else False)
        schedule=[('PRODUCTION SCHEDULE',[
            ('Authorization','Enabled' if enabled else 'Disabled'),
            ('Next execution',row['table']['next_run']),
            ('Catch-up','Eligible missed occurrences; one launch per occurrence'),
            ('Execution','Existing producer operation; producer owns validation and publication'),
            ('Host state',scheduler['health'])])]
    else:
        schedule=[('PRODUCTION AUTOMATION',[('Status','Disabled; no unattended interface')])]
    generic=selected['generic_schedule']
    schedule+=[('SEPARATE INSPECTION / DEMO INTERVAL',[
        ('Configured mode',str(generic['config'].get('mode','Unknown'))),('Enabled',str(generic['config'].get('enabled',False))),
        ('Next safe-mode eligibility',display_time(generic['next_eligibility'])+' · '+generic['label']),
        ('Last schedule check',display_time(generic['last_checked'])),
        ('Boundary','This generic interval is separate from 2001 production automation. No schedule is changed from this view.')])]
    dependencies=[]
    for dep in selected['dependencies']:
        dependencies.append((('PREREQUISITE #'+dep['display_number']+' · '+dep['name']) if dep.get('option') else 'AUTHENTICATED-SOURCE GATE',
            [('Requirement',dep['requires']),('Current evidence',dep['status']),('Context match',', '.join(dep.get('match',[])) or 'Configured gate'),
             ('Source reference',dep.get('evidence') if isinstance(dep.get('evidence'),str) else 'See raw evidence')]))
    if not dependencies:dependencies=[('DEPENDENCIES',[('Configured prerequisites','None configured for this operation')])]
    dependencies+=[('EVIDENCE BOUNDARY',[('Saved-output authentication','Authenticated' if row['saved_authenticated'] else 'Unknown'),
        ('Checked',display_time(evidence.get('cached_at'))),('Policy','Only registry-configured dependencies are shown. Proposed future policies are not active prerequisites. Opening this tab does not authenticate, refresh or approve anything.')])]
    stages=evidence.get('website_tracking') or {}
    if op['option'] in (13,14):
        website=[('WEBSITE IDENTITY',[('Operation','Legacy static website (1001)' if op['option']==13 else 'Den Fantasy website (1002)'),
            ('Scope','Legacy site/ inventory' if op['option']==13 else 'Den website content/catalog and exact approvals'),('Evidence checked',display_time(evidence.get('cached_at')))])]
        website += [(label,[('Recorded stage',str(stages.get(key,'Unknown · no authoritative evidence recorded')))]) for key,label in WEBSITE_STAGES]
        website += [('SEPARATE SAFEGUARDS',[('Meaning','Authentication, synchronization approval, local synchronization, deployment request and independently verified public deployment are distinct. Local synchronization never proves public deployment. Old exact approvals do not approve new revisions.')])]
    else:website=[('WEBSITE LIFECYCLE',[('Applicable operations','Select 1001 (legacy site) or 1002 (Den Fantasy website) for five independent stages.')])]
    raw=dict(operation=op,selected_period=row['period'],cached_saved_evidence=row['evidence'] or 'Unknown',
        configured_dependencies=selected['dependencies'],generic_schedule=generic,latest_real_request=row['run'],
        current_requests=row['active'],outstanding_attention=selected['attention'])
    return dict(overview=overview,schedule=schedule,dependencies=dependencies,website=website,raw=json.dumps(raw,indent=2,ensure_ascii=False))


class SectionCards(ttk.Frame):
    """Scrollable wrapping ttk sections; no horizontal scrolling or I/O."""
    def __init__(self,parent):
        super().__init__(parent)
        self.canvas=tk.Canvas(self,bg=NAVY,highlightthickness=0,takefocus=True)
        scrollbar=ttk.Scrollbar(self,orient='vertical',command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right',fill='y');self.canvas.pack(side='left',fill='both',expand=True)
        self.inner=ttk.Frame(self.canvas,padding=(4,8))
        self.item=self.canvas.create_window(0,0,window=self.inner,anchor='nw')
        self.inner.bind('<Configure>',lambda e:self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<Configure>',self.resize);self.canvas.bind('<MouseWheel>',self.wheel)
        self.labels=[];self.shape=None;self.content=[]

    def wheel(self,event):
        self.canvas.yview_scroll(-int(event.delta/120),'units')
        return 'break'

    def set_sections(self,sections):
        shape=tuple((title,tuple(row[0] for row in rows)) for title,rows in sections)
        if shape!=self.shape:
            for child in self.inner.winfo_children():child.destroy()
            self.labels=[]
            for title,rows in sections:
                card=ttk.LabelFrame(self.inner,text='  '+title+'  ',padding=12,style='Board.TLabelframe')
                card.pack(fill='x',pady=(0,10))
                for index,row in enumerate(rows):
                    label=ttk.Label(card,text=row[0],foreground=AMBER,font=('Segoe UI',9,'bold'))
                    value=ttk.Label(card,text='',justify='left',font=('Segoe UI',10))
                    for widget in (card,label,value):widget.bind('<MouseWheel>',self.wheel)
                    self.labels.append((card,index,label,value))
            self.shape=shape
        flat=[row for _,rows in sections for row in rows]
        for (_,_,_,value),row in zip(self.labels,flat):
            if value.cget('text')!=str(row[1]):value.configure(text=str(row[1]))
            value.configure(foreground=row[2] if len(row)>2 else '#dbe7ef')
        self.content=sections;self.layout(max(250,self.canvas.winfo_width()))

    def layout(self,width):
        stacked=width<580
        for card,index,label,value in self.labels:
            label.grid_forget();value.grid_forget()
            card.columnconfigure(0,weight=1 if stacked else 0,minsize=0 if stacked else 155)
            card.columnconfigure(1,weight=0 if stacked else 1)
            label.configure(wraplength=max(150,width-50) if stacked else 145)
            value.configure(wraplength=max(160,width-54 if stacked else width-215))
            label.grid(row=index*2 if stacked else index,column=0,sticky='nw',pady=(7,2),padx=(0,10))
            value.grid(row=index*2+1 if stacked else index,column=0 if stacked else 1,sticky='nw',pady=(0,6) if stacked else (7,5))

    def resize(self,event):
        self.canvas.itemconfigure(self.item,width=max(1,event.width));self.layout(event.width)
