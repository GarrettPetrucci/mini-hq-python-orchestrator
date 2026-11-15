"""Existing producer boundary, including manual successful-data refresh choices."""
import argparse
from contextlib import contextmanager, nullcontext, redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys

BUSY = 75
MANUAL_INJURY_PHASES = ('WEDNESDAY','SATURDAY','ON_DEMAND')


# Manual prerequisite selections and exact requested execution plans. Scheduled
# selections retain main.py's default automatic visual follow-ups.
VISUAL_FULL = {
    '3001': (('2001','2003'), ('2001','2003','3001')),
    '3002': (('2001','2003','2004'), ('2001','2003','2004','3002')),
    '3003': (('2001','2003','2004','2005'), ('2001','2003','2004','2005','3003')),
    '3004': (('2003','2004','2005'), ('2003','2004','2005','3004')),
}

EVIDENCE_PREFIX = 'MINI_HQ_EXECUTION '


def utcnow():
    return datetime.now(timezone.utc)


class StepOutput:
    """Observe existing main.py markers; keep the original terminal output intact."""
    def __init__(self, stream):
        self.stream, self.pending, self.steps, self.visuals = stream, '', [], set()
        self.context = {}

    def write(self, text):
        self.stream.write(text)
        self.pending += text
        while '\n' in self.pending:
            line, self.pending = self.pending.split('\n', 1)
            match = re.fullmatch(r'\[(200[134567]|300[1-4])\] .+ \[(RUNNING|OK|FAILED)\]', line)
            if not match: continue
            number, state = match.groups()
            if number.startswith('300'):
                if state=='RUNNING': self.visuals.add(number)
                continue
            if state=='RUNNING':
                self.steps.append(dict(self.context, number=number, started_at=utcnow().isoformat(), state=state))
            elif self.steps and self.steps[-1]['number']==number and self.steps[-1]['state']=='RUNNING':
                self.steps[-1].update(state=state, finished_at=utcnow().isoformat())
        return len(text)

    def flush(self):
        self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


def producer_references(project, number, season, week, session=None):
    """Existing generation/source identities, used only to decide reuse, not validity.

    Producer execution still owns input checks. Missing evidence means rerun.
    No publication tree is verified or reconstructed here.
    """
    def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()
    try:
        injury=project/'weekly_injury_reports'
        rankings=project/'weekly_consensus_rankings'/f'data/{season}/week_{week:02d}'
        if number in ('2006','2007'):
            from data_pipelines.statistics_refresh.operations import verify_saved
            return verify_saved(project,number,season,week)
        if number=='2001':
            from weekly_performance.publication import read_pointer
            pointer,_=read_pointer(project,season)
            return pointer['weeks'][str(week-1)] if pointer else None
        if number=='2003':
            from weekly_consensus_rankings.weekly_consensus import SOURCES
            return {name:digest(rankings/name) for name in ('refresh_report.json',*SOURCES.values())}
        intake=json.loads((injury/f'data/{season}/week_{week:02d}/intake/current.json').read_text(encoding='utf-8'))
        if number=='2004': return intake
        if session is not None:
            session.freeze()
            return dict(intake=intake, on_demand=session._enrichment_context(session.bundles['ALL']))
        sources=producer_references(project,'2003',season,week)
        # Injury report W uses the prior completed game generation via 2001's
        # reporting-week interface, just like the manual prerequisite call.
        weekly=producer_references(project,'2001',season,week)
        return dict(intake=intake, consensus=digest(rankings/'consensus_rankings.csv'),
                    rankings=sources,weekly=weekly) if sources and weekly else None
    except Exception:
        return None


def reusable(history, number, season, week, phase, inputs, now, latest_intake=None):
    if not inputs: return None
    matches=[]
    for old in history:
        if old.get('success') is not True: continue
        if (old['number'],old['season'],old['week'],old.get('phase')) != (number,season,week,phase): continue
        if old.get('inputs')!=inputs: continue
        try: age=now-datetime.fromisoformat(old['finished_at'])
        except (TypeError,ValueError): continue
        if not timedelta(0)<=age<timedelta(hours=12): continue
        if number=='2004' and (age>timedelta(hours=6) or old['run_id']!=latest_intake): continue
        matches.append(old)
    return max(matches,key=lambda old:datetime.fromisoformat(old['finished_at'])) if matches else None


def refresh_again(old):
    """Ask only after the existing child-side reuse predicate finds a matching success."""
    import tkinter as tk
    from tkinter import ttk, simpledialog
    from zoneinfo import ZoneInfo
    names={'2001':'Weekly Performance','2003':'Consensus Rankings',
           '2004':'Injury Data','2005':'Injury Stories'}
    at=datetime.fromisoformat(old['finished_at']).astimezone(ZoneInfo('America/New_York'))
    when=f"{at:%B} {at.day} at {at.hour % 12 or 12}:{at:%M %p %Z}"
    question=(f"{old['number']} — {names[old['number']]} successfully ran for "
              f"{old['season']} Week {old['week']} on {when}.\n\nDo you want to refresh it again?")
    class RefreshChoice(simpledialog.Dialog):
        def body(self,parent):
            ttk.Label(parent,text=question,wraplength=540,justify='left').pack(padx=16,pady=12)
        def buttonbox(self):
            box=ttk.Frame(self);box.pack(padx=16,pady=12)
            for answer,label in ((True,'Yes — Run Again'),(False,'No — Reuse Existing')):
                ttk.Button(box,text=label,command=lambda value=answer:self.answer(value)).pack(side='left',padx=5)
        def answer(self,value):
            self.result=value;self.cancel()
    root=tk.Tk();root.withdraw()
    try:
        answer=RefreshChoice(root,'Refresh '+old['number']+' data?').result
    finally:root.destroy()
    if answer is None:raise EOFError('Manual data refresh choice closed')
    return answer


def full_pipeline(project, operation, season, week, phase, use_ollama, history, output, evidence):
    """Select existing producer operations, under the existing child/lease only."""
    import main
    from player_profiles.execution import producer_lock
    target=week  # main.py owns conversion from reporting week to completed actuals.
    selections=manual_visual_plan(operation,'full')[0]
    evidence['reused']=[]
    intake_completion=None
    intake_inputs=None

    def run(number, report_week, session=None):
        nonlocal intake_completion, intake_inputs
        injury_phase=phase if number in ('2004','2005') else None
        # A full request needs a current, <=6-hour 2004 even when 2005 is reused.
        attempts=[old for old in history if old['number']=='2004' and
                  (old['season'],old['week'],old.get('phase'))==(season,report_week,injury_phase)]
        latest=max((old['run_id'] for old in attempts),default=None)
        inputs=producer_references(project,number,season,report_week,session)
        if number=='2005':
            def current_intake():
                return (intake_completion is not None and
                    timedelta(0)<=utcnow()-intake_completion<=timedelta(hours=6) and
                    intake_inputs==producer_references(project,'2004',season,report_week))
            def ensure_intake():
                if current_intake():return True
                if any(step['number']=='2004' for step in output.steps):
                    raise ValueError('Intake completion outside dependency window or inputs advanced before 2005')
                # A reused intake may expire during producer input selection. Refresh
                # it once through the same entry point; never repeat an actual step.
                evidence['reused']=[item for item in evidence['reused'] if item['number']!='2004']
                if not run('2004',report_week,session): return False
                if not current_intake():raise ValueError('Intake completion outside dependency window before 2005')
                return True
            if not ensure_intake():return False
            inputs=producer_references(project,number,season,report_week,session)
        old=reusable([old for old in history if old.get('success')],number,season,report_week,
                     injury_phase,inputs,utcnow(),latest)
        if old:
            again=refresh_again(old)
            print(f'[{number}] Refresh choice: '+('Run Again' if again else 'Reuse Existing'),flush=True)
            if again:old=None
            # A dialog can outlast existing reuse/dependency windows. Reuse the
            # same predicates and input identities after the user's answer.
            if number=='2005' and not ensure_intake():return False
            if old:
                inputs=producer_references(project,number,season,report_week,session)
                old=reusable([old],number,season,report_week,injury_phase,inputs,utcnow(),latest)
        if old:
            if number=='2004':
                intake_completion=datetime.fromisoformat(old['finished_at']);intake_inputs=inputs
            evidence['reused'].append(dict(number=number,run_id=old['run_id']))
            print(f'[{number}] Reusing successful run #{old["run_id"]} (completed less than 12 hours ago).',flush=True)
            return True
        output.context=dict(season=season,week=report_week,phase=injury_phase)
        before=len(output.steps)
        options=dict(report_phase=phase,use_ollama=use_ollama,include_visual_followups=False)
        if session is not None: options['injury_session']=session
        success=bool(main.run_operations([number],season,report_week,**options))
        for step in output.steps[before:]:
            if step['state']=='OK':
                step['inputs']=producer_references(project,number,season,report_week,session)
                if number=='2004':
                    intake_completion=datetime.fromisoformat(step['finished_at']);intake_inputs=step['inputs']
        return success

    # Weekly owns the shared producer lock itself. Never acquire it twice.
    if '2004' in selections and phase!='ON_DEMAND':
        from weekly_injury_reports.report_phases import require_open
        require_open(season,target,phase,root=project/'weekly_injury_reports')
    if '2001' in selections and not run('2001',target): return False
    with producer_lock(project):
        publication_state(project)
        if '2003' in selections and not run('2003',target): return False
        session=None
        if '2004' in selections:
            if phase=='ON_DEMAND':
                from weekly_injury_reports.on_demand import OnDemandSession
                session=OnDemandSession(season,target,root=project/'weekly_injury_reports')
            if not run('2004',target,session): return False
            # Bind 2005 reuse to the generation actually selected/refreshed above.
            if '2005' in selections and not run('2005',target,session): return False
        options=dict(report_phase=phase,use_ollama=use_ollama,include_visual_followups=False)
        if session is not None: options['injury_session']=session
        return bool(main.run_operations([operation],season,week,**options))


def manual_visual_plan(number, mode):
    if number not in VISUAL_FULL or mode not in ('full','visual'):
        raise ValueError('Choose Full Pipeline or Visual Only for 3001-3004')
    return VISUAL_FULL[number] if mode=='full' else ((number,), (number,))


def execution_numbers(number):
    return ('2006','2007','2001','2002') if number in ('2006','2007') else (number,)


class WriterBusy(RuntimeError):
    pass


@contextmanager
def producer_lease(path):
    """Reuse HQ's OS byte lease; the child owns it until all selected work exits."""
    with open(path, 'a+b') as stream:
        if stream.seek(0, os.SEEK_END)==0:
            stream.write(b'0'); stream.flush()
        stream.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise WriterBusy('Another HQ producer child owns the execution lease') from exc
        yield


def publication_state(project):
    """Use producer safety checks without authenticating any source or output."""
    from player_profiles.execution import require_clean_writer_state
    from weekly_performance.locking import check_old_lock
    check_old_lock(project)
    require_clean_writer_state(project)
    injury = project/'weekly_injury_reports'
    # These are retained incomplete-publication artifacts, not input-data checks.
    for folder in (injury/'data', injury/'_internal/intake_staging'):
        if any(folder.rglob('*.rollback_tmp')) or any(folder.rglob('*.publish_tmp')):
            raise RuntimeError('Unfinished Injury publication; producer recovery required')
    staging = injury/'_internal/intake_staging'
    if any(p.is_file() for p in staging.rglob('*')):
        raise RuntimeError('Unfinished Injury staging; inspect producer before execution')


def writer_state(project):
    """Writer safety only. Producer owns validation, journals and all recovery."""
    publication_state(project)
    for relative in ('weekly_performance/_internal/locks/weekly_performance.lock',
                     'weekly_injury_reports/.writer.lock',
                     'weekly_consensus_rankings/_internal/collection/.hq_sources.lock'):
        if (project/relative).exists():
            raise WriterBusy('Producer writer lock exists: '+relative)


def dispatch(project, operation, season, week, phase=None, use_ollama=False,
             occurrence=None, deadline=None, visual_mode=None, history=None, output=None, evidence=None, statistics_mode='data', statistics_dependency=None):
    choices=manual_visual_plan(operation,visual_mode)[0] if visual_mode is not None else (operation,)
    if visual_mode is None and operation not in {'2001','2002','2003','2004','2005','2006','2007'}:
        raise ValueError('Operation has no unattended producer interface')
    if not 2000 <= season <= 2100 or not 1 <= week <= 18:
        raise ValueError('Invalid season/reporting week')
    if deadline and datetime.now(timezone.utc) > datetime.fromisoformat(deadline):
        raise ValueError('Scheduled occurrence expired before dispatch')
    writer_state(project)
    if operation == '3004' and phase == 'ON_DEMAND' and visual_mode in ('full','visual'):
        # FFP owns week/dependency decisions. HQ keeps the outer process lease,
        # overlap admission and writer safety; no HQ reuse-history evaluation.
        import main
        return bool(main.run_operations(['3004'],season,week,report_phase=phase,
            use_ollama=use_ollama,include_visual_followups=False,
            on_demand_mode=visual_mode,on_demand_result=evidence))
    if visual_mode=='full':
        if output is None:
            output=StepOutput(sys.stdout)
            with redirect_stdout(output):
                return full_pipeline(project,operation,season,week,phase,use_ollama,
                                     history or [],output,evidence if evidence is not None else {})
        return full_pipeline(project,operation,season,week,phase,use_ollama,
                             history or [],output,evidence if evidence is not None else {})
    from player_profiles.execution import producer_lock
    # Weekly/Profiles own this exact lock themselves. Never acquire it twice.
    scope = producer_lock(project) if operation in {'2003','2004','2005'} or (visual_mode is not None and choices!=('2001',)) else nullcontext()
    with scope:
        publication_state(project)
        if operation in {'2004','2005'} or (visual_mode is not None and operation in {'3003','3004'} and phase!='ON_DEMAND'):
            from weekly_injury_reports.report_phases import require_open
            if phase not in {'WEDNESDAY','SATURDAY'}:
                raise ValueError('Scheduled Injury operation requires explicit phase')
            require_open(season, week, phase, root=project/'weekly_injury_reports')
        if operation == '2003' and occurrence:
            # Reuse the producer's existing schedule bound; no HQ source validator.
            from rankings_window import require_window
            require_window(project, dict(season=season, week=week, occurrence=occurrence),
                           datetime.now(timezone.utc))
        if operation in ('2006','2007'):
            if __package__:
                from .statistics_bridge import authenticate
            else:
                sys.path.insert(0,str(Path(__file__).resolve().parent))
                from statistics_bridge import authenticate
            authenticate(project)
            if statistics_dependency is not None:
                from data_pipelines.statistics_refresh.operations import automatic_after_2001
                print(f'[{operation}] Coordinated after-2001 refresh [RUNNING]',flush=True)
                proof=automatic_after_2001(project,season,week,statistics_dependency,enabled=True)
                if evidence is not None:evidence['statistics_dependency_result']=proof
                success=proof.get('verified') is True and proof.get('data_verified') is True
                print(f'[{operation}] Coordinated after-2001 refresh ['+('OK' if success else 'FAILED')+']',flush=True)
                return success
        elif statistics_dependency is not None:
            raise ValueError('Statistics dependency belongs only to the shared operation')
        import main
        options=dict(include_visual_followups=False)
        if operation in ('2006','2007'):options['statistics_mode']=statistics_mode
        if visual_mode is not None and operation in {'3003','3004'} and phase=='ON_DEMAND':
            from weekly_injury_reports.on_demand import OnDemandSession
            options['injury_session']=OnDemandSession(season,week,root=project/'weekly_injury_reports')
        if operation == '2005' or visual_mode is not None:
            return bool(main.run_operations(list(choices), season, week,
                report_phase=phase, use_ollama=use_ollama, **options))
        return bool(main.run_operations([operation], season, week, **options))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True, type=Path)
    parser.add_argument('--operation', required=True)
    parser.add_argument('--season', required=True, type=int)
    parser.add_argument('--week', required=True, type=int)
    parser.add_argument('--phase', choices=MANUAL_INJURY_PHASES)
    parser.add_argument('--lease', required=True, type=Path)
    parser.add_argument('--occurrence')
    parser.add_argument('--deadline')
    parser.add_argument('--use-ollama', action='store_true')
    parser.add_argument('--visual-mode',choices=('full','visual'))
    parser.add_argument('--reuse-history',default='[]')
    parser.add_argument('--statistics-mode',choices=('data','full'),default='data')
    parser.add_argument('--statistics-dependency')
    args = parser.parse_args()
    project = args.project.resolve()
    sys.path.insert(0, str(project))
    os.chdir(project)
    evidence={}
    output=StepOutput(sys.stdout)
    try:
        with producer_lease(args.lease):
            sys.stdout=output
            output.context=dict(season=args.season,week=args.week,phase=args.phase)
            success=dispatch(project, args.operation, args.season, args.week, args.phase,
                             args.use_ollama, args.occurrence, args.deadline, args.visual_mode,
                             json.loads(args.reuse_history),output,evidence,statistics_mode=args.statistics_mode,
                             statistics_dependency=json.loads(args.statistics_dependency) if args.statistics_dependency else None)
            if args.visual_mode is None:
                for step in output.steps:
                    if step['state']=='OK': step['inputs']=producer_references(project,step['number'],args.season,args.week)
            if args.operation in ('2006','2007') and success:
                proof=producer_references(project,args.operation,args.season,args.week)
                evidence['statistics']=proof
                success=bool(proof and proof.get('verified') is True)
            return 0 if success else 1
    except WriterBusy as exc:
        print(str(exc), file=sys.stderr, flush=True)
        return BUSY
    except Exception as exc:
        print(f'{type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
        return 1
    finally:
        sys.stdout=output.stream
        print(EVIDENCE_PREFIX+json.dumps(dict(evidence,steps=output.steps)),flush=True)


if __name__ == '__main__':
    raise SystemExit(main())
