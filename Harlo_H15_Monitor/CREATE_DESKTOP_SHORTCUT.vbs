Option Explicit
Dim sh, fs, folder, link, desktop, launcher
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
folder = fs.GetParentFolderName(WScript.ScriptFullName)
desktop = sh.SpecialFolders("Desktop")
launcher = fs.BuildPath(folder, "START_MONITOR.vbs")
Set link = sh.CreateShortcut(fs.BuildPath(desktop, "Harlo H15 Monitor.lnk"))
link.TargetPath = sh.ExpandEnvironmentStrings("%SystemRoot%\System32\wscript.exe")
link.Arguments = Chr(34) & launcher & Chr(34)
link.WorkingDirectory = folder
link.IconLocation = fs.BuildPath(folder, "Harlo_H15.ico") & ",0"
link.Description = "Harlo H15 Monitor - read-only local monitoring"
link.Save
MsgBox "Harlo H15 Monitor desktop shortcut created.", 64, "Harlo H15 Monitor"
