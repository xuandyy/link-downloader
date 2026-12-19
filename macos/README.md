# 个人 Mac 版开发手册

> **长期维护** · 这里写当前可用能力、运行方法和交接。不复制任务清单或会话日志。阶段变化或留下未完工作时替换交接。命令变化时同步改示例。

## 当前交接 · Phase 1 媒体引擎集成

从 `codex/macos` 接手。先读 [规则](../AGENTS.md)、[媒体引擎集成规格](specs/01-media-engine-integration.md) 和 [父任务 #2](https://github.com/xuandyy/link-downloader/issues/2)，核对 [M02 Swift 客户端](https://github.com/xuandyy/link-downloader/issues/11) 和 [M03 匿名隔离](https://github.com/xuandyy/link-downloader/issues/12) 的负责人及前置任务。尚无 Swift 工程，不使用真实账号和 Cookie。

[M01 引擎](media_engine.py) 仅支持握手与退出。由仓库根目录运行以下命令，预期按顺序收到[共享样例](media_protocol.json)中的两行回复。输入关闭也会正常退出。

```sh
.venv-macos/bin/python -I -S -B macos/media_engine.py <<'JSON'
{"id":17,"method":"hello","params":{"major":1}}
{"id":23,"method":"shutdown","params":{}}
JSON
```

标准输入输出独占 UTF-8 逐行 JSON，诊断走标准错误。主版本为 1，空能力列表表示尚未接入媒体业务。当前用 `-I -S` 隔离 Python 环境并禁用第三方包加载。M03 接入核心时需重新评估启动参数。M04 前仅发送样例支持的请求，尚无版本拒绝和未知命令错误回复。单跑协议测试用 `.venv-macos/bin/python -B -m unittest macos.test_media_engine`。

上游基线为 v2.9.2（`3347acc`）。[共享补丁清单](UPSTREAM.md#共享源码修改清单) 登记了 Darwin 防覆盖改名。Phase 1 接入时注意以下行为。

- **M03、M07** 导入配置前隔离旧资料，检查 FFmpeg 各条启动路径是否继承协议标准输入。当前离线回归不能替代匿名模式和真实协议管道验证。
- **M06–M09** [下载管理器](../app/core/manager.py) 可在本地合并时让出下载位，随后为附件重新申请。保留 Python 调度，区分下载进度和可空的 `post`（0 到 1）、`post_eta`（秒）。进度到顶或下载位释放都不能证明文件已交付。取消后验证迟到回调不会污染新任务，且终态后没有写入。

## 在仓库根目录运行

Apple Silicon 原生环境需要 Git、PATH 中的 python3、Python 3.13（含 venv、pip）和符合 [go.mod](../pan/go.mod) 的 Go。完整检查还需 Node.js 和本机回环端口权限。Git 版本标签可选，有上一正式版标签时会额外核对 [Android 版本基线](../tools/android_baseline.json)。

| 命令 | 行为 |
|---|---|
| `./macos/bootstrap` | 准备 Python、Go 模块和媒体工具，执行快速检查。首次可联网，重复运行保留已有环境 |
| `./macos/check` | 检查虚拟环境、pip 依赖、一致性、内核、历史审计和 Mac 媒体工具脚本 |
| `./macos/check mac` | 环境检查和全部自研 Python 工程测试，按模块计时 |
| `./macos/check full` | 包含快速与 Mac 专项（去重），追加软件更新、Node.js、真实媒体工具、核心离线、Go vet 和测试 |

单项和模块命令、耗时目标及关键用例登记见 [测试编写与管理](TESTING.md)。

- **Python** 找不到 python3.13 时可用 `PYTHON313=.venv/bin/python ./macos/bootstrap`，要求该解释器是 3.13。直接依赖见 [requirements.txt](../requirements.txt)，[约束](constraints.txt) 来自验证过的 3.13 环境的 `pip freeze`。可用 PIP_INDEX_URL 或 PIP_FIND_LINKS 指定包源，忽略 pip 配置文件和外部安装目的地。损坏或依赖变化时手动执行 `./macos/bootstrap --rebuild-python`。原环境保留在 build/macos/previous-*/.venv-macos，Python 准备失败时自动恢复。保留原 .venv。
- **Go** 每个工作树使用独立的 build/macos/go-mod。初始化通过临时模块清单下载，若本机已有完整下载缓存，可用 `GOPROXY="file://$(go env GOMODCACHE)/cache/download" ./macos/bootstrap`。检查沿用 [上游正式构建标签](../tools/release_check.py)（当前为 `nowebtorrent,purego_utp,nosqlite`）、只读模块和禁下载配置，临时构建缓存每次重建。
- **媒体工具** 空工作树从 [Martin Riedl](https://ffmpeg.martin-riedl.de/) 获取 arm64 9.1 开发工具。[固定版本和校验值](media_tools.py) 同时覆盖归档和可执行文件。检查 ass、subtitles、H.264 编码与解码后字幕像素。已有 ffmpeg/ 中的工具和 .exe 链接只验证不覆盖。缺滤镜、损坏或需要切换版本时优先在干净克隆验证，或自行备份并移走整个 ffmpeg/ 后重新初始化。保留旧目录便于回退。检查阶段不下载或更新工具。
- **隔离** 每个克隆或工作树单独初始化，不复制虚拟环境。测试使用临时 HOME、APPDATA、TMPDIR 和离屏 Qt，清除代理变量并设置大小写 NO_PROXY 通配值，仅影响测试子进程。绕过代理不等于网络防火墙。Node.js 用于 test_v8_head，缺失属于环境异常。
- **结果** 返回 0 表示通过，1 表示行为失败，2 表示环境或运行器异常（含混合故障），130 表示用户中断。每条命令单独管理进程组，超时或中断时先请求退出再强制清理。检查输出脱敏汇总、测试标识及耗时。上游关键用例依赖 VD-OK，平台跳过仅接受已知 Windows 原因。Mac 专项核对关键方法的实际成功记录，跳过即报错。

## Phase 1 开发前验证基线

2026-12-19，v2.9.2 合并提交 `69d076c`，Darwin 补丁 `477f28d`。Apple Silicon、Python 3.13.18、Go 1.27.5、Node.js 26.15.0、受管 FFmpeg/ffprobe 9.1。测试体系加固后在同一工作树复验。以下耗时为单次实测，快速与专项的用例在完整检查中只运行一次。

| 检查 | 实测 |
|---|---|
| 快速 | 上游一致性 50、内核 8、审计 105，另有 Mac 媒体工具 5 项，共 168 项通过，14.48 秒 |
| 完整 | 上游 Python 674 通过（含软件更新 46、核心 465），7 项 Windows 专用跳过。另有 Mac 31 项通过，0 失败，0 命令超时。含 Go 总计 345.33 秒 |
| 关键行为 | 一致性 1/1、核心 28/28、Mac 4/4 成功。含文件归属、四项断网、音轨、弹幕和 V8 |
| Go | 正式标签 vet 成功，15 个测试包通过，模块清单无变化。另跑 Darwin 安全改名测试 20 轮及竞态检测 5 轮，均通过 |
| 工程脚本 | Mac 专项 31 项通过，45.83 秒。初始化 6、检查器 14、媒体工具 5、进程管理 6 |

Windows 跳过覆盖文件权限、后台优先级、DPAPI 旧令牌和四项内置浏览器行为。本次文件交付验证仅覆盖本机临时目录，未验证外置卷或网络卷。复验时记录 Git 状态，在干净克隆运行两次初始化、快速检查和完整检查，核对 Mac 专项汇总，再检查 Git 差异及残留进程。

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
