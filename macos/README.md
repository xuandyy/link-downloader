# 个人 Mac 版开发手册

> **长期维护** · 这里写当前可用能力、运行方法和交接。不复制任务清单或会话日志。阶段变化或留下未完工作时替换交接。命令变化时同步改示例。

## 当前交接 · Phase 0.5 本地验收通过

从 `codex/macos` 接手。先核对 [规则](../AGENTS.md)、[工程加固规格](specs/00-engineering-foundation.md) 和 [阶段任务](https://github.com/xuandyy/link-downloader/issues/1)。两个独立克隆的完整检查均返回 0，未发现额外 Git 差异或残留测试进程。第二个克隆由无历史上下文的 Agent 按手册复验。阶段实现已集成至本地 `codex/macos`，主工作区切换到受管媒体工具后也通过了完整检查。下一阶段见 [媒体引擎集成](specs/01-media-engine-integration.md)。仍无 Swift 工程和常驻媒体进程，不使用真实账号和 Cookie。上游基线为 `fa17df1`。

## 在仓库根目录运行

Apple Silicon 原生环境需要 Git、PATH 中的 python3、Python 3.13（含 venv、pip）和符合 [go.mod](../pan/go.mod) 的 Go。完整检查还需 Node.js 和本机回环端口权限。Git 版本标签可选，有上一正式版标签时会额外核对 [Android 版本基线](../tools/android_baseline.json)。

| 命令 | 行为 |
|---|---|
| `./macos/bootstrap` | 准备 Python、Go 模块和媒体工具，执行快速检查。首次可联网，重复运行保留已有环境 |
| `./macos/check` | 检查虚拟环境、pip 依赖、一致性、内核和历史审计 |
| `./macos/check full` | 追加软件更新、Node.js、媒体工具、核心离线、Go vet 和测试 |
| `.venv-macos/bin/python -B -m unittest discover -s macos` | 单独验证工程脚本，包括损坏环境、漏测、进程回收和中断 |

- **Python** 找不到 python3.13 时可用 `PYTHON313=.venv/bin/python ./macos/bootstrap`，要求该解释器是 3.13。直接依赖见 [requirements.txt](../requirements.txt)，[约束](constraints.txt) 来自验证过的 3.13 环境的 `pip freeze`。可用 PIP_INDEX_URL 或 PIP_FIND_LINKS 指定包源，忽略 pip 配置文件和外部安装目的地。损坏或依赖变化时手动执行 `./macos/bootstrap --rebuild-python`。原环境保留在 build/macos/previous-*/.venv-macos，Python 准备失败时自动恢复。保留原 .venv。
- **Go** 每个工作树使用独立的 build/macos/go-mod。初始化通过临时模块清单下载，若本机已有完整下载缓存，可用 `GOPROXY="file://$(go env GOMODCACHE)/cache/download" ./macos/bootstrap`。检查使用 nowebtorrent,purego_utp、只读模块和禁下载配置，临时构建缓存每次重建。
- **媒体工具** 空工作树从 [Martin Riedl](https://ffmpeg.martin-riedl.de/) 获取 arm64 9.1 开发工具。[固定版本和校验值](media_tools.py) 同时覆盖归档和可执行文件。检查 ass、subtitles、H.264 编码与解码后字幕像素。已有 ffmpeg/ 中的工具和 .exe 链接只验证不覆盖。缺滤镜、损坏或需要切换版本时优先在干净克隆验证，或自行备份并移走整个 ffmpeg/ 后重新初始化。保留旧目录便于回退。检查阶段不下载或更新工具。
- **隔离** 每个克隆或工作树单独初始化，不复制虚拟环境。测试使用临时 HOME、APPDATA、TMPDIR 和离屏 Qt，清除代理变量并设置大小写 NO_PROXY 通配值，仅影响测试子进程。绕过代理不等于网络防火墙。Node.js 用于 test_v8_head，缺失属于环境异常。
- **结果** 返回 0 表示通过，1 表示行为失败，2 表示环境或运行器异常（含混合故障），130 表示用户中断。每条命令单独管理进程组，超时或中断时先请求退出再强制清理。检查只输出汇总和测试标识，关键用例依赖上游 VD-OK 成功标记，平台跳过只允许明确的 Windows 原因。

## 当前验证基线

2026-12-19，Phase 0.5 实现提交 `a8c7ed0`，Apple Silicon、Python 3.13.18、Go 1.27.5、Node.js 26.15.0、受管 FFmpeg/ffprobe 9.1。独立克隆使用空 Go 模块目录，从本机下载缓存准备模块。系统代理开启，回环端口可用。

| 检查 | 实测 |
|---|---|
| 快速 | 一致性 48、内核 7、审计 102，共 157 通过 |
| 完整 | 同次执行含快速套件、软件更新 46、核心 370。Python 566 通过，7 项 Windows 专用跳过，0 失败，0 命令超时 |
| 关键行为 | 一致性 1/1、核心 28/28 成功。含文件归属、四项断网、音轨、弹幕和 V8 |
| Go | 正式标签 vet 成功，15 个测试包通过，模块清单无变化 |
| 工程脚本 | 单独运行 25 项通过，不计入上游测试总数 |

Windows 跳过覆盖文件权限、后台优先级、DPAPI 旧令牌和四项内置浏览器行为。原 Homebrew 8.1 工具缺少字幕滤镜，保留此类链接的工作树不能通过完整检查。复验时记录 Git 状态，在干净克隆运行两次初始化、快速检查、完整检查和工程脚本测试，再检查 Git 差异及残留进程。

## 架构与后续方向

SwiftUI 和 AppKit 负责交互。Python 常驻进程保留解析对象、下载队列、任务存盘和历史，Swift 只取展示字段和短期选择编号。网盘将由 Swift 直连 Go，沿用 [协议样例](../pan/protocol.json)。复用上游规则的代价是要处理进程退出、消息顺序和工具打包。

读源码从 [Parser](../app/core/parser.py)、[DownloadManager](../app/core/manager.py) 和 [宿主状态处理](../app/task_events.py) 开始。一次解析可能有多个结果，下载完成还需宿主触发存盘。可参考 [Android 解析对象管理](../android/app/src/main/python/parse_results.py)。同步流程见 [UPSTREAM.md](UPSTREAM.md)。

[Phase 1 规格](specs/01-media-engine-integration.md) 和 [阶段任务](https://github.com/xuandyy/link-downloader/milestone/2) 覆盖 Swift CLI、匿名 Python 进程、真实下载与合并。后续方向可按使用需求调整：

| 阶段 | 重点 |
|---|---|
| 2 | 首个原生窗口完成后立即验证独立打包和 Finder 冷启动 |
| 3 | 任务恢复、历史、日用可靠性，最迟完成一次上游同步演练 |
| 4 | 验证签名身份、钥匙串与登录 |
| 5 | 接入 Go 网盘引擎 |
| 6 | 按实际使用反馈扩展功能 |
