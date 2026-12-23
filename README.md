# Remote AI Bridge

[简体中文](README_zh-CN.md) · [Desktop guide (中文)](README-DESKTOP-ZH.md) · [Changelog](CHANGELOG.md)

**Let your authorized Linux research server use your Windows local proxy, without manually managing SSH reverse tunnels.** Connect, monitor, diagnose and safely recover from connection failures in one desktop app.

[**Download for Windows x64 — v0.5.0-rc11 (pre-release)**](https://github.com/BanYou-ben/remote-ai-bridge/releases/download/v0.5.0-rc11/Remote-AI-Bridge-v0.5.0-rc11-windows-x64-portable.zip)

[Release notes & prerequisites](https://github.com/BanYou-ben/remote-ai-bridge/releases/tag/v0.5.0-rc11) · [SHA-256 checksums](https://github.com/BanYou-ben/remote-ai-bridge/releases/download/v0.5.0-rc11/SHA256SUMS.txt) · [Previous stable release v0.4.0](https://github.com/BanYou-ben/remote-ai-bridge/releases/tag/v0.4.0)

![R11 Windows desktop showing connection status, tunnel endpoints and optional AI assistant; synthetic server profile](docs/media/r11-desktop.png)

*Actual R11 desktop screenshot with synthetic test data. The AI assistant is optional.*

## Get started

1. On Windows 10/11 x64, install the official [Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/), [.NET Framework 4.8+](https://dotnet.microsoft.com/download/dotnet-framework/net48), [Visual C++ x64 Redistributable](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist) and [OpenSSH Client](https://learn.microsoft.com/windows-server/administration/openssh/openssh_install_firstuse) if missing.
2. Download the **pre-release** ZIP, extract the entire directory (including `_internal`), and open `RemoteAIBridge.exe`.
3. Ensure your own loopback HTTP/Mixed proxy is running. Add your authorized Linux SSH server, verify its host fingerprint against a trusted source, and connect.
4. Use connection diagnostics if needed. To enable AI assistance, configure your own DeepSeek API key in Settings; AI requests may incur provider charges.

This is not a VPN or a bundled proxy service. It manages a reverse tunnel for an **existing** local proxy, rather than granting access to servers or services you are not authorized to use.

## From fault evidence to verified recovery

![Two actual isolated R11 QA screenshots: review local proxy failure and repair proposal, then verify seven checks on the same synthetic profile](docs/media/r11-repair-test.gif)

*10-second test-step animation assembled from actual WebView2 QA screenshots, not a screen recording or live remote/AI demonstration. The app requires explicit confirmation before a limited repair and reports success only after independent verification.*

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
