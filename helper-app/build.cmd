@echo off
rem Builds the Thor Hub helper (helper-app\ThorHubHelper.apk). Needs JDK 17+ and the Android SDK.
rem Most people don't need this: the hub downloads the built helper from GitHub's Releases page.
set "HERE=%~dp0"
if not defined JAVA_HOME for /d %%J in ("C:\Program Files\Microsoft\jdk-21*" "C:\Program Files\Eclipse Adoptium\jdk-21*") do set "JAVA_HOME=%%~fJ"
if not defined ANDROID_HOME if exist "%LOCALAPPDATA%\Android\Sdk" set "ANDROID_HOME=%LOCALAPPDATA%\Android\Sdk"
if not defined ANDROID_HOME if exist "E:\dev\android-sdk" set "ANDROID_HOME=E:\dev\android-sdk"
call "%HERE%gradlew.bat" -p "%HERE%." assembleRelease --no-daemon -q || exit /b 1
copy /Y "%HERE%app\build\outputs\apk\release\app-release.apk" "%HERE%ThorHubHelper.apk" >nul
rem Its version number: the hub compares it with the device's and updates the helper when this one is newer.
copy /Y "%HERE%app\build\outputs\apk\release\output-metadata.json" "%HERE%ThorHubHelper.json" >nul
echo Built %HERE%ThorHubHelper.apk
