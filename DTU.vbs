Option Explicit
Dim shell, fs, result, root, config
Set shell = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
root = fs.GetParentFolderName(WScript.ScriptFullName)
config = fs.BuildPath(fs.GetParentFolderName(root), "TermGrid\config")
If Not fs.FolderExists(config) Then
    MsgBox "Missing TermGrid configuration folder: " & config, 16, "DTU"
    WScript.Quit 1
End If
shell.CurrentDirectory = root
On Error Resume Next
result = shell.Run("dotnet build launcher\DTU.csproj -c Release --nologo", 0, True)
If Err.Number <> 0 Or result <> 0 Then
    MsgBox "DTU could not build the launcher. Install the .NET 8 SDK and run dotnet build launcher\DTU.csproj -c Release for details.", 16, "DTU"
    WScript.Quit 1
End If
On Error GoTo 0
shell.CurrentDirectory = config
shell.Run """" & fs.BuildPath(root, "launcher\bin\Release\net8.0-windows\DTU.exe") & """ --standalone", 1, False
