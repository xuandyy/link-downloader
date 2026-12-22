# 复用与维护上游实现

[原作者](https://github.com/MoyerZhang-Claude/link-downloader) 是项目来源和重要技术参考，当前共同基线为 v2.9.2（`3347acc`）。`main` 只跟上游，`codex/macos` 自主维护。保留来源、必要历史、[许可证](../LICENSE)和第三方声明。其他成熟移植用作对照。

## 行为对齐与差异评估

1. 从一个用户操作出发，对照 Windows 和 Android 的帮助、修复历史、实际调用和测试。先用同一批样本验证现成实现，再决定是否适配。区分随包提供、实际调用和实测结果。
2. 优先直接复用。入口绑有界面、存储或平台限制时，先试下层函数、注入现有依赖或改进共享函数。共享业务保持独立于界面。鼓励直接改善源自上游的模块，让通用逻辑独立于具体调用方。共享修改单独提交，说明原调用者行为、验证与回退，避免另写平行实现。
3. 以个人桌面真实风险和近期需求衡量收益，比较复杂度、日常开销、长期维护与跨平台价值。保留差异时说明理由、影响和何时能移除。旧保护、旧测试和原作者做法均可调整，不能忽略可复现的严重损害。

## 如何看待上游更新

- **修复**　查明触发条件，用本项目实际调用和样本判断是否受影响。存在同样问题时修复并核对相关回归，没有对应问题就停止。
- **新功能**　按用户价值、实现代价、可靠性和长期维护决定是否做、如何做。可以直接复用成熟实现、局部移植、借鉴思路、独立实现或不采用。
- **维护**　不追求同步便利、版本一致或减少未来合并冲突。无需按发布节奏试合并，无需为上游保留多余封装。按需记录原提交和依赖，保留许可与归属。查看代码不授权同步或推送，操作遵守[批次授权](../AGENTS.md#授权与协作)。

## 共享源码修改清单

### 直链传输

[FastDownloader](../app/fastdl.py) 把已打开响应的顺序写入、已绑定文件的缺口下载与剩余区间查询分开。原有调用方继续使用 `run()`，Mac 可沿用已授权的首个响应和自有任务库，共用读写、动态分段、重试和取消。用 [FastDownloadTest 和 FastFDTest](../tools/offline/fast.py) 对照独立调用、多连接、暂停和服务器拒绝分段。

### 分片缺失统计

[FragState.missing_summary](../app/fragfix.py) 从原作者提示函数提取每轨缺片统计，原有提示与 Mac [交付回执](engine/media_fragments.py) 共用同一份结果，分片重试和跳过条件不变。同步时用两轨不同缺失比例核对数值及旧文案。回退时先恢复 Mac 调用方，再撤共享补丁。

### B 站列表单页与来源

按 [#86 更新后的 I4](https://github.com/xuandyy/link-downloader/issues/86) 在 [bili_lists.py](../app/bili_lists.py) 提取单页读取、来源转换与站点响应检查。原桌面和 Android 调用仍默认用原会话、参数与整表加载方式。Mac 传入限于本站的读取函数，在本机授权下按页确认和取消。投稿使用相同的分页与签名函数，客户端环境由调用方如实提供。保持桌面凭据读取关闭。

调整时重点核对来源键、分页参数、失效标记、错误分类和登录检查。运行 [BiliPageTest](../tools/offline/boundaries.py) 和 [Mac 列表复验](TESTING.md#b-站列表复验)。回退先恢复调用方，再撤共享改动。

### Darwin 文件交付

v2.9.2 的 [Go 兜底实现](../pan/internal/fsutil/rename_other.go) 在 Mac 拒绝安全改名，影响网盘和种子交付。排除 Darwin 后由[专用实现](../pan/internal/fsutil/rename_darwin.go)用 `x/sys/unix` 的 `RENAME_EXCL` 排他改名。文件系统不支持则报错，不回退为先检查再覆盖。调用方仍须核实源文件归属。

变更时核对[上游同名测试](../pan/internal/fsutil/rename_test.go)及 [Mac 并发、目录和失效链接测试](../pan/internal/fsutil/rename_darwin_test.go)。

### 测试适配

[Go 限速](../pan/internal/engine/download_test.go) 用虚拟时钟按实际读取量验证合计限速。[核心回环服务](../tools/offline/support.py)与[更新测试](../tools/test_app_update.py)缩短关闭轮询。

## 媒体引擎适配复核

涉及改动时跟踪 [Mac 调用](README.md#架构与源码入口)，尤其是运行时替换、回调顺序、登录授权、传输与保存。用旧样本确认替换后能删除对应适配。

- 媒体解析复用原作者解析结果和字幕选语。仅在 Mac 侧处理可用格式、标题隐私、字幕真实标签与交付。按站授权、系统代理、撤销及账号隔离不能因复用而丢失。
- 对照 Windows [FastHttpFD](../app/fastfd.py)、Android [FastDownloader](../android/app/src/main/python/bridge_download.py)、[FragState](../app/fragfix.py) 与 [TaskFiles](../app/task_files.py)。桌面入口还管理临时文件名、进度文件和回退删除，Mac 由任务库管理断点和归属，直接调用底层下载器。分片共用缺片预算与邻片探测，平台端按本次清单保护首尾。网络明确拒绝时停止，地址过期后按原选择核对。
- [同卷交付](engine/media_storage.py)使用系统排他改名，将下载文件本身或合并输出交付给用户。沿用交付前记录意图、失败后核对的任务语义。续传只复制已登记的有效区间并核对摘要，保存新断点后才回收旧材料。跨卷按实际文件系统能力验证。
- [核验](engine/media_validation.py)使用 FFmpeg 工具链，来源时长仅辅助抽样，不设统一尾差门槛。合并遇错误终止，已有确认缺片的流允许时间戳不连续并保留不完整提示。[完整解码](TESTING.md#测试要求的依据)留在回归与验收。

## KlaraGraff 的 Mac 移植

[KlaraGraff](https://github.com/KlaraGraff/link-downloader/tree/v2.9.3-apple.1) 沿用 Qt 与 PyInstaller。对照其 [Darwin 交付](https://github.com/KlaraGraff/link-downloader/blob/v2.9.3-apple.1/app/task_files.py) 和 [分段传输](https://github.com/KlaraGraff/link-downloader/blob/v2.9.3-apple.1/app/fastdl.py)。关注同卷直接改名、碰撞处理和失败分支。其 [移动卷用例](https://github.com/KlaraGraff/link-downloader/pull/58) 以模拟故障为主。签名、通知和应用安装按本机条件独立验证。
