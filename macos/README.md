# 个人 Mac 版开发手册

## 当前交接 · Phase 0.5 规划已批准，尚未实施

- 已有独立 Python 环境的初始化与回归入口。尚无 Swift 工程、Mac 应用或 Python 常驻进程。上游基线为 `fa17df1`。用 `git status -sb` 核对当前工作区。
- 快速验证用 `./macos/check`。完整验证用 `./macos/check full`，已有失败见下方。原桌面端在 Mac 缺少安全凭据后端，请勿导入真实 Cookie。
- **下一步**按 [Phase 0.5 工程基础加固规格](specs/00-engineering-foundation.md) 和 [工程任务](https://github.com/xuandyy/link-downloader/milestone/1) 恢复可信的联合回归。下方基线是初次运行记录，后续对照已定位代理及媒体工具差异，尚待工程加固后重测。
- 验收通过后按 [Phase 1 媒体引擎集成规格](specs/01-media-engine-integration.md) 和 [媒体任务](https://github.com/xuandyy/link-downloader/milestone/2) 推进。规格定义目标与验收，GitHub Issues 记录执行状态和依赖。

## 为什么选方案 B

SwiftUI 和 AppKit 管窗口与系统交互。Python 常驻进程保留解析结果、下载队列、任务存盘和历史，Swift 只取展示字段与短期选择编号。未来 Go 网盘进程直接沿用 [已有样例](../pan/protocol.json)。Swift 不需要知道 yt-dlp 的内部字典或两套引擎的线程模型。代价是必须处理断线、退出、消息顺序和工具打包。只有测出进程通信的实际瓶颈后再考虑嵌入解释器。

读代码从 [Parser.submit](../app/core/parser.py)、[DownloadManager](../app/core/manager.py)、[桌面状态变化](../app/task_events.py) 开始。一次解析可能有多个结果，下载完成也不会自动完成宿主负责的保存。参考 Android 的 [解析对象管理](../android/app/src/main/python/parse_results.py)。同步步骤和共享补丁只记在 [UPSTREAM.md](UPSTREAM.md)。

## 首次准备

在仓库根目录运行。需要带标签的 Git 仓库、Python 3.13（含 venv 与 pip）、可从 PATH 找到的 python3、ffmpeg、ffprobe。初次安装需要访问 PyPI 或已有包源。完整检查另需与 [go.mod](../pan/go.mod) 匹配的 Go 及预先缓存的模块。需要时运行 `(cd pan && go mod download)`。当前阶段不用 Apple 发布证书。

```sh
./macos/bootstrap
./macos/check
./macos/check full
```

- bootstrap 会新建或复用根目录的 .venv-macos、安装依赖、补齐忽略目录 ffmpeg/ 中缺失的四个兼容链接并执行快速检查。已有文件和链接保留。失效链接需先检查目标。若 python3.13 不在 PATH，可用 `PYTHON313=.venv/bin/python ./macos/bootstrap`。保留旧 .venv 仅作上游对照，无需激活。
- 根 requirements.txt 提供直接依赖，[Mac 约束](constraints.txt) 固定本次解析出的版本，包括间接依赖。它是版本清单，不能验证二进制来源。上游版本变化时，在干净的 3.13 临时环境中按新 requirements.txt 安装、pip check、pip freeze，核对差异后更新约束并重跑。不要把 Windows 的 constraints.txt 叠进来。
- FFmpeg 是外部程序，venv 不管理它。用 `./ffmpeg/ffmpeg.exe -version` 和 `./ffmpeg/ffmpeg.exe -hide_banner -filters` 核对版本和 ass、subtitles 能力。临时兼容名只解决上游查找路径，无法补齐滤镜。更换工具要核对四个入口，首次创建时可把项目专用工具目录放在 PATH 最前。
- check 调用虚拟环境内的 Python，临时设置 HOME、APPDATA、TMPDIR 和 Qt 离屏模式。上游测试另有 testkit.sandbox()。这只隔离测试数据，不能阻止程序访问真实文件或网络。没有监听本机回环端口的权限时，完整检查会报 bind 错误。Go 保留原 HOME 查找模块缓存，指定临时 TMPDIR 和 GOCACHE，设 GOPROXY=off。两边都清除 VD_* 等测试开关，避免意外启用真实传输。

## 如何判断测试结果

快速检查包括 pip check、两端一致性和内核接口。完整检查再运行四个工具入口、上游核心离线测试和 Go 的 internal 与 cmd/pan-engine。上游模拟断网的一项单独运行，60 秒为开发反馈预算，超过即记为未完成，仍继续 Go 检查。失败或超时返回非零，跳过另计。完整检查不含真实站点、图形界面、打包和 Android 编译。

定位单项时用上游入口，例如：

```sh
QT_QPA_PLATFORM=offscreen .venv-macos/bin/python -B tools/test_core_offline.py -v FragFixTest.test_lost_network_is_not_missing
```

保留上游回归。新增 Mac 行为时再加原生测试。第一条跨进程链路出现时加集成测试，验证实际输出和进程退出。不要用模拟成功事件代替文件验证。若需要交接日志，先删除私人路径、请求头和链接参数，仅留下用例名、环境版本、预期和实际差异。

## Phase 0 基线 · 2026-12-18

上游 fa17df1，Apple Silicon，Python 3.13.18，Go 1.27.5，Homebrew FFmpeg/ffprobe 8.1。新环境先复现缺 yt-dlp 时的一致性检查失败，再安装 24 个包。另在路径含空格的临时克隆验证 bootstrap 能从零创建环境和四个兼容链接、通过快速检查，且 git status 无新增文件。

| 检查 | 结果 |
|---|---|
| 快速 | pip check 正常，一致性 48、内核 7 项全部通过 |
| Go | 15 个含测试的包全部通过，另 2 个无测试。完整跑测启动后才给 Go 补了环境开关过滤与临时 TMPDIR 设置，本机当时未设置这些开关 |
| 核心离线 | 370 项中 356 通过、7 项 Windows 专用跳过、6 项失败、1 项超时。unittest 显示 7 个失败记录，其中同一方法的两个子测试分别计数 |

**断网恢复。** FragFixTest 的 test_header_segment_is_not_repeated 返回失败而非暂停，test_lost_network_is_not_missing 未触发等待。PhoneOfflineTest 的 test_network_never_comes_back_then_retry 错误分类不符，test_header_segment_is_not_repeated 在独立运行 60 秒后超时。后者的等待配置可达 180 秒，不能据此断言死循环。另有 socket ResourceWarning。优先比较模拟服务器、底层异常与状态变化。不要将 Android 桥接现象直接归因于 Mac。

**弹幕烧录。** SameNameTest 中以下三项在本机默认工具下失败。在临时克隆中保留相同 Python 依赖和 ffprobe 8.1，将 ffmpeg 和 ffmpeg.exe 指向独立临时环境 imageio-ffmpeg 0.8.2 提供的 FFmpeg 9.0，以下三项均通过。8.1 本机构建缺 ass、subtitles，9.0 对照构建具备两者。[烧录实现](../app/danmaku.py) 直接使用 ass。两份构建还有其他差异，不能归因于版本号。对照包未加入项目依赖，也未改现有链接。

```sh
QT_QPA_PLATFORM=offscreen .venv-macos/bin/python -B tools/test_core_offline.py -v \
  SameNameTest.test_burn_resumes_without_redownload \
  SameNameTest.test_burned_group_after_restart \
  SameNameTest.test_embedded_after_burn_restart
```

这三项侧重恢复和文件交付。未来做弹幕能力时，在短视频有效时间内放一条弹幕，比较实际画面，还要检查音轨。当前完整检查预期返回非零。交接时对比具体失败名、跳过原因和环境，任何新失败都需要调查。
