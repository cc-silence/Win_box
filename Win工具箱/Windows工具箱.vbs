Set fso = CreateObject("Scripting.FileSystemObject")
Set objShell = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
batPath = fso.BuildPath(baseDir, "Windows工具箱.bat")

If Not fso.FileExists(batPath) Then
    MsgBox "找不到工具箱启动文件：" & vbCrLf & batPath & vbCrLf & "请重新解压完整的工具箱文件。", vbCritical, "Windows工具箱"
    WScript.Quit 1
End If

mshtaPath = objShell.ExpandEnvironmentStrings("%SystemRoot%\System32\mshta.exe")
If Not fso.FileExists(mshtaPath) Then
    MsgBox "找不到系统组件 mshta.exe，无法启动界面。", vbCritical, "Windows工具箱"
    WScript.Quit 1
End If

objShell.Run Chr(34) & mshtaPath & Chr(34) & " " & Chr(34) & batPath & Chr(34), 0, False
Set objShell = Nothing
Set fso = Nothing
