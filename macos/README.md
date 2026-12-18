# 个人 Mac 版开发手册

> **长期维护** · 这里写当前可用能力、运行方法和交接。不复制任务清单或会话日志。阶段变化或留下未完工作时替换交接。命令变化时同步改示例。

## 当前交接 · Phase 0.5 已规划，尚未实施

- **已有** Python 初始化与回归入口，上游基线 `fa17df1`。尚无 Swift 工程、常驻媒体进程或 Mac 应用。不要用真实 Cookie 启动原桌面端。
- **先看** [协作规则](../AGENTS.md)、[工程加固规格](specs/00-engineering-foundation.md) 和 [阶段任务](https://github.com/xuandyy/link-downloader/milestone/1)。优先核对 [F01 代理隔离](https://github.com/xuandyy/link-downloader/issues/3) 的领取状态。
- **下一次验收** 在不改系统代理的情况下跑通四个断网用例，并取消单例拆跑。完整联合回归由 [F07](https://github.com/xuandyy/link-downloader/issues/9) 验收后再进入 Phase 1。
- **并行安排** 从 `codex/macos` 开始，默认分支 `main` 仅跟随上游。领取子任务前核对负责人和原生阻塞关系。F01、F04、F05、F06 共用检查入口，F02、F03、F04 共用初始化入口。先约定归属和集成顺序，避免同时改写同一段逻辑。

## 在仓库根目录运行

| 命令 | 当前行为 |
|---|---|
| `./macos/bootstrap` | 创建或复用虚拟环境、安装依赖、补齐媒体工具链接并执行快速检查 |
| `./macos/check` | 检查 Python 依赖、跨端一致性和内核接口 |
| `./macos/check full` | 追加媒体工具、核心离线和 Go 回归。完整检查尚未通过，见下方基线 |

需要 Git 仓库、Python 3.13（含 venv 和 pip）及 PATH 中的 python3、ffmpeg 和 ffprobe。Git 版本标签可选，有上一正式版标签时会额外核对 [Android 版本基线](../tools/android_baseline.json)。首次安装需要 PyPI 或可用包源。完整检查还需本机回环端口权限、符合 [go.mod](../pan/go.mod) 的 Go 和模块缓存，按需运行 `(cd pan && go mod download)`。

- **Python** 若找不到 python3.13，且原环境使用 3.13，可运行 `PYTHON313=.venv/bin/python ./macos/bootstrap`。无需激活环境。[上游依赖](../requirements.txt) 和 [Mac 版本约束](constraints.txt) 用于完整测试，不等于应用打包清单。
- **Node.js** 完整回归需要 PATH 中可用的 `node`。可用 `node --version` 检查。缺少它时，[上游测试辅助代码](../tools/testkit.py) 可能跳过 [test_v8_head](../tools/offline/login.py)，不能把这项算作 Windows 专属跳过。这是测试依赖，尚未要求 Mac 应用随包携带 Node.js。
- **媒体工具** 现有脚本保留 `ffmpeg/` 中已有文件和链接。检查 ffmpeg、ffprobe 及各自的 .exe 兼容名。用 `./ffmpeg/ffmpeg.exe -hide_banner -filters` 核实 ass 和 subtitles，链接本身不能补齐滤镜。
- **隔离范围** 检查为 Python 临时设置 HOME、APPDATA、TMPDIR 和 Qt 离屏模式。Go 保留原 HOME 查找模块缓存，使用临时 TMPDIR 和 GOCACHE，设 GOPROXY=off。临时目录不能阻止外网访问或读取旧数据。

## 当前验证基线

联合验收或重要依赖升级后，用复测结果替换本节，注明日期、提交和环境，移除已解决的异常。

Phase 0 首测（2026-12-18，上游 `fa17df1`）环境为 Apple Silicon、Python 3.13.18、Go 1.27.5 和 Homebrew FFmpeg/ffprobe 8.1。下表区分统一入口结果与后续单独对照，不能相加当作联合通过。

| 范围 | 证据与待办 |
|---|---|
| 初始化与快速检查 | 含空格路径的独立克隆初始化成功，pip check 正常，一致性 48 项、内核 7 项通过 |
| 核心离线 | 首测 370 项中 356 通过、7 项 Windows 专用跳过、6 项失败、1 项超时。当前脚本仍将一个手机断网用例单独限时 60 秒 |
| 断网恢复 | 绕过系统代理后，3 项失败和 1 项超时均通过。当前入口尚未自动隔离代理 |
| 弹幕烧录 | 本机构建缺 ass 和 subtitles。临时换用带滤镜的 FFmpeg 9.0 后 3 项通过，未验证画面中弹幕是否可见。见 [F03](https://github.com/xuandyy/link-downloader/issues/5) |
| 待纳入统一入口 | 单独验证了审计 102 项、软件更新 46 项及正式标签下 Go vet 和 15 个测试包。当前 Go 测试仍用默认标签。见 [F04](https://github.com/xuandyy/link-downloader/issues/6) |

单独复查四个断网用例时，仅为该命令设置代理例外。F01 最终还要通过统一入口复验，不能只靠手动绕过代理。

```sh
NO_PROXY='*' no_proxy='*' QT_QPA_PLATFORM=offscreen .venv-macos/bin/python -B \
  tools/test_core_offline.py -v \
  FragFixTest.test_lost_network_is_not_missing \
  FragFixTest.test_header_segment_is_not_repeated \
  PhoneOfflineTest.test_network_never_comes_back_then_retry \
  PhoneOfflineTest.test_header_segment_is_not_repeated
```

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
