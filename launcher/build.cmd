@echo off
rem Builds "Thor Hub.exe" in the main folder from Launcher.cs, with the C# compiler that comes with Windows.
set "HERE=%~dp0"
"%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /optimize+ ^
  /win32icon:"%HERE%..\hub\thor_hub.ico" /out:"%HERE%..\Thor Hub.exe" ^
  /r:System.Windows.Forms.dll /r:System.Drawing.dll "%HERE%Launcher.cs" || exit /b 1
echo Built "%HERE%..\Thor Hub.exe"
