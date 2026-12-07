Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
base = fso.GetParentFolderName(WScript.ScriptFullName)
scriptPath = base & "\WirelessUP.py"

Function HasPy(cmd)
  On Error Resume Next
  rc = sh.Run(cmd & " -c ""import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)""", 0, True)
  HasPy = (Err.Number = 0 And rc = 0)
  On Error GoTo 0
End Function

pyCmd = ""
If HasPy("pyw -3") Then
  pyCmd = "pyw -3"
ElseIf HasPy("pythonw") Then
  pyCmd = "pythonw"
ElseIf HasPy("py -3") Then
  pyCmd = "py -3"
ElseIf HasPy("python") Then
  pyCmd = "python"
End If

If pyCmd = "" Then
  MsgBox "Python 3.10+ tidak ditemukan. Pasang dari https://www.python.org/downloads/", 16, "WirelessUP"
  WScript.Quit 1
End If

sh.Run pyCmd & " """ & scriptPath & """ --tray --silent", 0, False
