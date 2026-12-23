# Remote AI Bridge

[English](README.md) · [Windows 桌面使用说明](README-DESKTOP-ZH.md) · [版本日志](CHANGELOG.md)

**让已获授权的 Linux 科研服务器使用 Windows 本地代理，不再手动维护 SSH 反向隧道。** 在一个桌面工具中完成连接、状态监控、故障定位和经验证的连接恢复。

[**下载 Windows x64 便携版 — v0.5.0-rc11（预发布）**](https://github.com/BanYou-ben/remote-ai-bridge/releases/download/v0.5.0-rc11/Remote-AI-Bridge-v0.5.0-rc11-windows-x64-portable.zip)

[版本说明及运行前提](https://github.com/BanYou-ben/remote-ai-bridge/releases/tag/v0.5.0-rc11) · [SHA-256 校验值](https://github.com/BanYou-ben/remote-ai-bridge/releases/download/v0.5.0-rc11/SHA256SUMS.txt) · [上一正式版 v0.4.0](https://github.com/BanYou-ben/remote-ai-bridge/releases/tag/v0.4.0)

![R11 Windows 桌面实际界面：连接状态、隧道端点与按需打开的 AI 助手，合成服务器配置](docs/media/r11-desktop.png)

*R11 实际桌面截图，使用隔离测试数据。AI 助手可选。*

## 快速开始

1. Windows 10/11 x64 用户按需安装官方 [Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)、[.NET Framework 4.8+](https://dotnet.microsoft.com/download/dotnet-framework/net48)、[Visual C++ x64 运行库](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist)和 [OpenSSH Client](https://learn.microsoft.com/windows-server/administration/openssh/openssh_install_firstuse)。
2. 下载**预发布版** ZIP，完整解压（保留 `_internal` 目录），双击 `RemoteAIBridge.exe`。
3. 启动自己的本机回环 HTTP/Mixed 代理，添加已获授权的 Linux SSH 服务器，从可信渠道核对主机指纹，再连接。
4. 出现问题时运行连接诊断。如需 AI 助手，在设置中配置自己的 DeepSeek API Key；模型服务可能收费。

本项目不是 VPN，也不内置代理服务。它管理的是**已有**本地代理的反向隧道，不授予未经授权的服务器或服务访问权限。

## 故障定位、确认修复、独立复核

![R11 隔离验收实际截图：检查本地代理失败证据及修复方案，随后同一合成配置通过七阶段复核](docs/media/r11-repair-test.gif)

*10 秒测试步骤动画，由真实 WebView2 验收阶段截图组成，并非录屏或真实远端/模型演示。限定修复操作需要明确确认，独立复核通过后才显示成功。*

## 核心功能

- SSH 主机指纹核验、托管密钥连接、代理检测、连接启停、重连和链路健康状态。
- 管理服务器配置，右键删除明确已停止的本地配置，不撤销 SSH 凭据或修改远端文件。
- LangChain 只读诊断工具与结构化证据校验，限定修复操作需用户确认并独立复核，证据未知不判定成功。
- 普通 DeepSeek 聊天与服务器诊断分离：普通聊天每轮一次模型请求，无服务器工具和自动附带的服务器信息，保留最近六轮成功对话且限制上下文；当前连接状态优先依据本地记录。
- Windows 当前用户加密保存 API Key，不回显；SSH 子进程后台运行，正常退出会停止本工具拥有的连接并释放本地服务（异常网络下远端释放可能延迟）。

## 源码运行

需要 Windows x64、Python 3.10+、Microsoft Edge WebView2 Runtime、Windows OpenSSH、`web/package.json` 所要求的 Node.js，以及已运行的本地 HTTP/Mixed 代理。实际连接需要可达的 Linux SSH 服务和已获授权的账号。

在仓库根目录的 PowerShell 中执行：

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

桌面版具有随机本地回环端口、会话鉴权和单实例锁；不开放公网接口。服务器配置和加密模型凭据保存在用户本机应用数据目录，不应写入项目仓库。

开发调试可使用 `rab serve` 启动旧版回环 API，再在 `web/` 中运行 `npm run dev`。不要将此开发接口暴露到局域网或公网。

## 测试与打包

```powershell
.\run_offline_tests.ps1 -PythonExe .\.venv\Scripts\python.exe
Set-Location web
npm test -- --run
npm run build
Set-Location ..
.\.venv\Scripts\python.exe -m pip install -e ".[build]"
.\build_desktop.ps1 -Python .\.venv\Scripts\python.exe
```

R11 已通过 1205 项后端、189 项前端、37 步真实 Windows WebView2 合成流程以及独立冻结 EXE 冷启动验收。普通聊天通过真实 DeepSeek SDK 的模拟 HTTP 传输验证。本次验收未连接实际远端服务器、未产生真实模型费用，不代表所有真实环境或模型效果均通过。

构建产物不提交到 Git。打包脚本需要新输出目录，并核验 OpenSSL 与源码/前端资源一致性。便携版必须保留同目录 `_internal`。操作方法参见[桌面使用说明](README-DESKTOP-ZH.md)。

## 合法授权使用声明

本项目源代码公开，仅限合法、已获授权的场景使用。使用者只能访问或管理本人拥有或已获得明确授权的系统和账号，并遵守适用法律、服务条款及组织安全管理规定。不得利用本项目实施未经授权访问、破坏系统、窃取信息、绕过安全限制等违法违规行为。涉及修改配置等操作时，应认真核对并确认，切勿在 AI 聊天中输入密码或密钥。第三方模型服务可能处理提交内容并产生费用。使用者对自己的操作负责。本项目自有源码采用 [MIT 许可证](LICENSE)，第三方依赖继续适用各自的许可证。以上合法授权使用声明是合规操作提醒，并不增设或修改 MIT 许可证的条款。
