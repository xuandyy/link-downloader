# 复用与维护上游实现

[原作者](https://github.com/MoyerZhang-Claude/link-downloader) 是同步来源，当前共同基线为 v2.9.2（`3347acc`）。`main` 只跟上游，`codex/macos` 自主维护。保留来源、必要历史、[许可证](../LICENSE)和第三方声明。其他成熟移植用作对照。

## 行为对齐与差异评估

1. 从一个用户操作出发，对照 Windows 和 Android 的帮助、修复历史、实际调用和测试。先用同一批样本验证现成实现，再决定是否适配。区分随包提供、实际调用和实测结果。
2. 优先直接复用。入口绑有界面、存储或平台限制时，先试下层函数、注入现有依赖或改进共享函数。共享业务保持独立于界面。必要的共享修改单独提交，说明原调用者行为、验证与回退，避免另写平行实现。
3. 以个人桌面真实风险和近期需求衡量收益，比较复杂度、日常开销、长期维护与跨平台价值。保留差异时说明理由、影响和何时能移除。旧保护、旧测试和原作者做法均可调整，不能忽略可复现的严重损害。

## 何时同步

新阶段前、有价值的正式版、严重回归或安全问题出现时评估。先查稳定版与当前基线的差异，核实修复是否依赖其他改动。按价值整体吸收、局部移植、仅借鉴思路或暂不采用。局部移植注明上游提交和必要依赖。上游停更或适配代价持续偏高时，自行维护受影响部分，保留已有资料与接口兼容。

评估不授予同步权限。获准后核对远端、标签和工作树，保留当前基线，在独立短分支试验。用 `git merge-base` 和 `git diff` 复核共享改动，确认原作者与 Mac 的实际调用，按[测试范围](TESTING.md#按改动选择验证范围)验证。整体合并保留历史，局部修改可独立撤回。失败先保留证据并退回原基线，勿强推、改写历史或推送隐私备份。提交、合入、推送及发布分别遵守[授权](../AGENTS.md#授权与协作)。

## 共享源码修改清单

### 分片缺失统计

[FragState.missing_summary](../app/fragfix.py) 从原作者提示函数提取每轨缺片统计，原有提示与 Mac [交付回执](engine/media_fragments.py) 共用同一份结果，分片重试和跳过条件不变。同步时用两轨不同缺失比例核对数值及旧文案。上游提供相同统计后改接该入口，回退时先恢复 Mac 调用方，再撤共享补丁。

### B 站列表单页与来源

按 [#86 更新后的 I4](https://github.com/xuandyy/link-downloader/issues/86) 在 [bili_lists.py](../app/bili_lists.py) 提取单页读取、来源转换与站点响应检查。原桌面和 Android 调用仍默认用原会话、参数与整表加载方式。Mac 传入限于本站的读取函数，在本机授权下按页确认和取消。投稿使用相同的分页与签名函数，客户端环境由调用方如实提供。保持桌面凭据读取关闭。

同步时重点核对来源键、分页参数、失效标记、错误分类和登录检查。运行 [BiliPageTest](../tools/offline/boundaries.py) 和 [Mac 列表复验](TESTING.md#b-站列表复验)。上游提供等效入口后撤销对应补丁。回退先恢复调用方，再撤共享改动。

### Darwin 文件交付

v2.9.2 的 [Go 兜底实现](../pan/internal/fsutil/rename_other.go) 在 Mac 拒绝安全改名，影响网盘和种子交付。排除 Darwin 后由[专用实现](../pan/internal/fsutil/rename_darwin.go)用 `x/sys/unix` 的 `RENAME_EXCL` 排他改名。文件系统不支持则报错，不回退为先检查再覆盖。调用方仍须核实源文件归属。

每次同步核对[上游同名测试](../pan/internal/fsutil/rename_test.go)及 [Mac 并发、目录和失效链接测试](../pan/internal/fsutil/rename_darwin_test.go)。上游等效实现通过同组验证后再撤除补丁及兜底条件改动。上游覆盖相同场景后再删重复测试。

### 测试适配

[Go 限速](../pan/internal/engine/download_test.go) 用虚拟时钟按实际读取量验证合计限速。[核心回环服务](../tools/offline/support.py)与[更新测试](../tools/test_app_update.py)缩短关闭轮询。上游等效覆盖后移除相应补丁。

## 媒体引擎适配复核

同步时跟踪 [Mac 调用](README.md#架构与源码入口)，尤其是运行时替换、回调顺序、登录授权、传输与保存。上游接口变动即使没有 Git 冲突也可能影响行为。用旧样本确认替换后能删除对应适配。

- 媒体解析复用原作者解析结果和字幕选语。仅在 Mac 侧处理可用格式、标题隐私、字幕真实标签与交付。按站授权、系统代理、撤销及账号隔离不能因复用而丢失。
- 跟踪 Windows [FastHttpFD](../app/fastfd.py)、Android [FastDownloader](../android/app/src/main/python/bridge_download.py)、[FragState](../app/fragfix.py) 与 [TaskFiles](../app/task_files.py)。按实际内容一致性和文件归属验证断流、恢复、取消、重名及失败。原地持续干预私有临时文件的极端样本不再单独否决复用。
- 复用系统排他操作和已有工具。临时副本、区间摘要、地址指纹、ACL 冻结等均按实际需要取舍。不同卷按真实文件系统能力验证，不从模拟推断实盘可用。

## KlaraGraff 的 Mac 移植

[KlaraGraff](https://github.com/KlaraGraff/link-downloader/tree/v2.9.3-apple.1) 沿用 Qt 与 PyInstaller。对照其 [Darwin 交付](https://github.com/KlaraGraff/link-downloader/blob/v2.9.3-apple.1/app/task_files.py) 和 [分段传输](https://github.com/KlaraGraff/link-downloader/blob/v2.9.3-apple.1/app/fastdl.py)。关注同卷直接改名、碰撞处理和失败分支。其 [移动卷用例](https://github.com/KlaraGraff/link-downloader/pull/58) 以模拟故障为主。签名、通知和应用安装按本机条件独立验证。
