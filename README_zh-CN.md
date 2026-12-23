# Remote AI Bridge（RAB）

[English](README.md) · [Windows 桌面使用说明](README-DESKTOP-ZH.md) · [版本日志](CHANGELOG.md)

Remote AI Bridge 是面向开发和科研人员的 Windows SSH 反向隧道管理工具。它将现有 Windows 本地 HTTP/Mixed 代理连接到已获授权的 Linux 服务器回环端点，并提供连接管理、故障检测与 AI 辅助诊断。当前 R11 桌面候选版本为 `0.5.0rc11`，使用 Vue 3、Edge WebView2 和受保护的本地 FastAPI 服务。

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
