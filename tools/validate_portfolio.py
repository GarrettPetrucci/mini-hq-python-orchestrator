"""Validate a disposable portfolio copy, with no network, subprocess or GUI startup.

Requires Python 3.11 and the project's existing requirements. This deliberately
does not discover the entire historical test suite or load a production runtime.
"""
import ast
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]

def public_files():
    """Review publishable paths; ignore Git administration and local runtime/setup."""
    for directory,dirs,names in os.walk(ROOT):
        dirs[:]=[d for d in dirs if d not in {'.git','.venv','venv','__pycache__','runtime','.tmp','.codex_work'}]
        for name in names:
            path=Path(directory)/name
            if path==ROOT/'config/app.json':continue
            yield path

def structural_checks():
    issues=[];python=list((ROOT/'mini_hq').glob('*.py'))+list((ROOT/'tests').glob('*.py'))+[Path(__file__)]
    for path in python:
        tree=ast.parse(path.read_text(encoding='utf-8-sig'),filename=str(path))
        if path.parent.name=='mini_hq':
            for node in ast.walk(tree):
                if isinstance(node,ast.ImportFrom) and node.level and node.module:
                    base=path.parent
                    for _ in range(node.level-1):base=base.parent
                    target=base.joinpath(*node.module.split('.'))
                    if not target.with_suffix('.py').is_file() and not (target/'__init__.py').is_file():
                        issues.append('Missing relative import: '+path.name+':'+str(node.lineno))
    links=0;diagrams=0
    for path in (p for p in public_files() if p.suffix=='.md'):
        if any(part in ('.tmp','runtime','.venv') for part in path.relative_to(ROOT).parts):continue
        text=path.read_text(encoding='utf-8')
        for match in re.finditer(r'!?\[[^\]]*\]\(([^\s)]+)\)',text):
            url=match.group(1).strip('<>')
            if '://' in url or url.startswith('#'):continue
            links+=1
            if not (path.parent/url.split('#')[0]).resolve().exists():issues.append('Broken Markdown link in '+str(path.relative_to(ROOT)))
        for block in re.findall(r'```mermaid\s*\n(.*?)```',text,re.S):
            diagrams+=1
            # Delimiter/diagram-type lint only; no claim of a Mermaid renderer pass.
            if not block.lstrip().startswith('flowchart '):issues.append('Unexpected Mermaid type')
            if block.count('[')!=block.count(']') or block.count('{')!=block.count('}'):issues.append('Unbalanced Mermaid delimiters')
    forbidden=[];sensitive=[]
    patterns={
        'personal_path':re.compile(r'(?:[A-Za-z]:[\\/](?:Users|home)[\\/][^\s\"\'<>]+|/home/[^/\s]+)',re.I),
        'token':re.compile(r'\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16})\b'),
        'private_key':re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----'),
        'credential_literal':re.compile(r'(?:api[_-]?key|password|access[_-]?token|secret|authkey)\s*[:=]\s*[\"\'][^\"\'\r\n]{8,}[\"\']',re.I),
        'email':re.compile(r'\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b',re.I),
    }
    for p in public_files():
        rel=p.relative_to(ROOT)
        if any(part in ('runtime','.venv','venv','__pycache__','.git','.aws','.codex','.codex_work') for part in rel.parts) or p.suffix.lower() in ('.sqlite3','.db','.key','.pem','.pfx','.log','.jsonl','.lease','.lock','.zip') or p.name.endswith(('-wal','-shm')) or p.name.startswith('.env'):
            # Disposable test artifacts are created only after this check.
            forbidden.append(rel.as_posix())
        if p.suffix.lower() in ('.py','.md','.json','.txt','.ps1','.vbs'):
            content=p.read_text(encoding='utf-8-sig',errors='replace')
            # The validator contains literal detector examples, not credentials.
            if p.resolve()==Path(__file__).resolve():continue
            for kind,pattern in patterns.items():
                for number,line in enumerate(content.splitlines(),1):
                    if pattern.search(line):sensitive.append(dict(path=rel.as_posix(),line=number,kind=kind))
    if forbidden:issues.append('Forbidden exported files: '+str(len(forbidden)))
    if sensitive:issues.append('Sensitive pattern matches: '+str(len(sensitive)))
    original=json.loads((ROOT/'evidence/source_accounting.json').read_text(encoding='utf-8'))['files']
    accounting=json.loads((ROOT/'evidence/source_accounting.json').read_text(encoding='utf-8'))
    original+=accounting.get('added_assets',[])
    if accounting.get('added_screenshot'):
        original.append(accounting['added_screenshot'])
    accounted=0
    for item in original:
        if item.get('export_path'):target=ROOT/item['export_path']
        elif item['action']=='copied unchanged':target=ROOT/item['path']
        elif item['action']=='copied unchanged to screenshots/':target=ROOT/'screenshots'/Path(item['path']).name
        else:continue
        if not target.exists() or hashlib.sha256(target.read_bytes()).hexdigest()!=item['sha256']:
            issues.append('Source hash mismatch: '+item['path'])
        accounted+=1
    return dict(python_files_parsed=len(python),relative_imports='checked',markdown_links=links,
        mermaid_blocks=diagrams,mermaid_validation='delimiter/type lint only; no rendering engine',
        unchanged_source_files_checked=accounted,forbidden=forbidden,sensitive=sensitive,issues=issues)

def asset_check(app):
    """Load/render active visual code only; no Tk Application, host or FFP call."""
    from mini_hq.scene import RoomRenderer
    from mini_hq.npc import AnimatedSprite,EmoteSprite,Employee
    renderer=RoomRenderer(ROOT,app)
    sprite=AnimatedSprite(ROOT,app['small_abby'],app['reference_size'])
    emotes=EmoteSprite(ROOT,app['small_abby']['emotes'],app['reference_size'])
    employee=Employee(app['small_abby'])
    for _ in range(150):employee.advance(.1)
    for size in ((600,350),(1200,700)):
        frame=renderer.render(size,['OFFLINE ASSET CHECK'])
        assert frame.size==size
        for state in sprite.frames:
            for second in (0,.15,.3):sprite.project(renderer.original.size,size,employee.position,state=state,seconds=second)
        for name in emotes.manifest['icons']:
            emotes.project(renderer.original.size,size,employee.position,app['small_abby']['height'],name)
    return dict(viewports=[[600,350],[1200,700]],animation_states=len(sprite.frames),
        unique_frame_files=len({name for info in sprite.manifest['states'].values() for name in info['frames']}),
        emote_icons=len(emotes.manifest['icons']),ffp_used=False,gui_host_started=False,passed=True)

def main():
    if sys.version_info[:2]!=(3,11):raise SystemExit('Use Python 3.11')
    summary=structural_checks()
    if summary['issues']:
        print(json.dumps(summary,indent=2));return 1
    # A copied validation layout is provided by the audit, or this root is used
    # only after the caller explicitly creates the ignored example config.
    if not (ROOT/'config/app.json').is_file():
        print('Copy config/app.example.json to config/app.json in a disposable checkout first.');return 1
    sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
    temp=ROOT/'tests/.tmp';temp.mkdir(exist_ok=True)

    def guard(event,args):
        if event in ('subprocess.Popen','os.system','os.startfile','socket.connect','socket.bind'):
            raise PermissionError('Portfolio validation blocks '+event)
        if event=='sqlite3.connect':
            database=Path(args[0]).resolve()
            if not database.is_relative_to(temp.resolve()):raise PermissionError('SQLite outside disposable fixtures')
        if event=='open' and isinstance(args[0],(str,bytes,os.PathLike)):
            flags=args[2]
            if isinstance(flags,int) and flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC|os.O_APPEND):
                if not Path(os.fsdecode(args[0])).resolve().is_relative_to(temp.resolve()):
                    raise PermissionError('Write outside disposable fixtures')
        if event=='os.mkdir':
            path=Path(args[0]).resolve()
            if not path.is_relative_to(temp.resolve()):raise PermissionError('mkdir outside disposable fixtures')
    sys.addaudithook(guard)
    from mini_hq.config import load_config,load_operations
    from mini_hq.department_catalog import catalog
    app,workflows=load_config()
    summary['config']=dict(workflows=len(workflows),operations=len(load_operations()),catalog_entries=len(catalog()))
    summary['asset_check']=asset_check(app)
    import test_weekly,test_foundation
    names=[
        'test_demo_queued_running_progress_success','test_worker_failure_is_independent',
        'test_demo_approval_can_be_granted','test_demo_approval_rejection',
        'test_duplicate_job_prevented','test_simultaneous_submissions_create_one_job',
        'test_dependency_waits_then_runs','test_dependency_failure_propagates_only_to_dependent',
        'test_dependency_conflict_does_not_leave_orphaned_parent','test_persistence_and_structured_logs',
    ]
    suite=unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(test_weekly.PeriodTests),
        unittest.TestSuite(test_foundation.FoundationTest(name) for name in names)])
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    summary.update(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),
        skipped=len(result.skipped),passed=result.wasSuccessful(),
        execution_scope='Disposable fixture SQLite and manual demo ticks only; no GUI/host/scheduler startup or producer')
    print(json.dumps(summary,indent=2))
    return 0 if result.wasSuccessful() else 1

if __name__=='__main__':raise SystemExit(main())
