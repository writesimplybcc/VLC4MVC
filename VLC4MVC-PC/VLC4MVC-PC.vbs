Set fso = CreateObject("Scripting.FileSystemObject")
appDir = fso.GetParentFolderName(WScript.ScriptFullName)
Set shell = CreateObject("WScript.Shell")
args = ""
For Each a In WScript.Arguments
    args = args & " """ & a & """"
Next
shell.Run "pythonw.exe """ & appDir & "\src\main.py""" & args, 0, False
