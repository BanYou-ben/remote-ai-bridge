param([string]$PythonExe = "python", [Parameter(ValueFromRemainingArguments=$true)][string[]]$Tests)
$root=$PSScriptRoot
$homeDir=Join-Path $root ('qa-home-'+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $homeDir | Out-Null
foreach($name in @('USERPROFILE','HOME','APPDATA','LOCALAPPDATA','TEMP','TMP')){[Environment]::SetEnvironmentVariable($name,$homeDir,'Process')}
Get-ChildItem Env: | Where-Object {$_.Name -match '(?i)^(SSH_|OPENAI|DEEPSEEK|RAB_|LANGCHAIN|LANGSMITH)|(?:API|ACCESS|AUTH)[_\-]?(?:KEY|TOKEN)'} | ForEach-Object {[Environment]::SetEnvironmentVariable($_.Name,$null,'Process')}
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
& $PythonExe (Join-Path $root 'offline_test.py') @Tests
exit $LASTEXITCODE
