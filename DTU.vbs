Option Explicit
Dim shell, fs, root, config, exe, primary, alternate
Set shell = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
root = fs.GetParentFolderName(WScript.ScriptFullName)
config = fs.BuildPath(root, "TermGrid\config")
If Not fs.FolderExists(config) Then
    MsgBox "Missing TermGrid configuration folder: " & config, 16, "DTU"
    WScript.Quit 1
End If
shell.CurrentDirectory = root
' Picker.cs resolves the repository four levels above either output directory.
primary = "launcher\bin\Release\net8.0-windows"
alternate = primary & "-alternate"
exe = primary
If Not IsCurrent(primary) Then
    If IsCurrent(alternate) Then
        exe = alternate
    ElseIf Not BuildLauncher(primary) Then
        ' A running Team Builder can keep the previous executable locked.
        If Not BuildLauncher(alternate) Then
            MsgBox "DTU could not build the launcher. Run dotnet build launcher\DTU.csproj -c Release for details.", 16, "DTU"
            WScript.Quit 1
        End If
        exe = alternate
    End If
End If
exe = fs.BuildPath(root, exe & "\DTU.exe")
shell.CurrentDirectory = config
shell.Run """" & exe & """ --import-profiles", 1, False

Function IsCurrent(folder)
    Dim assembly, source
    IsCurrent = False
    assembly = fs.BuildPath(folder, "DTU.dll")
    If Not fs.FileExists(folder & "\DTU.exe") Or Not fs.FileExists(assembly) Then Exit Function
    For Each source In fs.GetFolder(fs.BuildPath(root, "launcher")).Files
        Select Case LCase(fs.GetExtensionName(source.Name))
            Case "cs", "csproj", "ico", "manifest"
                If source.DateLastModified > fs.GetFile(assembly).DateLastModified Then Exit Function
        End Select
    Next
    IsCurrent = True
End Function

Function BuildLauncher(folder)
    Dim result
    On Error Resume Next
    result = shell.Run("dotnet build launcher\DTU.csproj -c Release --nologo -p:CopyRetryCount=0 -o " & folder, 0, True)
    BuildLauncher = (Err.Number = 0 And result = 0)
End Function
