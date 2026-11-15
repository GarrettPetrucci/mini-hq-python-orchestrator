"""Thin source authentication and FFP read-only delegation for 2006/2007."""
import hashlib,json,sys
from datetime import datetime
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
IDS={'refresh_player_usage':'2006','refresh_defense_vs_position':'2007'}

def authenticate(project):
    project=Path(project).resolve();contract=json.loads((ROOT/'config/statistics_producer_contract.json').read_bytes())
    if contract.get('schema')!='mini-hq.statistics-producers.v1':raise ValueError('Unsupported statistical source contract')
    for relative,expected in contract['files'].items():
        path=project/relative
        if path.resolve().is_relative_to(project) is False or '..' in Path(relative).parts:raise ValueError('Unsafe source contract path')
        if hashlib.sha256(path.read_bytes()).hexdigest()!=expected:raise ValueError('Statistical source authentication failed: '+relative)
    return contract

def inspect_saved(project,identifier,season,week):
    authenticate(project);sys.path.insert(0,str(Path(project).resolve()))
    from data_pipelines.statistics_refresh.operations import verify_saved,plan
    number=IDS[identifier];proposal=plan(project,season,week)
    try:proof=verify_saved(project,number,season,week)
    except (ValueError,OSError,KeyError) as exc:
        return dict(verified=False,execution_verified=False,publications=[],issues=[str(exc)],statistics_plan=proposal,
                    summary='Shared statistics unavailable or withheld: '+str(exc))
    return dict(verified=proof['data_verified'],execution_verified=False,statistics_plan=proposal,statistics=proof,
        publications=[dict(authenticated=True,version=proof['generation'],completed_game_week=proof['completed_week'])] if proof['data_verified'] else [],
        issues=[],summary=proof['status']+'; '+proof['disclosure'])

def verified_envelope(evidence,number,parameters,exit_code,*,expected_window=None):
    """Transport checks only; the authenticated FFP child owns validation."""
    proof=evidence.get('statistics') or {}
    if number not in ('2006','2007') or exit_code!=0:return False
    if (proof.get('operation'),proof.get('season'),proof.get('report_week'))!=(number,parameters['season'],parameters['week']):return False
    if proof.get('verified') is not True or proof.get('shared_operations')!=['2006','2007']:return False
    if not any(s.get('number')==number and s.get('state')=='OK' for s in evidence.get('steps',[])):return False
    try:at=datetime.fromisoformat(proof['verified_at'])
    except (KeyError,TypeError,ValueError):return False
    if at.tzinfo is None or (expected_window is not None and not expected_window[0]<=at<=expected_window[1]):return False
    if proof.get('applicable') is False:
        return proof.get('status')=='not_applicable' and parameters['week']==1 and proof.get('completed_week') is None
    if proof.get('data_verified') is not True or proof.get('completed_week')!=parameters['week']-1:return False
    generation=proof.get('generation');artifacts=proof.get('artifacts')
    if proof.get('status') not in ('verified_existing_baseline','verified_coordinated_commit'):return False
    if (proof.get('source_generation') or {}).get('week')!=proof['completed_week']:return False
    return (isinstance(generation,str) and len(generation)==64 and all(c in '0123456789abcdef' for c in generation)
            and isinstance(artifacts,dict) and bool(artifacts)
            and all(isinstance(v,str) and len(v)==64 and all(c in '0123456789abcdef' for c in v) for v in artifacts.values()))
