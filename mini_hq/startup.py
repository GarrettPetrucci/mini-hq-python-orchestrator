"""Explicit, reversible current-user Task Scheduler registration. No import effects."""
import getpass
import hashlib
import json
from pathlib import Path
import subprocess
from .config import ROOT


class StartupManager:
    def __init__(self,root=ROOT):
        self.root=Path(root).resolve()
        identity=getpass.getuser()+str(self.root).casefold()
        self.name='Mini HQ Background - '+hashlib.sha256(identity.encode()).hexdigest()[:12]
        self.description='Mini HQ Phase 3A owned startup: '+str(self.root)
        self.python=self.root/'.venv/Scripts/pythonw.exe'
        self.arguments='-B -m mini_hq --background --data-dir "'+str(self.root/'runtime')+'"'

    def _run(self,body):
        def quote(value):
            return "'"+str(value).replace("'","''")+"'"
        script="$ErrorActionPreference='Stop'\n"+f'$taskName={quote(self.name)}\n$owner={quote(self.description)}\n'
        script+=f'$python={quote(self.python)}\n$arguments={quote(self.arguments)}\n$project={quote(self.root)}\n'
        script+=body
        result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',script],
            capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=30,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or result.stdout.strip())
        return json.loads(result.stdout.lstrip('\ufeff'))

    def status(self):
        return self._run('''
$t=Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($null -eq $t) { @{exists=$false;enabled=$false;verified=$false;name=$taskName} | ConvertTo-Json -Compress; exit }
$a=@($t.Actions)
$verified=($t.Description -eq $owner -and $a.Count -eq 1 -and $a[0].Execute -eq $python -and $a[0].Arguments -eq $arguments -and $a[0].WorkingDirectory -eq $project -and $t.Principal.RunLevel -eq 'Limited' -and $t.Principal.LogonType -eq 'Interactive')
@{exists=$true;enabled=($t.State -ne 'Disabled');verified=$verified;name=$taskName;execute=$a[0].Execute;arguments=$a[0].Arguments} | ConvertTo-Json -Compress
''')

    def set_enabled(self,enabled):
        if enabled and not self.python.is_file():
            raise ValueError('The project pythonw.exe is missing')
        body='''
$t=Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($null -ne $t -and $t.Description -ne $owner) { throw 'Task name is owned by another application; refusing to replace it' }
'''
        if enabled:
            body+='''
$user=[Security.Principal.WindowsIdentity]::GetCurrent().Name
$action=New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $project
$trigger=New-ScheduledTaskTrigger -AtLogOn -User $user
$principal=New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $taskName -Description $owner -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
'''
        else:
            body+="if ($null -ne $t) { Disable-ScheduledTask -TaskName $taskName | Out-Null }\n"
        self._run(body+"@{updated=$true} | ConvertTo-Json -Compress")
        status=self.status()
        if enabled and not (status['enabled'] and status['verified']):
            raise RuntimeError('Startup registration did not verify')
        if not enabled and status['enabled']:
            raise RuntimeError('Startup task is still enabled')
        return status
