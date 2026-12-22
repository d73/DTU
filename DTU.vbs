Option Explicit
Dim shell, fs, result, root, config, exe, assembly, source, rebuild
Set shell = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
root = fs.GetParentFolderName(WScript.ScriptFullName)
config = fs.BuildPath(root, "TermGrid\config")
If Not fs.FolderExists(config) Then
    MsgBox "Missing TermGrid configuration folder: " & config, 16, "DTU"
    WScript.Quit 1
End If
shell.CurrentDirectory = root
Dim hostDir, hostDll
hostDir = fs.BuildPath(root, "TermGrid\desktop")
hostDll = fs.BuildPath(hostDir, "bin\Release\net8.0-windows\TermGrid.dll")
rebuild = Not fs.FileExists(hostDll) Or Not fs.FileExists(fs.BuildPath(fs.GetParentFolderName(hostDll), "TermGrid.exe"))
If Not rebuild Then
    For Each source In fs.GetFolder(hostDir).Files
        Select Case LCase(fs.GetExtensionName(source.Name))
            Case "cs", "csproj"
                If source.DateLastModified > fs.GetFile(hostDll).DateLastModified Then rebuild = True
        End Select
    Next
End If
If rebuild Then
    On Error Resume Next
    result = shell.Run("dotnet build TermGrid\desktop -c Release --nologo", 0, True)
    If Err.Number <> 0 Or result <> 0 Then
        MsgBox "DTU could not build WebView2. Install the .NET 8 SDK and run dotnet build TermGrid\desktop -c Release for details.", 16, "DTU"
        WScript.Quit 1
    End If
    On Error GoTo 0
End If
exe = fs.BuildPath(root, "launcher\bin\Release\net8.0-windows\DTU.exe")
assembly = fs.BuildPath(fs.GetParentFolderName(exe), "DTU.dll")
rebuild = Not fs.FileExists(exe) Or Not fs.FileExists(assembly)
If Not rebuild Then
    For Each source In fs.GetFolder(fs.BuildPath(root, "launcher")).Files
        Select Case LCase(fs.GetExtensionName(source.Name))
            Case "cs", "csproj", "ico", "manifest"
                If source.DateLastModified > fs.GetFile(assembly).DateLastModified Then rebuild = True
        End Select
    Next
End If
If rebuild Then
On Error Resume Next
result = shell.Run("dotnet build launcher\DTU.csproj -c Release --nologo", 0, True)
If Err.Number <> 0 Or result <> 0 Then
    MsgBox "DTU could not build the launcher. Install the .NET 8 SDK and run dotnet build launcher\DTU.csproj -c Release for details.", 16, "DTU"
    WScript.Quit 1
End If
On Error GoTo 0
End If
shell.CurrentDirectory = config
shell.Run """" & exe & """ --import-profiles", 1, False
