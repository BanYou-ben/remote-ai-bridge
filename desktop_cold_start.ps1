# Cold-start test for the exact frozen portable build. Starts isolated empty-state
# test processes only. Never touches a pre-existing RAB process or user profile.
param([Parameter(Mandatory=$true)][string]$Exe)
$ErrorActionPreference='Stop'
$root=$PSScriptRoot
$path=(Resolve-Path -LiteralPath $Exe).Path
$expected=(Join-Path $root 'desktop-package-r11-final-corrected\RemoteAIBridge\RemoteAIBridge.exe')
if($path -ne $expected){throw 'Only the isolated final desktop candidate is authorized'}
$qa=Join-Path $root ('desktop-exe-qa-'+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $qa | Out-Null
foreach($n in @('USERPROFILE','HOME','APPDATA','LOCALAPPDATA','TEMP','TMP')){[Environment]::SetEnvironmentVariable($n,$qa,'Process')}
Get-ChildItem Env: | Where-Object {$_.Name -match '(?i)^(SSH_|OPENAI|DEEPSEEK|RAB_|LANGCHAIN|LANGSMITH)|(?:API|ACCESS|AUTH)[_\-]?(?:KEY|TOKEN)'} | ForEach-Object {[Environment]::SetEnvironmentVariable($_.Name,$null,'Process')}
$env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS='--disable-background-networking --disable-component-update'
$env:PYTHONPATH=$null
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$AE=[System.Windows.Automation.AutomationElement]
$scope=[System.Windows.Automation.TreeScope]
$owned=@()
$steps=New-Object System.Collections.Generic.List[string]
function Wait-Until([scriptblock]$Condition,[int]$Seconds=30){
  $sw=[Diagnostics.Stopwatch]::StartNew()
  while($sw.Elapsed.TotalSeconds -lt $Seconds){$value=& $Condition;if($value){return $value};Start-Sleep -Milliseconds 300}
  throw 'Expected application state not reached before timeout'
}
function Owned-Windows([int]$ProcId){
  $cond=New-Object System.Windows.Automation.PropertyCondition($AE::ProcessIdProperty,$ProcId)
  return @($AE::RootElement.FindAll($scope::Children,$cond) | ForEach-Object {$_})
}
function Find-DialogButton([int]$ProcId,[string]$AutomationId){
  $cond1=New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty,[System.Windows.Automation.ControlType]::Button)
  $cond2=New-Object System.Windows.Automation.PropertyCondition($AE::AutomationIdProperty,$AutomationId)
  $cond=New-Object System.Windows.Automation.AndCondition($cond1,$cond2)
  foreach($win in (Owned-Windows $ProcId)){
    if($win.Current.ClassName -ne '#32770'){continue}
    $btn=$win.FindFirst($scope::Descendants,$cond)
    if($btn){return $btn}
  }
}
function Click-Dialog([int]$ProcId,[string]$AutomationId){
  $btn=Wait-Until {Find-DialogButton $ProcId $AutomationId} 15
  $pattern=$btn.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
  $pattern.Invoke()
}
function Listening([int]$ProcId){
  return @(Get-NetTCPConnection -OwningProcess $ProcId -State Listen -ErrorAction SilentlyContinue)
}
function Mark([string]$Label){$steps.Add($Label);Write-Output "PASS $Label"}
function Start-QAExe {
  # This is the specific requested desktop UI under test; window is visible only
  # while native acceptance runs, never left running after this script.
  $p=Start-Process -FilePath $path -WorkingDirectory (Split-Path -Parent $path) -WindowStyle Normal -PassThru
  return $p
}
$result=[ordered]@{synthetic_empty_state=$true;exe_sha256=(Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLower();steps=$steps}
try{
  $first=Start-QAExe;$owned+=,$first
  $port=Wait-Until {
     $first.Refresh()
     if($first.HasExited){throw "Packaged application aborted: $($first.ExitCode)"}
     $rows=Listening $first.Id
     if($rows.Count -eq 1 -and $rows[0].LocalAddress -eq '127.0.0.1' -and $first.MainWindowHandle -ne 0){return $rows[0].LocalPort}
  } 60
  $result.port=$port
  $wnd=Wait-Until {
    foreach($win in (Owned-Windows $first.Id)){if($win.Current.Name -eq 'Remote AI Bridge' -and $win.Current.ClassName -ne '#32770'){return $win}}
  } 20
  $response=Invoke-WebRequest -Uri "http://127.0.0.1:$port/api/profiles" -SkipHttpErrorCheck -TimeoutSec 5
  if([int]$response.StatusCode -ne 403){throw 'Packaged API missing session protection'}
  Mark 'packaged EXE cold-start window and random protected loopback API'
  if(!(Test-Path -LiteralPath (Join-Path $qa 'RemoteAIBridge\DesktopData\.desktop-instance.lock') -PathType Leaf)){throw 'Frozen application did not create its state-dir single-instance lock'}
  Mark 'packaged state directory independent and real instance lock present'
  Write-Output 'CHECK duplicate instance native confirmation'
  $second=Start-QAExe;$owned+=,$second
  $popup=Wait-Until {
    $second.Refresh(); if($second.HasExited){throw "Duplicate process exited before message observation: $($second.ExitCode)"}
    foreach($win in (Owned-Windows $second.Id)){if($win.Current.ClassName -eq '#32770'){return $win}}
  } 25
  if((Listening $second.Id).Count -ne 0){throw 'second instance incorrectly started listening'}
  Click-Dialog $second.Id '1'
  if(!$second.WaitForExit(10000)){throw 'duplicate instance did not exit'}
  Mark 'second same-state packaged instance blocked with native message and no API port'
  $first.Refresh()
  Write-Output 'CHECK normal close cancellation'
  if(!$first.CloseMainWindow()){throw 'Main window close failed'}
  Click-Dialog $first.Id '2'
  Start-Sleep -Milliseconds 700
  $first.Refresh()
  if($first.HasExited -or (Listening $first.Id).Count -ne 1){throw 'Cancel unexpectedly stopped desktop'}
  Mark 'native close confirmation cancellation retains first instance'
  Write-Output 'CHECK normal close acceptance'
  if(!$first.CloseMainWindow()){throw 'second close request failed'}
  Click-Dialog $first.Id '1'
  if(!$first.WaitForExit(30000)){throw 'accepted close did not finish'}
  if((Listening $first.Id).Count -ne 0){throw 'port still owned after exit'}
  $result.port_closed=$true
  Mark 'accepted native close exits process and releases loopback port'
  $result.success=$true
}catch{
  $result.success=$false
  $result.failure=$_.Exception.Message
  Write-Output "FAIL $($result.failure)"
}finally{
  # Cleanup can only affect processes created above, all with distinct test
  # state and no actual profile. Never enumerate or terminate arbitrary RAB.
  foreach($p in $owned){
    $p.Refresh()
    if(!$p.HasExited){
      try{
        if($p.MainWindowHandle -ne 0){$null=$p.CloseMainWindow()}
        $b=Find-DialogButton $p.Id '1'
        if($b){$b.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()}
        $null=$p.WaitForExit(5000)
      }catch{}
      $p.Refresh()
      if(!$p.HasExited){
        # Explicitly owned, empty synthetic instance only; if abnormal startup
        # prevents graceful close, remove THIS test child, not any server.
        $p.Kill()
        $null=$p.WaitForExit(5000)
        $result.forced_test_cleanup=$true
      }
    }
  }
  $result|ConvertTo-Json -Depth 5|Set-Content -LiteralPath (Join-Path $qa 'result.json') -Encoding utf8
  Write-Output "QA_RESULT $(Join-Path $qa 'result.json')"
}
if(!$result.success){exit 1}