# 同步原作者的更新

唯一上游是 [MoyerZhang-Claude/link-downloader](https://github.com/MoyerZhang-Claude/link-downloader)（`upstream`）。`origin` 是个人仓库 xuandyy。`main` 只快进到上游，Mac 在 `codex/macos` 开发。[原作者不接收 Mac 适配 PR](../使用文档/开发说明.md#平台支持说明)。

## 何时同步

**仅获准评估上游时，给出建议后停止同步操作。** 不影响其他已授权工作。取回引用、试合并、提交、正式集成、推送、远程任务变更和发布均按当次授权范围执行。

| 时机 | 判断依据 |
|---|---|
| 新阶段开始前、上游发布正式版时 | 对比共同基线和最新核实的[稳定版](https://github.com/MoyerZhang-Claude/link-downloader/releases)，核对标签提交、发布说明、共享核心、构建、工作流、测试与本地补丁。优先在新接口落地前安排 |
| 涉及凭据、误删、成品损坏或严重下载故障 | 立即评估影响和修复版本。只有开发分支含修复时，说明提前引入的风险 |
| 只有其他平台界面变化 | 确认不涉及共享逻辑或测试后，可延至下一次发布或阶段交接 |
| 复杂功能开发中或上游大规模重构 | 日常同步等本地工作形成稳定提交。重构先在独立环境验证接口，评估迁移和回退成本 |

只读评估用本地历史及 GitHub 的发布、标签和差异记录。`git merge-base codex/macos upstream/main` 只能反映本地已有引用。报告共同基线、候选提交、影响、建议及重评条件，资料不足时注明未核实项。`git fetch` 会写本地引用，留到[同步前](#同步前)。

## 行为对齐与差异评估

围绕一个用户操作和确定的上游版本，复用同一基线已有证据，只补影响决定的差异。

1. 对照 Windows 与 Android 的[用户帮助](../使用文档/新手帮助.md)、[功能说明](../使用文档/功能说明.md)、[发布说明](../发布说明/)、实际调用路径和[测试断言](TESTING.md#测试要求的依据)。区分承诺、实现和已验证范围。
2. 结合[开发说明](../使用文档/开发说明.md)、提交及测试变化查明原问题与取舍。对照三端官方资料和实测，标明推断及局限。两端有别时选最接近的场景，避免叠加最严要求。
3. 按[项目实际条件](../AGENTS.md#长期开发条件)比较复用、原生适配与额外保护对数据安全、功能、日用可靠性、资源、实现验证、同步、分发和维护成本的影响。先确认参考实现所需的身份、权限和运行环境在本项目是否具备。偏离上游时在设计或补丁记录写明理由、影响、验证和重评条件。

增强保护、显著增加复杂度、改权限或引入长期设施时，说明实际触发条件、用户损失、必要性、简单替代方案及回退办法。需事先确认的事项见[产品基准与决策](../AGENTS.md#产品基准与决策)。

## 同步前

获得相应授权后，从仓库根目录在同一终端分段执行，异常即停。先用 `git status -sb`、`git worktree list` 和 `git remote -v` 核对工作区、负责人及远端，保留他人工作。将示例标签换成已核实的正式版。

```sh
tag=v2.9.2
git fetch --no-tags upstream main "refs/tags/$tag:refs/tags/$tag" &&
git fetch --no-tags origin main codex/macos &&
target=$(git rev-parse --verify "refs/tags/$tag^{commit}") &&
base=$(git rev-parse --verify refs/heads/codex/macos) &&
git merge-base --is-ancestor "$target" upstream/main &&
git rev-list --left-right --count "main...$target" &&
git rev-list --left-right --count "origin/main...$target" &&
git log --oneline "$base..origin/codex/macos" &&
git log --oneline "$base..$target" &&
git diff --stat "$base...$target" &&
git diff --name-only "$target...$base" -- . ':(exclude)macos/**'
```

- 确认目标与发布记录一致且属于上游历史。标签冲突、任一计数左侧非零、个人远端有未整合提交时，先核实，禁止强制覆盖。目标已在个人分支历史中就无需再合并。
- 末条命令列出共同基线以来的本地改动，区分协作文件与[共享补丁](#共享源码修改清单)。按需依据目标版 `tools/android_baseline.json` 取得上一版标签。

## 先在临时分支验证

从锁定的 `base` 新建独立工作树，演练不移动 `main` 或 `codex/macos`。分支已存在时先查上次进度。独立初始化后保存原基线，`bootstrap` 已含快速检查。

```sh
trial="codex/check-$(git rev-parse --short "$target")" &&
trial_root=$(mktemp -d) &&
git worktree add -b "$trial" "$trial_root/checkout" "$base" &&
cd "$trial_root/checkout" &&
./macos/bootstrap && ./macos/check full
```

1. 确认处于干净的试验分支且获准试合并后，执行 `git merge --no-ff --no-commit "$target"`。按用户行为解决冲突，只暂存核对过的文件。用 `git status`、`git diff --cached --stat` 和 `git diff --cached --check` 复核。
2. 获准提交后，核对[提交身份](../AGENTS.md#协作与安全)、`HEAD` 与 `MERGE_HEAD`，用 `git commit -m "Merge upstream $tag into the macOS development line"` 保留合并记录。适配修复先复现失败，再单独提交并登记共享补丁。

| 改动 | 复核要点 |
|---|---|
| 解析回调、任务字段、Go 协议 | 用真实调用方检查多结果、终态和消息编解码，见[媒体引擎适配复核](#媒体引擎适配复核) |
| 交付、凭据、存储 | 同名保护、取消清理、匿名隔离。迁移只用测试副本，Git 回退不会还原数据库 |
| Python 依赖 | 留存旧环境，干净 3.13 环境安装新组合，运行 `.venv-macos/bin/python -m pip check` 和 `.venv-macos/bin/python -m pip freeze` 后按差异更新 Mac 约束，不套用 Windows 约束 |
| Go 模块 | 核对工具链、正式构建标签和新依赖，独立准备环境后回归 |

复查 `git diff --name-only "$target" HEAD -- . ':(exclude)macos/**'`。锁定干净的试验提交 `candidate=$(git rev-parse --verify HEAD)`，运行 `./macos/check`、`./macos/check full`，按[测试规范](TESTING.md)对比各套件、关键成功标记及跳过原因。记录提交号、冲突、运行时影响、回归、未验项和回退方法。**仅获准演练时到此停止。**

## 正式集成

回到独占的 `codex/macos` 工作树根目录，沿用已核实的变量。确认获准集成、两棵工作树干净、规定的独审及回归通过、无新增退化，且无人占用 `main`。若分支有新进展，重新评估和验证。

```sh
test "$(git rev-parse --verify "refs/heads/$trial")" = "$candidate" &&
git merge-base --is-ancestor "$target" "$candidate" &&
git merge-base --is-ancestor "$base" "$candidate" &&
test "$(git rev-parse refs/heads/codex/macos)" = "$base" &&
git switch main && git merge --ff-only "$target" &&
test "$(git rev-parse HEAD)" = "$target" &&
git switch codex/macos && git merge --ff-only "$candidate" &&
git log -1 --merges --oneline &&
git merge-base codex/macos upstream/main &&
git status -sb
```

确认共同基线为选定提交，按[测试规范](TESTING.md)复核集成结果，更新[当前交接](README.md#当前交接)。按[清理规则](README.md#磁盘空间与清理)处理试验工作树。仅在获得推送授权后更新 `origin`。

## 中止与回退

合并中只在试验工作树执行 `git merge --abort`。仅临时分支有提交时保留记录，长期分支不受影响。已合入时优先小范围修复。确需撤销，确认合并第一父提交是原 Mac 版本，在修复分支逆序处理依赖新版的后续补丁，再评估 `git revert -m 1 <合并提交号>` 并复测。记录重新引入同批改动的影响，保护用户数据及待核对材料，勿用旧版接管未知暂存。

## 共享源码修改清单

### 分片缺失统计

[FragState.missing_summary](../app/fragfix.py) 从原作者提示函数提取每轨缺片统计，原有提示与 Mac [交付回执](engine/media_fragments.py) 共用同一份结果，分片重试和跳过条件不变。同步时用两轨不同缺失比例核对数值及旧文案。上游提供相同统计后改接该入口，回退时先恢复 Mac 调用方，再撤共享补丁。

### B 站列表单页与来源

按 [#86 更新后的 I4](https://github.com/xuandyy/link-downloader/issues/86) 在 [bili_lists.py](../app/bili_lists.py) 提取单页读取、来源转换与站点响应检查。原桌面和 Android 调用仍默认用原会话、参数与整表加载方式。Mac 传入限于本站的读取函数，在本机授权下按页确认和取消。投稿使用相同的分页与签名函数，客户端环境由调用方如实提供。保持桌面凭据读取关闭。

同步时重点核对来源键、分页参数、失效标记、错误分类和登录检查。运行 [BiliPageTest](../tools/offline/boundaries.py) 和 [Mac 列表复验](TESTING.md#b-站列表复验)。上游提供等效入口后撤销对应补丁。回退先恢复调用方，再撤共享改动。

### Darwin 文件交付

v2.9.2 的 [Go 兜底实现](../pan/internal/fsutil/rename_other.go) 在 Mac 拒绝安全改名，影响网盘和种子交付。排除 Darwin 后由[专用实现](../pan/internal/fsutil/rename_darwin.go)用 `x/sys/unix` 的 `RENAME_EXCL` 排他改名。文件系统不支持则报错，不回退为先检查再覆盖。调用方仍须核实源文件归属。

每次同步核对[上游同名测试](../pan/internal/fsutil/rename_test.go)及 [Mac 并发、目录和失效链接测试](../pan/internal/fsutil/rename_darwin_test.go)。上游等效实现通过同组验证后再撤除补丁及兜底条件改动。上游覆盖相同场景后再删重复测试。

### Go 限速测试

`92b4018` 只改 [download_test.go](../pan/internal/engine/download_test.go)。[原作者 v2.9.2 用例](https://github.com/MoyerZhang-Claude/link-downloader/blob/3347acc56c25b237f0263e81448e91c920afc4c8/pan/internal/engine/download_test.go#L511-L526) 用真实耗时判断四连接合计限速，假设末次读取各不超过 256 KiB。`MinSplit` 控制分段，读取缓冲默认 1 MiB，实际可能超过该假设。原有产品限速逻辑保持不变。

测试沿用上游 [worker_wait_test.go](../pan/internal/engine/worker_wait_test.go) 的虚拟时钟，用内存 HTTP 响应固定四段，分别覆盖显式 256 KiB 和默认缓冲。保留原 1.2–4 秒区间及文件字节校验，另核首次等待、末段欠账上限及总额度。真实网络路径仍由回环用例覆盖。此测试不承诺任意短文件的真实完成时间。

同步时核对 [分段和读取](../pan/internal/engine/download.go)、[限速器](../pan/internal/engine/ratelimit.go)、探测和默认缓冲。若上游已稳定覆盖等价行为，验证后撤销本补丁。若产品改变末段等待策略，按新承诺重新推导边界。单独回退测试不影响应用或资料库，旧用例可能重新出现波动。

### Python 测试服务器关闭轮询

只改 [support.py](../tools/offline/support.py) 和 [test_app_update.py](../tools/test_app_update.py) 共 3 行测试代码，将本地 `ThreadingHTTPServer.serve_forever` 线程参数从 Python 默认的 `poll_interval=0.5` 改为 `args=(0.05,)`（与 [media_samples.py](tests/media_samples.py) 一致）。不改动 `app/` 产品代码，也不放宽任何测试断言，用以消除百余个离线和更新用例退出时累计的 `shutdown()` 轮询等待。

验证方式为完整通过 [test_app_update.py](../tools/test_app_update.py) 与 [test_core_offline.py](../tools/test_core_offline.py)。上游同步时若上游已缩短 `poll_interval` 或重构对应测试服务器，直接撤除本补丁；否则继续保留为独立的最小共享补丁提交。

## 媒体引擎适配复核

同步上游或升级 yt-dlp 后，即使 Git 无冲突，也要从[匿名环境](engine/media_core.py)和[下载适配器](engine/media_download.py)追踪实际调用。重点检查运行时替换的函数，用[真实 CLI](tests/test_media_cli.py)、[窗口联验](TESTING.md#真实窗口联验)和完整回归验证。上游提供等效保护时，先在候选上移除相应适配，复跑同组用例并通过后再集成。

| 路径 | 必查行为 |
|---|---|
| 匿名加载与输入 | 用虚构资料确认配置导入前不扫描旧资料、不读取浏览器或降级到明文，检查运行时更新入口。原网址先查账号，再用 [extract_urls](../app/core/links.py)，核对[输入和回执](tests/test_window_protocol.py)中的去重、选轨、目录与成品身份 |
| 网络与重解析 | [代理快照](engine/media_proxy.py)传到 `base_options` 和 `extract`，刷新与重试仍沿用受理配置。[逐跳请求](engine/media_requests.py)和[代理测试](tests/test_media_network.py)核对目的地、匿名头和临时会话。[DownloadManager._reparse](../app/core/manager.py) 恢复旧标题或编号前要确认同一作品与选轨 |
| 调度与交付 | [DownloadManager](../app/core/manager.py) 的 `_build_opts`、`vd_cancel_http`、`_finish` 与 [DownloadTask._settled](../app/core/tasks.py) 决定取消、合并让位及结束顺序。等文件操作完成后再确认终态。重扫清单为空时按[发布回执](engine/media_storage.py)和落点判断，禁止误报可重试 |
| 分片和合并 | 检查 `FileDownloader.sanitize_open`、`try_rename`、`FFmpegMergerPP.run` 及 `fd:` 输入输出。复验重试归属、合并期间替换输入、停读与强退 |
| HLS 与 DASH | 对照[缺片策略](../app/fragfix.py)和[用例](../tools/offline/fragments.py)，检查[初始化段与编号](engine/media_fragments.py)、[变长 HLS](tests/test_media_fragments.py)、过滤广告后的片序和时长对应关系。按[交付决定](specs/01-file-safety-draft.md#已确认的媒体交付决定)分别核对用户看到的估算、每轨实际缺口及补齐后提示清除 |
| 直链多连接 | [HttpFD 适配](engine/media_transfer.py)沿用上游资格判断，不走 `FastHttpFD` 按名删除的回退。回环验证并发请求、强实体标识、区间覆盖与完整摘要。Range 探测时换入临时文件，回退、断流重试和取消均保留换入物，再测多任务并发 |
| 工具与独立应用 | 工具更新后核对[逐轨探测和严格解码](engine/media_validation.py)、[进程组](engine/media_process.py)在引擎退出、子进程继续写入和并发取消时的清理。引入原作者 [#62](https://github.com/MoyerZhang-Claude/link-downloader/pull/62) 时，只有[安装](scripts/media_tools.py)、[预检](engine/media_core.py)及[实包联验](TESTING.md#独立应用联验)都能脱离 `.exe` 链接发现工具、合并、核验、拒绝缺件，才移除链接要求。保留固定版本和校验值 |

### 直链传输复用实测

2026-12-21 对照 v2.9.2 的 [Android 调用](../android/app/src/main/python/bridge_download.py#L659)、[FastDownloader](../app/fastdl.py#L385) 与 [Mac 直链](engine/media_transfer.py)。三种调用均使用同一份 2.25 MiB 虚构响应和真实临时文件。原作者底层按 Android 方式绑定临时文件，第二组给这个调用额外注入 Mac 的区间响应核对，第三组跑 Mac 的实际 HttpFD。没有启动 Android 应用。

- 双连接、断流补齐、暂停后重开三组均交付相同字节，按名换入新文件时三组都停下并保留换入物。
- 恢复时分别移除强标签、返回错误结束位置、移除长度、改变最终地址、改变编码。原作者底层在数据仍正确的样本上接受了这五种回复，后两组均拒绝。仅靠响应检查可以消除这部分差异。
- 在首次进度回调里原地改写已收到的首字节，路径和文件身份不变。原作者底层两种调用均正常返回，文件内容与样本不同。Mac 在发布前报内容已变化。该实验只评价底层返回，不能推断 Android 最终交付结果。

因此保留原作者的调度、节点测速、多连接资格和分片决策，Mac 继续负责受控写入、停稳与区间回读。直链与分片共用 [响应核对](engine/media_requests.py)。上游支持注入写入对象和已收区间凭据，或有等效核验时，重跑[区间恢复](tests/test_media_checkpoint.py)、[断流](tests/test_media_transfer.py)及[换入和改写](tests/test_media_cli.py)后再评估。当前不维护第二条生产下载路径。

## 何时调整复用范围

沿用[长期方向](ROADMAP.md#逐步降低对上游的依赖)。在同步演练或故障复盘中区分上游核心、第三方依赖与 Mac 适配的问题，记录受影响行为、反复变化的接口及处理冲突和补测的时间。

- 上游持续修复站点与网盘且本地代价低时继续复用。升级时复核回调顺序，即使函数签名未变。
- 上游内部变化影响用户承诺时，在适配层隔离差异，承担转换与回归成本。例如上游继续调度，Mac 用回执核实交付。
- 同一模块反复失效、长期阻碍日用或上游停维时，比较继续适配和自行维护的代价，包括兼容修复、新旧并存、迁移和验证。说明可独立验证的行为、调用入口、旧数据保护、退出旧实现的条件及程序与数据回退办法。

证据不足时保留现状。参考[任务恢复与后续阶段](ROADMAP.md#任务恢复与后续阶段)，涉及架构、安全或验收变化仍遵循[决策规则](../AGENTS.md#产品基准与决策)。

## KlaraGraff 的 Mac 移植

按需参考 [KlaraGraff](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/README.md) 继承的 [look00002a-web 移植](https://github.com/KlaraGraff/link-downloader/commit/50ba717db238db4f47c933ceeb6f8489a16ef4e9)。对方沿用 Qt 和 PyInstaller，目标为 Apple Silicon、macOS 15 及以上。本项目保留 SwiftUI、独立 Python 进程和 macOS 13 目标。区分[已发布版本](https://github.com/KlaraGraff/link-downloader/releases/tag/v2.9.2-apple.2)、后续 PR 与本机实测，见[打包和故障案例](TESTING.md#apple-移植案例)。

对方[同步 v2.9.2](https://github.com/KlaraGraff/link-downloader/pull/28)时处理十个冲突文件，包括拆分的界面和媒体核心。参考[补丁表](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/patches/PATCHES.md)与[接口测试](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/tests/test_upstream_contracts.py)的做法，先按 Git 差异核对本项目清单及撤除条件，再验证客户端实际行为。

## Phase 4 登录与字幕对照

2026-12-20 复核 [#69](https://github.com/xuandyy/link-downloader/issues/69)。[最新稳定版 v2.9.2](https://github.com/MoyerZhang-Claude/link-downloader/releases/tag/v2.9.2)、标签、已有上游引用和个人起点 `4376c16` 的共同祖先均为 `3347acc`。该版有图文、音频选项、处理进度与 Android 长视频修复，未承诺新的登录接口。[开发分支至 7d517bf 的 8 个提交](https://github.com/MoyerZhang-Claude/link-downloader/compare/v2.9.2...7d517bf)涉及镜像工作流、iOS 网盘参数、可执行后缀、浏览器退出与环境钩子，未更换扫码、选轨或加密后端。保留稳定版，未取回引用或同步。无新增依赖或构建迁移。保留上述三处共享补丁及媒体工具链接。新稳定版、认证协议变化、严重下载或凭据故障时重评。

| [两端帮助](../使用文档/功能说明.md#网站登录)与行为 | 已有验证与 Mac 取舍 |
|---|---|
| Windows [B 站扫码](../app/bilibili.py)有电视和网页流程，轮询成功会保存。Android [桥接](../android/app/src/main/python/bridge_login.py)默认电视码，另有 WebView。Windows 独立配置浏览器（[browser.py](../app/browser.py) + [site_login.py](../app/site_login.py)），每 20 分钟自动刷新。 | [登录用例](../tools/offline/login.py)覆盖跨站重定向、登录检查、按站预览与导入回退，不能证明 Mac 签名或真实扫码。2026-12-21 起 Mac 通过 [mac_auth.py](engine/mac_auth.py) 与 [mac_browser.py](engine/mac_browser.py) 直接复用上游 `app/bilibili.py`、`app/browser.py`（`Cdp`）和 `app/site_login.py`（零修改上游 `app/`）：B 站支持电视端扫码与带指纹的网页扫码自动续期；抖音/小红书/X 使用 `<library>.accounts/browser/` 独立配置目录的 Chrome/Edge/Brave 与 20 分钟后台静默刷新，由 Swift 专用口令库决定任务可用的登录，浏览器另有持久状态，并保留手动导入。取消、失败或迟到结果不改旧值。 |
| Windows 使用 DPAPI，Android 使用 Keystore。上游可收编原文件，按站检查有有效、失效和[未确认](../app/login_check.py)之分。 | Mac 不迁移或删除原文件，网络故障和无在线检查的站点保留未确认。保护不满足时保留匿名、禁用真实凭据。更换签名必须重验，不采用[其他移植](#klaragraff-的-mac-移植)的文件钥匙串调用作为保护证明。 |
| [中文与原语言](../app/core/subtitles.py)优先人工，允许来源自动轨，原语言不明不猜，缺少匹配时可回退首条人工轨。Windows [调度器](../app/core/manager.py)支持转换、同目录交付和嵌入，约 30 秒无进展停止等待。Android [附件](../android/app/src/main/python/bridge_extras.py)独立下载，优先 SRT，跳过未完成文件，另存字幕目录。 | [桌面用例](../tools/offline/media.py)覆盖第二轨卡住、同名换入、暂停和取消，[手机用例](../tools/offline/phone.py)覆盖超时保视频及排除半成品。Mac 仅按需交付同目录外挂 SRT，逐轨核对正文、时间、文件身份和回执。不同端的选项和超时机制不使上游测试成为 Mac 交付证明。 |

**候选适配。** [实际请求](engine/media_requests.py)按每一跳的主机、路径和会话版本判断。B 站提取器只获得当前 API 是否可带登录的布尔结果。首次授权传输按下方真实验收修正核对分集、档位、流编号及资源路径，原先仅允许两项签名参数变化的限制已被取代。传输中重试与直链补传仍用原来的严格核对。同步时重点复核上游 `DownloadManager._reparse`、`refresh_source` 和 yt-dlp 的分集、官方档位、试看与 CC 请求。详见[选择依据](engine/media_selection.py)和[受控用例](tests/test_media_access.py)。

**分享链接。** [上游站点归属](../app/login_check.py)把小红书新旧短域和 rednote.com 归为同一站点，实际发送仍限 Cookie 自身域。过期按主登录项判断。明确登录页与没有笔记内容分开提示。抖音跳往不同域名时不扩大原登录范围。用[两站行为测试](tests/test_site_shares.py)复核。Phase 4 未修改共享源码。

两端均按源码和离线断言核对，未在 Windows 或 Android 登录实测。回退先退出并保留新资料与待核对文件，旧版仅用独立资料根。正式同步时重验扫码状态、站点检测、重定向授权和字幕转换，并复核新版本能否撤除 Mac 适配。


**真实验收修正。** `f5bf7e9` 对照原作者网页扫码接口，允许手机打开已实测的 B 站账号扫码页，应用的固定请求端点不变。`13e43d4` 处理同一分集重新解析后动态参数、顺序和备选节点变化。只在首次授权传输使用两次都能核实的同主机、同文件路径的新地址，保留原地址字节。未核实的备选不参与测速和回退。保持作品、分集、音视频轨、档位、编码和帧率检查。传输中重试与断点规则未变。未同步或修改上游。

**实站补验 `5c5e112`。** B 站延期读取 CC 和提取器读取章节用同一接口。原 Mac 附件客户端收到 HTTP 412，提取器正常，单补来源页未解决。仅让索引首跳使用随包 yt-dlp 的标准 User-Agent，仍由 [Mac 请求层](engine/media_requests.py) 逐跳授权并限制时间和字节数。服务端明确要求登录且没有可用轨道时单独提示。新增 `_nb` 加数字的文件名变体，与 `_da` 一样要求路径完整一致。受控与实站差异见[分集复验](https://github.com/xuandyy/link-downloader/issues/80#issuecomment-7905274226)。

[上游多连接](../app/fastdl.py)会保留探测落点和原地址。抖音某档位的原链接跳转后主动分段全部未通过同一实体核对。Mac 沿用逐跳请求和严格核对，首次响应地址有变化时顺读原响应。断线补缺与跨进程恢复仍要求原落点和强标签。部分经过地址规范化的直链也可能改用单连接。若出现日用降速或字幕索引新增跳转，再按[独审记录](https://github.com/xuandyy/link-downloader/issues/82#issuecomment-7905274948)复评。未修改共享代码或同步上游。

### 独立浏览器与任务身份

`731bac8` 以原作者桌面浏览器方案替代早期 WebKit，解决部分站点无法完成验证的问题。代价是需要已安装的受支持浏览器和独立持久配置，取消不等于清除该目录。Mac 在启动前先保存暂停刷新状态，无法写入就停止。后台刷新时，已知身份不同或无法确认身份且主登录项变化时更换任务关联，旧任务可能需要另建。单站退出逐个检查用过的独立配置，缺少原浏览器或清除不完整时保留失败提示。全部重设只删除标记可核对的独立配置，拒绝重定向或不明目录。以后上游提供等效的无浏览器路径，或准备公开分发时重评。

[实测与边界](specs/04-login-subtitles.md#阶段验收与回退)区分了本人登录、受控验证和实际成品。抖音与小红书首次下载允许同一作品、同一媒体资源的已知节点变化，仍核对所选格式。X 有受控覆盖，实站留至 M2。

### B 站登录与播放授权

[上游 v2.9.2 帮助](../使用文档/功能说明.md#b站登录和大会员画质)将电视端扫码约 180 天、网页扫码约 7 天作为经验值。[电脑版](../app/bilibili.py)通过 `TvQrLogin`（「云视听小电视」）、带 `curl_cffi` Chrome 指纹的 `QrLogin` 与 RSA-OAEP `refresh()` 实现长效登录与自动续期。2026-12-21 按维护者决定，Mac 通过 [mac_auth.py](engine/mac_auth.py) 内存适配层直接复用上游 `app/bilibili.py`（未改上游 `app/`，桥接不另存明文凭据），由 [AuthBridge.swift](Swift/Sources/LiveSession/AuthBridge.swift) 与 [LoginService.swift](Swift/Sources/LiveSession/LoginService.swift) 统一校验二维码目标地址（含 `passport.bilibili.com`、`passport.snm0516.aisee.tv` 与 `account.bilibili.com/h5/account-h5/auth/`），支持电视端扫码、网页扫码、后台自动续期与主动远端注销；网站登录（抖音 / 小红书 / X）同步通过 [mac_browser.py](engine/mac_browser.py) 复用上游 `app/browser.py`（`Cdp`）与 `app/site_login.py`。网络失败不判定过期，也不承诺固定期限。

`814f987` 播放时仅向引擎传递 B 站主登录项，域、路径、有效期和撤销约束保留。原账号库与站点复查不变。上游可按媒体地址补算测速镜像，Mac 沿用其排序但只保留站点直接提供的候选，避免复制包含账号元数据的地址。可选节点可能减少。若实际下载无法核实共同节点，先复测并保留原选择，不降低档位。

### B 站列表移植

按维护者决定先验单视频和登录，列表独立推进。2026-12-21 复核稳定版 `3347acc`，原作者 main 领先 8 个提交，比较结果未改变下列列表路径。未正式同步。

- [Windows](../app/core/parser.py#L151) 与 [Android](../android/app/src/main/python/bridge_parse.py#L104) 都在常规解析前识别列表，复用 [bili_lists](../app/bili_lists.py)。[2.7.0](../发布说明/2.7.0.md) 加入主页、收藏夹、合集、系列和稍后再看，[2.9.0](../发布说明/2.9.0.md) 支持分批读取投稿和保留勾选。Mac 从 [#86](https://github.com/xuandyy/link-downloader/issues/86) 起在通用提取前接入[列表适配](engine/media_bili.py)。打包、实际调用和实站结果见 [#93](https://github.com/xuandyy/link-downloader/issues/93)。
- 原作者只在投稿分页附加固定浏览器环境参数。收藏夹和稍后再看等另走列表查询。明确受限时投稿停止，只有第一页普通兼容性故障允许一次兼容请求，其他列表对暂时限流有有限退避。对照[投稿受限处理](https://github.com/MoyerZhang-Claude/link-downloader/commit/ef0fd39)和[双端离线断言](../tools/offline/boundaries.py#L208)。
- Mac 通过[共享函数](#b-站列表单页与来源)使用原作者的来源转换、单页读取和投稿逻辑，窗口管理来源切换与停止。请求标明应用名称、版本与平台。系统代理和本站临时授权仍由受控请求层处理，不伪造浏览器环境。遇到验证、权限拒绝或风控停止并保留进度。选中后才交现有媒体任务。实际私密收藏夹内容需另有对应授权。回退保留原单视频路径。

### 小红书短链复验

小红书短域与主登录项到期修复见 `7172651`，别名归属见 `861353e`。两个短域和 rednote.com 不扩大发送范围。`487ada9` 只在提取失败且没有更明确错误时解释本站落地提示。上游 [#70](https://github.com/MoyerZhang-Claude/link-downloader/issues/70) 的空名 Cookie 存读路径不适用于 Mac，Mac 拒绝空名并用独立加密库保存结构化记录。
