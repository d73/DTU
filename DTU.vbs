Option Explicit
Dim shell, fs, result
Set shell = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
shell.CurrentDirectory = fs.GetParentFolderName(WScript.ScriptFullName)
On Error Resume Next
result = shell.Run("dotnet build launcher\DTU.csproj -c Release --nologo", 0, True)
If Err.Number <> 0 Or result <> 0 Then
    MsgBox "DTU could not build the launcher. Install the .NET 8 SDK and run dotnet build launcher\DTU.csproj -c Release for details.", 16, "DTU"
    WScript.Quit 1
End If
On Error GoTo 0
shell.Run "launcher\bin\Release\net8.0-windows\DTU.exe", 1, False
