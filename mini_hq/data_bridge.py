"""Isolated Den data adapter entrypoint; authenticate in a separate interpreter."""
import argparse, hashlib, json, sys
from pathlib import Path

def run(action,project,season,context):
    contract=json.loads((Path(__file__).resolve().parents[1]/'config/data_producer_contract.json').read_bytes())
    for relative,expected in contract['files'].items():
        path=(project/relative).resolve()
        if not path.is_relative_to(project) or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
            raise ValueError('Data producer source contract differs: '+relative)
    from hq_data_execution import run as producer_run
    if context.get('season')!=season: raise ValueError('Season mismatch')
    return producer_run(action,project,context)

def main():
    p=argparse.ArgumentParser();p.add_argument('action',choices=('prepare','execute','authenticate'))
    p.add_argument('--project',required=True);p.add_argument('--season',required=True,type=int);p.add_argument('--context',required=True)
    a=p.parse_args();project=Path(a.project).resolve();sys.path.insert(0,str(project))
    try:
        result=run(a.action,project,a.season,json.loads(a.context))
        print(json.dumps(dict(kind='result',action=a.action,result=result)),flush=True);return 0
    except Exception as exc:
        print(json.dumps(dict(kind='failure',action=a.action,error=str(exc))),flush=True);return 1
if __name__=='__main__':raise SystemExit(main())
