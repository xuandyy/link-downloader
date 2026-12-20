# 同步原作者的更新

> **长期维护** · 维护上游行为对照、同步、回退流程和仍需保留的共享补丁。不写日常进度或完整提交历史。流程变化时替换步骤，每次同步核对并删去已失效的补丁条目。

`upstream` 是原作者 MoyerZhang-Claude 的仓库，`origin` 是个人仓库 xuandyy。让 `main` 只快进到上游，个人开发放在 `codex/macos`。保留合并提交，方便查到每次引入了哪一版上游，以及哪些改动解决了冲突。[原作者不接收 Mac 适配 PR](../使用文档/开发说明.md#平台支持说明)。

## 行为对齐与差异评估

重要决策先选定上游版本和具体用户操作，按下面三步对照。可复用同一基线的已核实记录，只补影响判断的差异。行为调查不要求先合并上游。

1. **查两端。** 分别查 Windows 和 Android 的[用户帮助](../使用文档/新手帮助.md)、[功能说明](../使用文档/功能说明.md)、[发布说明](../发布说明/)和实际调用路径。区分面向用户的承诺、代码提供的保护和[测试实际断言](TESTING.md#测试要求的依据)。注明平台、适用功能与未覆盖场景。
2. **查原因。** 结合[开发说明](../使用文档/开发说明.md)、相关提交和测试变化，核对原问题、取舍与保留的限制。对照三端官方资料和实测，分清产品目标与平台实现。缺少依据时标明推断。
3. **选方案。** 两端做法不同时，按最接近的使用场景和平台条件对齐，避免叠加两端最严要求。比较复用、原生适配和必要的额外保护，兼顾数据安全、日常可靠性、功能完整性、资源消耗、实现与验证、同步、打包分发和后续 Agent 的维护成本。

Mac 确需偏离时，在对应设计或补丁记录中写明理由、影响范围、验证办法和重评条件。同步时优先复核受上游变化影响的差异。上游已有等效保护时，验证后再移除重复适配，保留已批准的行为要求。

明显超出上游保护范围、显著增加复杂度、改变权限模型或引入长期基础设施时，说明现实触发条件、用户损失、必要性、更简单的替代方案、实施与维护成本、验证和回退条件。可在现有设计或审查记录中说明。需事先确认的事项见[开发入口](../AGENTS.md#产品基准与决策)。

## 何时调整复用范围

[长期方向](ROADMAP.md#逐步降低对上游的依赖)是让 Mac 版能独立维护。继续以原作者两端的产品行为和安全目标为基准，按[现有时机](#何时同步)评估稳定版。减少直接修改共享源码能降低合并冲突，但运行时依赖也会失效。例如 [Mac 下载适配器](media_download.py)复用上游调度，还依赖 `_build_opts` 和 `_settled`。即使 Git 合并没有冲突，上游改变回调顺序也可能影响窗口判断下载何时完成。

在已有同步演练或故障复盘中，区分原作者核心、yt-dlp 等第三方依赖和 Mac 适配各自引起的问题。记录实际受影响的用户操作、反复变化的接口、处理冲突和补测的时间。结合[适配复核](#媒体引擎适配复核)比较三种做法。

| 做法 | 适用情况与代价 |
|---|---|
| 继续复用 | 上游持续修复站点或网盘兼容问题，本地适配工作少。收益是能跟进修复，代价是升级时要复核调用行为。 |
| 隔离具体差异 | 上游内部字段或回调变动影响 Mac 的用户承诺。把转换集中在现有适配层。例如交付结果由 Mac 核对发布回执和实际文件，上游仍负责调度。需要维护转换和回归用例。 |
| 评估替换一个模块 | 同一处反复失效、长期阻碍日用目标，或上游停止维护关键能力。比较继续适配和自行承担后续兼容修复的成本，计入新旧实现并存、数据迁移、验证和回退。 |

证据不足时保留现状，在下一次相关变更时复核。确需替换时，先说明一个能独立验证的行为、现有调用入口、旧数据保护和退出旧实现的条件。回退要同时考虑程序和数据。涉及架构、安全边界或验收变化时，遵循[维护者确认规则](../AGENTS.md#产品基准与决策)。[Phase 3 规划](ROADMAP.md#phase-3-规划时重新评估)优先用任务恢复来比较这些选择。

## KlaraGraff 的 Mac 移植

[KlaraGraff 的移植版](https://github.com/KlaraGraff/link-downloader/tree/v2.9.2-apple.2)提供平台案例。同步来源仍只有原作者。对方 Mac 版沿用 Qt 桌面界面，使用 PyInstaller，目标为 Apple Silicon、macOS 15 及以上。这里保留 SwiftUI、独立 Python 进程和 macOS 13 目标。引用时区分[已发布版本](https://github.com/KlaraGraff/link-downloader/releases/tag/v2.9.2-apple.2)、后续 PR 和本项目实测。打包与故障案例见[测试手册](TESTING.md#apple-移植案例)。

对方[同步 v2.9.2](https://github.com/KlaraGraff/link-downloader/pull/28)时处理了十个冲突文件，包括上游拆分后的界面和媒体核心。参考其[补丁表](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/patches/PATCHES.md)和[接口测试](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/tests/test_upstream_contracts.py)，同步时重点核对两件事。

1. 用[同步前](#同步前)的差异命令找出 Mac 目录外的修改，区分协作文件和共享补丁。对照[共享源码修改清单](#共享源码修改清单)，说明仍需保留的行为、冲突处理与撤除条件。以 Git 差异为准，沿用同一份清单。
2. 上游移动或改名函数时，先找出 Mac 绑定到哪个调用点，再用[实际客户端](#媒体引擎适配复核)验证。优先检查在运行时被替换的函数。即使参数名没变，仍需验证任务结果、成品和进程退出。

例如原作者已合入 [#62 工具名称适配](https://github.com/MoyerZhang-Claude/link-downloader/pull/62)。采用包含该改动的稳定版时，一起复核 [工具安装](media_tools.py)、[引擎预检](media_core.py)和包内资源定位。确认不依赖兼容链接也能发现工具、合并、核验及正确拒绝缺件，再移除对 `.exe` 链接的要求。保留固定版本与校验值。

## 何时同步

| 触发条件 | 处理方式 |
|---|---|
| 开始新阶段 | 比较共同基线与最新稳定版，优先在新接口落地前同步 |
| 上游发布正式版 | 核对发布说明、标签提交和实际差异，评估共享核心、构建、测试和已有补丁。无需逐个跟进日常提交 |
| 凭据、误删、文件损坏或严重下载故障 | 立即判断影响和修复版本，优先安排验证。若仅开发分支有修复，说明提前引入的风险再决定 |
| 仅其他平台界面变动 | 确认没有共享逻辑或测试变更后可推迟到下一次发布或阶段交接 |
| 功能开发中途或上游大规模重构 | 日常更新等当前工作形成稳定提交。重构先在独立环境验证接口、迁移与回退成本，再决定同步范围 |

报告当前基线、候选提交、受影响行为和建议。延后时注明重评条件。同步授权不包含推送、发布或修改远程任务。

## 同步前

在仓库根目录分步执行。先确认工作区干净、其他 Agent 没在同一目录工作。下列命令适用于独占工作目录。若其他 Agent 正在开发，另建独立工作树，从个人分支试合并已核实的上游提交，不要在共用目录切分支。任何一步异常都先停下核实。

```sh
git status -sb
git remote -v
git fetch --no-tags upstream main
git fetch --no-tags origin main codex/macos
# 输入本次选定的正式版标签，例如 v2.9.2
read -r tag
git fetch --no-tags upstream "refs/tags/$tag:refs/tags/$tag"
target=$(git rev-parse --verify "refs/tags/$tag^{commit}")
git merge-base --is-ancestor "$target" upstream/main
git rev-list --left-right --count "main...$target"
git rev-list --left-right --count "origin/main...$target"
git log --oneline codex/macos..origin/codex/macos
git log --oneline "codex/macos..$target"
git diff --stat "codex/macos...$target"
# 反向查看共同基线以来的本地改动，排除 Mac 专属目录和历史归档
git diff --name-only "$target"...codex/macos -- . ':(exclude)macos/**' ':(exclude)docs/macos-review/**'
```

核对目标提交与发布记录一致、属于上游历史。若标签冲突、任一计数左边非零或个人远端有未整合提交，先核实差异，禁止强制覆盖。目标已在个人开发分支中则无需再次合并。需要额外核对 Android 版本基线时，按目标提交的 `tools/android_baseline.json` 获取上一版标签。即使 Git 合并无冲突，也要检查行为，特别留意测试和发布工作流。

| 上游改动 | 在试合并分支验证 |
|---|---|
| 解析回调、任务字段、Go 协议 | 用实际调用方检查多结果、终态及消息编解码 |
| 文件交付、凭据与存储 | 同名保护、取消清理、匿名隔离。迁移只用测试副本，Git 回退不会还原数据库 |
| Python 依赖 | 在干净的 3.13 环境按新依赖安装，运行 pip check 和 pip freeze，核对差异后更新 Mac 约束。不要套用 Windows 约束 |
| Go 模块 | 检查工具链与正式构建标签，准备新依赖后重跑回归 |

## 先在临时分支验证

```sh
git switch main &&
git merge --ff-only "$target" &&
git switch codex/macos &&
git log --oneline HEAD..main
```

最后一条无输出就结束。否则运行 `./macos/check` 和 `./macos/check full`，记录旧基线。试合并前再次确认工作区干净、main 等于选定提交。以下命令在同一终端执行。

```sh
trial="codex/check-$(git rev-parse --short main)"
git switch -c "$trial" &&
git merge --no-ff --no-commit main
git status
git diff --cached --stat
git diff --cached --check
```

若分支已存在，先查上次进度。冲突按行为逐项解决，只暂存核对过的文件。核对作者、提交者及合并范围后，先在临时分支保留原始合并提交。适配补丁先复现失败，单独提交并登记，避免混入上游合并记录。

```sh
git commit -m "Merge upstream $tag into the macOS development line" &&
# 与目标版本对照，核实合并后的共享差异
git diff --name-only "$target" HEAD -- . ':(exclude)macos/**' ':(exclude)docs/macos-review/**'
```

在临时分支重跑快速和完整检查，核对 [Mac 测试](TESTING.md) 的独立汇总。普通改动沿用原环境，依赖变化时保留旧环境，用独立干净环境验证新组合。对比具体用例、关键成功标记、跳过原因及正式构建标签。记录实际联合结果、接口影响和未验证项，更新交接。确认无新增退化、没有未提交修改后再集成。

```sh
git switch codex/macos &&
git merge --ff-only "$trial" &&
git log -1 --merges --oneline &&
git merge-base codex/macos upstream/main &&
git status -sb
```

确认共同基线为选定提交。需要发布到个人远端时再单独推送到 `origin`。

**中止与恢复**　在合并进行中用 `git merge --abort`，再切回 `codex/macos`。若只在临时分支提交，直接切回即可。已合入个人分支后，先确认合并提交第一父提交是原 Mac 版本。在修复分支按逆序处理依赖新版的后续补丁，再评估 `git revert -m 1 <合并提交号>` 并复测。撤销合并会影响后续再次引入同一批改动，优先考虑小范围修复。

## 媒体引擎适配复核

[匿名环境](media_core.py)和[下载适配器](media_download.py)只在专用 Python 进程内改变行为。同步上游或升级 yt-dlp 时，即使共享文件没有 Git 冲突，也应复核以下运行时接口。

- [系统代理快照](media_proxy.py)经下载任务的设置副本传入 `base_options` 和 `extract`，包括后台刷新与分段重试。用[受控代理测试](test_media_network.py)核对每跳目的地、匿名请求头和代理变化。复核上游 `_reparse` 恢复旧标题和编号前的作品与选轨核对，防止失效后把其他作品交给原任务。
- 分享文案先检查原始网址的账号部分，再复用 [extract_urls](../app/core/links.py)。同步时检查[输入和回执](test_window_protocol.py)及[真实窗口联验](Swift/Tests/LiveSessionTests/WindowIntegrationTests.swift)，确认重复链接、格式编号、原目录与打开成品的身份仍一致。
- 配置导入前的旧资料探测、凭据后端、浏览器读取和运行时更新入口。用虚构资料验证没有扫描或明文降级。
- `DownloadManager` 的工作线程、`_settled`、`vd_cancel_http` 与文件清单。上游允许本地合并让出下载位，交付和停止都必须等文件操作结束。复查 `_finish` 在成品发布后重扫路径的行为。清单为空时按 [Mac 发布回执](media_storage.py)和实际落点判断，禁止误报可直接重试的失败。
- yt-dlp 的 `FileDownloader.sanitize_open`、`try_rename`、`FFmpegMergerPP.run` 及工具进程启动。检查分片和重试是否绕过文件身份核验，检查合并期间替换输入、停读和进程强退。
- 对照[分片策略](../app/fragfix.py)与[相关用例](../tools/offline/fragments.py)，复核有限缺片的判定、终态提示和补齐后的提示清除。升级 yt-dlp 时用[变长 HLS 样本](test_media_fragments.py)核对初始化段、片序和清单时长。另查过滤广告后片序与时长能否一一对应。按[交付决定](specs/01-file-safety-draft.md#已确认的媒体交付决定)分别验证用户看到的估算和每轨实际允许的缺口。
- 以安全恢复上游直链多连接为目标。Mac 通过 [HttpFD 适配](media_transfer.py)校验强实体标识与区间，保留上游多连接资格判断。继续避免 `FastHttpFD` 按文件名删除的回退。用回环请求证明多连接确实生效，核对资源一致性、分段区间覆盖和整物摘要。在 Range 探测时换入临时文件，验证回退、断流重试和取消都保留换入物，再复核多任务并发。

- 内核升级时复查 [RequestsRH](media_requests.py) 逐跳检查及匿名临时会话、[FragmentFD](media_fragments.py) 的 HLS 初始化段和 DASH 编号、[文件适配](media_download.py) 的 `fd:` 输入输出与 [Darwin 排他发布](media_storage.py)。工具版本变化还要验证 [ffprobe 与严格解码](media_validation.py) 的每轨时间和格式，以及 [工具进程组](media_process.py) 在引擎退出、进程继承写入者和并发取消时的寿命。

通过[真实 CLI 套件](test_media_cli.py)和完整检查后再集成。若上游提供等价保护，先验证移除对应适配后同一组用例仍通过。回退时保留用户目录及未交付材料，不用旧版本接管来源不明的临时文件。

## 共享源码修改清单

### Darwin 文件交付

自 v2.9.2 起，上游的 [兜底实现](../pan/internal/fsutil/rename_other.go) 会拒绝 macOS 上的所有安全改名，网盘和种子无法正常交付。将 Darwin 从兜底条件排除，在 [Darwin 实现](../pan/internal/fsutil/rename_darwin.go) 中使用已有的 x/sys/unix 和 `RENAME_EXCL`，让系统原子检查目标并改名。Windows、Linux 的实现不变。文件系统不支持时返回错误，禁止退回先检查再覆盖式改名。此操作只保护目标，源文件归属仍由调用方核实。

每次同步复核 [上游同名测试](../pan/internal/fsutil/rename_test.go) 和 [Mac 并发、目录与失效链接测试](../pan/internal/fsutil/rename_darwin_test.go)。上游提供等价的 Darwin 实现后，先用这些测试验证其行为，再移除本地实现和兜底条件改动。上游覆盖相同场景后再删重复测试。
