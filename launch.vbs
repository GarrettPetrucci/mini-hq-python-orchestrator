Option Explicit
Dim shell, fso, project, python
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
project = fso.GetParentFolderName(WScript.ScriptFullName)
python = fso.BuildPath(project, ".venv\Scripts\pythonw.exe")
shell.CurrentDirectory = project
shell.Run Chr(34) & python & Chr(34) & " -B -m mini_hq", 0, False
