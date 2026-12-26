Option Explicit
Dim sh, fs, folder, script, command, failed
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
folder = fs.GetParentFolderName(WScript.ScriptFullName)
script = fs.BuildPath(folder, "START_MONITOR.pyw")
sh.CurrentDirectory = folder
On Error Resume Next
Err.Clear
sh.Run "pyw.exe -3 " & Chr(34) & script & Chr(34), 0, False
failed = (Err.Number <> 0)
If failed Then
    Err.Clear
    sh.Run "pythonw.exe " & Chr(34) & script & Chr(34), 0, False
    failed = (Err.Number <> 0)
End If
On Error GoTo 0
If failed Then
    MsgBox "Could not find windowed Python. Install Python 3 with the launcher enabled, or run START_MONITOR.pyw directly. For troubleshooting use START_DIAGNOSTIC.bat.", 16, "Harlo H15 Monitor"
End If
