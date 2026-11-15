"""Read-only formatting of recorded process evidence. No producer verification."""
import json
from collections import deque
from datetime import datetime,timezone
from pathlib import Path
import re


def redact(text):
    text=str(text)
    # Recorded legacy JSON envelopes may themselves contain JSON command arguments.
    for _ in range(3):text=text.replace('\\"','"')
    text=re.sub(r'(?im)^(\s*(?:authorization|proxy-authorization|cookie|set-cookie)\s*:\s*).*$',r'\1[REDACTED]',text)
    text=re.sub(r'(?i)(\bBearer\s+)[A-Za-z0-9._~+/-]+=*',r'\1[REDACTED]',text)
    key=r'[\w-]*(?:password|passwd|token|api[_-]?key|secret|cookie|authorization)[\w-]*'
    text=re.sub(r'(?i)(["\x27]?'+key+r'["\x27]?\s*[:=]\s*)("[^"\n]*"|\x27[^\x27\n]*\x27|[^\s,;&}]+)',r'\1[REDACTED]',text)
    text=re.sub(r'(?i)(--'+key+r'\s+)("[^"]*"|\x27[^\x27]*\x27|\S+)',r'\1[REDACTED]',text)
    text=re.sub(r'(?i)(["\x27]--?'+key+r'["\x27]\s*,\s*)("[^"\n]*"|\x27[^\x27\n]*\x27)',r'\1"[REDACTED]"',text)
    text=re.sub(r'(https?://)[^/@\s:]+:[^/@\s]+@',r'\1[REDACTED]@',text)
    text=re.sub(r'\b(?:sk-[A-Za-z0-9_-]{16,}|AKIA[A-Z0-9]{16})\b','[REDACTED]',text)
    return text


def _trace_context(lines):
    blocks=[];current=[];before=deque(maxlen=5);active=False;after=0
    for line in lines:
        if line.startswith('Traceback (most recent call last):'):
            if current:blocks.append(''.join(current))
            current=list(before);active=True;after=0
        if active or after:
            current.append(line)
            if active and re.match(r'^[\w.]+(?:Error|Exception|Interrupt|Exit|Warning)(?::|\s*$)',line):active=False;after=5
            elif not active:
                after-=1
                if not after:blocks.append(''.join(current));current=[]
        before.append(line)
    if current:blocks.append(''.join(current))
    return '\n'.join(blocks)


def compact_output(text,limit=60000):
    """Keep head/tail and complete Python traceback blocks, with explicit omissions."""
    text=redact(text)
    if len(text)<=limit:return text
    trace=_trace_context(text.splitlines(keepends=True))
    return (text[:limit//3]+'\n\n[OUTPUT OMITTED; full original log path below]\n\n'+
            trace+ '\n[TAIL CONTEXT]\n'+text[-limit//2:])


def read_log(path,root):
    if not path:return 'Not captured.'
    try:
        file=Path(path)
        if not file.is_absolute():file=Path(root)/file
        file=file.resolve()
        if not file.is_relative_to(Path(root).resolve()):return 'Unavailable: recorded path is outside the configured log directory.'
        if not file.is_file():return 'Unavailable: original log file was not found.'
        # Retained logs are read on the presentation worker, never Tk's UI thread.
        # Avoid unbounded reads; retain traceback lines even in a very large file.
        if file.stat().st_size<=32*1024*1024:
            return compact_output(file.read_text(encoding='utf-8',errors='replace'))
        head=[];tail=deque()
        with file.open(encoding='utf-8',errors='replace') as stream:
            def recorded_lines():
                size=tail_size=0
                for line in stream:
                    if size<20000:head.append(line)
                    size+=len(line);tail.append(line);tail_size+=len(line)
                    while tail_size>30000 and len(tail)>1:tail_size-=len(tail.popleft())
                    yield line
            trace=_trace_context(recorded_lines())
        return redact(''.join(head)+'\n[LARGE LOG: middle output omitted; tracebacks retained]\n'+trace+'\n[TAIL]\n'+''.join(tail))
    except OSError as exc:return 'Unavailable: '+redact(exc)


def process_evidence(run,events,log_root):
    try:result=json.loads(run.get('result') or '{}') if isinstance(run.get('result'),str) else run.get('result') or {}
    except (ValueError,TypeError):result={}
    execution=result.get('execution') or {}
    # The installed launcher records these paths when the child starts, before a
    # final result exists. Reuse that event; never guess filenames or write state.
    if not execution:
        for event in reversed(events):
            try:data=json.loads(event.get('data') or '{}') if isinstance(event.get('data'),str) else event.get('data') or {}
            except (ValueError,TypeError):continue
            if data.get('stdout_path') or data.get('stderr_path'):
                execution=data;break
    stages=[(name,value) for name,value in execution.items() if isinstance(value,dict)] if not any(k in execution for k in ('command','arguments','exit_code')) else [('process',execution)]
    stdout=[];stderr=[];commands=[];codes=[];paths=[];latest_output=None
    for name,value in stages:
        command=value.get('command') or ([value.get('interpreter',''),*value.get('arguments',[])])
        if any(command):commands.append(name+': '+json.dumps(command,ensure_ascii=False))
        if value.get('exit_code') is not None:codes.append((name,value['exit_code']))
        for key,destination in (('stdout_path',stdout),('stderr_path',stderr)):
            if value.get(key):
                paths.append(key+': '+str(value[key]));destination.append(read_log(value[key],log_root))
                file=Path(value[key])
                if not file.is_absolute():file=Path(log_root)/file
                try:
                    if file.resolve().is_relative_to(Path(log_root).resolve()) and file.stat().st_size:
                        at=datetime.fromtimestamp(file.stat().st_mtime,timezone.utc).isoformat()
                        latest_output=max(latest_output,at) if latest_output else at
                except OSError:pass
        for event in value.get('events',[]):
            if isinstance(event,dict):
                text=event.get('message') or event.get('error')
                if text:stdout.append(str(text))
    if not stdout and not stderr:
        for event in events:
            raw=event.get('data') or '{}'
            try:data=json.loads(raw) if isinstance(raw,str) else raw
            except (ValueError,TypeError):data={}
            if data.get('kind') in ('producer_log','failure'):stdout.append(str(data.get('message') or data.get('error') or ''))
    if run.get('log_path'):paths.append('Original event log: '+run['log_path'])
    output='\n'.join(stdout);errors='\n'.join(stderr)
    meaningful=[line for line in (errors+'\n'+output).splitlines() if re.search(r'(?i)error|exception|traceback|replacement loses|incomplete|withheld|failed|recovery.required',line)]
    error=compact_output('\n'.join(meaningful[-20:]) or run.get('error') or result.get('error') or 'No exception or error text was captured.',12000)
    return dict(stdout=compact_output(output) if output else 'Empty (captured stdout log).' if stdout else 'Not captured.',
        stderr=compact_output(errors) if errors else 'Empty (captured stderr log).' if stderr else 'Not captured.',error=error,
        traceback_recorded='Traceback (most recent call last):' in output+errors,
        command=redact('\n'.join(commands) or 'Not recorded.'),exit_code=execution.get('exit_code',result.get('exit_code',codes[-1][1] if codes else None)),
        latest_output_at=latest_output,
        paths=redact('\n'.join(paths) or 'Not recorded.'),publication=redact(json.dumps(result.get('producer_result') or result.get('publication_outcome') or 'No explicit publication outcome recorded.',ensure_ascii=False)))


def reports(detail):
    """One shared three-section view and clipboard report for existing detail panels."""
    run,view=detail['run'],detail['view'];e=detail['diagnostics']
    from .board_runtime import duration_label
    origin={'manual':'Run Now','catch_up':'Catch-up','scheduled':'Scheduled','dependency':'Dependency'}.get(view['trigger'],view['trigger'])
    summary=(f"Operation {view['display_number']} — {view['operation']}\nRun #{view['run_id']}\n"
        f"Period: {view['period']}\nStatus: {view['state']}\nOrigin: {origin}\n"
        f"Started: {view.get('started_at') or 'Not recorded'}\nCompleted: {view.get('ended_at') or 'Not recorded'}\n"
        f"Duration: {duration_label(view['elapsed_seconds'])}\nLatest output: {e.get('latest_output_at') or 'No output received'}\nExit code: {e['exit_code'] if e['exit_code'] is not None else 'Not recorded'}\n")
    if view.get('producer_step'):
        summary=(f"{view['display_number']} \u2014 {view['operation']}\nRun #{view['run_id']}\n"
            f"{view['run_date']} \u2014 {view['state']}\nLast Ran: {view['last_ran_label']}\n"
            f"Next Run: {view['next_run_label']}\nRuntime: {duration_label(view['elapsed_seconds'])}\n")
    failed=view['request_state']=='FAILED'
    terminal=(('RECORDED ERROR\n'+e['error']+'\n\n'+('Python traceback is included below.' if e['traceback_recorded'] else 'No Python traceback was captured.')+'\n\n') if failed else 'LIVE PRODUCER OUTPUT\n' if view['request_state']=='RUNNING' else 'RECORDED PRODUCER OUTPUT\n')
    terminal+='STDERR\n'+e['stderr']+'\n\nSTDOUT / CONTEXT\n'+e['stdout']+'\n\nPUBLICATION OUTCOME\n'+e['publication']
    technical='COMMAND / ARGUMENTS\n'+e['command']+'\n\nORIGINAL LOG PATHS\n'+e['paths']+'\n\nRECORDED METADATA\n'+json.dumps(run,indent=2,ensure_ascii=False)
    if detail.get('technical_context'):
        technical+='\n\nEXECUTION RELATIONSHIPS AND TIMING\n'+json.dumps(detail['technical_context'],indent=2,ensure_ascii=False)
    sections=tuple(redact(x) for x in (summary,terminal,technical))
    copy=redact(summary+'\n'+(terminal if failed else 'RECORDED RESULTS\n'+e['stdout']+'\n'+e['publication'])+'\n\nCOMMAND\n'+e['command']+'\n\nORIGINAL LOG PATHS\n'+e['paths'])
    return sections,copy
