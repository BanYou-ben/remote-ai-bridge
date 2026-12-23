param([Parameter(Mandatory=$true)][string]$Python)
$ErrorActionPreference='Stop'
$root=$PSScriptRoot
Set-Location -LiteralPath $root
if(!(Test-Path -LiteralPath (Join-Path $root 'web/dist/index.html'))){throw 'Build Vue dist first'}
$dist=Join-Path $root 'desktop-package-r11-final-corrected'
$work=Join-Path $root 'desktop-build-r11-final-corrected'
$spec=Join-Path $root 'desktop-spec-r11-final-corrected'
if(Test-Path -LiteralPath $dist){throw 'Existing output; choose fresh directory'}
New-Item -ItemType Directory -Path $spec -ErrorAction Stop | Out-Null
$env:PYTHONPATH=Join-Path $root 'desktop-deps'
$env:PYINSTALLER_CONFIG_DIR=Join-Path $root 'desktop-pyi-cache-r11-final-corrected'
$env:PYTHONDONTWRITEBYTECODE='1'
Get-ChildItem Env: | Where-Object {$_.Name -match '(?i)^(SSH_|OPENAI|DEEPSEEK|RAB_|LANGCHAIN|LANGSMITH)|(?:API|ACCESS|AUTH)[_\-]?(?:KEY|TOKEN)'} | ForEach-Object {[Environment]::SetEnvironmentVariable($_.Name,$null,'Process')}
& $Python -m PyInstaller --onedir --windowed --name RemoteAIBridge --distpath $dist --workpath $work --specpath $spec --paths $root --paths (Join-Path $root 'desktop-deps') --add-data ((Join-Path $root 'web/dist') + ';web/dist') --copy-metadata pywebview --copy-metadata langchain --copy-metadata langchain-core --copy-metadata langchain-deepseek --hidden-import uvicorn.loops.asyncio --hidden-import uvicorn.protocols.http.h11_impl --hidden-import uvicorn.lifespan.on --collect-submodules langchain.agents --collect-submodules langchain_deepseek --log-level WARN (Join-Path $root 'desktop_entry.py')
if($LASTEXITCODE -ne 0){throw 'PyInstaller build failed'}
$exe=Join-Path $dist 'RemoteAIBridge/RemoteAIBridge.exe'
if(!(Test-Path -LiteralPath $exe -PathType Leaf)){throw 'EXE missing'}
& $Python (Join-Path $root 'verify_frozen_openssl.py') (Split-Path -Parent $exe)
if($LASTEXITCODE -ne 0){throw 'Packaged OpenSSL dependency validation failed'}
& $Python (Join-Path $root 'verify_frozen_code.py') (Split-Path -Parent $exe)
if($LASTEXITCODE -ne 0){throw 'Packaged current-source validation failed'}
Write-Output "Portable build: $exe"