# Remote AI Bridge (RAB)

[简体中文](README_zh-CN.md) · [Windows desktop guide](README-DESKTOP-ZH.md) · [Changelog](CHANGELOG.md)

Remote AI Bridge is a Windows-local SSH reverse-tunnel manager with AI-assisted diagnostics. It connects an existing Windows loopback HTTP/Mixed proxy to an authorized Linux server's loopback endpoint. The R11 desktop candidate (`0.5.0rc11`) uses Vue 3 inside Edge WebView2, backed by a protected local FastAPI service.

## Features

- Managed SSH host fingerprint verification and key-based connections; existing proxy detection; start, stop, reconnect and health reporting.
- Server profiles, advanced settings, right-click removal of a stopped local profile only (does not revoke SSH credentials or change remote files).
- Layered read-only diagnostics using LangChain tool calling with explicit evidence checks; limited repair proposals require user confirmation and independent verification. Unknown evidence does not count as success.
- Ordinary DeepSeek conversation is separate from server diagnosis: one model request per AI chat turn, no tools or server metadata, up to six recent successful turns within a bounded context. Local status questions use actual runtime records. Saved API credentials use Windows current-user encryption and are not shown again.
- Normal exit closes owned connections and local service; owned Windows child processes run without visible console windows. Remote cleanup can still be delayed by network failures.

## Requirements and source quick start

Windows x64, Python 3.10+, Microsoft Edge WebView2 Runtime, Windows OpenSSH client, Node.js supported by `web/package.json`, and an existing local HTTP/Mixed proxy. A reachable Linux SSH server/account is required only for live connections. Use the actual SSH server fingerprint supplied by a trusted administrator.

From the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe -m pip install -e ".[desktop,test]"
Set-Location web
npm ci
npm run build
Set-Location ..
.\.venv\Scripts\python.exe desktop_entry.py
```

The desktop application uses a randomized loopback port with a local session check and a single-instance lock. It does not expose the API publicly. Server settings and encrypted API credentials stay in the user's local application-data directory, not the repository.

For development only, `rab serve` starts the existing loopback API, and `npm run dev` in `web/` starts the Vue development server. This is not a public API: never expose it to a LAN or the Internet.

### Offline regression and optional Windows packaging

```powershell
.\run_offline_tests.ps1 -PythonExe .\.venv\Scripts\python.exe
Set-Location web
npm test -- --run
npm run build
Set-Location ..
.\.venv\Scripts\python.exe -m pip install -e ".[build]"
.\build_desktop.ps1 -Python .\.venv\Scripts\python.exe
```

Build outputs are excluded from Git. The Windows build script requires a fresh output directory and validates the bundled OpenSSL and frozen source/assets. Keep a portable executable together with its `_internal` directory. See the [desktop guide](README-DESKTOP-ZH.md) for controls and limitations.

R11 was tested with 1,205 backend tests, 189 frontend tests, 37 native WebView2 synthetic scenarios, and an independent frozen-EXE cold-start check. Ordinary chat was verified through the actual DeepSeek SDK with mocked HTTP transport. These are local/synthetic acceptance results, not evidence of universal reliability or live-model quality. R11 did not connect to a real remote server or make paid model requests during acceptance.

## Authorized use and responsibility

The source code is publicly available. Use this project only for systems and accounts you own or are explicitly authorized to access or administer, in compliance with applicable laws, service terms, and organizational security policies. Do not use it for unauthorized access, disruption, theft of information, or circumvention of security controls. Review and confirm operations, especially actions that change settings. Do not enter secrets into the chat. External model providers may process submitted content and charge fees. Users are responsible for their own operations. The project source is licensed under the [MIT License](LICENSE). Third-party dependencies remain under their respective licenses. This authorized-use notice is a reminder about lawful operation, not an additional condition of the MIT License.
