# 怎样持续跟上原作者

> **历史归档** · 记录最初的分支、环境和签名建议。不要在此更新同步命令或直接照做。仅勘误原建议，现行流程见 [上游维护手册](../../macos/UPSTREAM.md)。

## 现状与分支

按本地 Git 记录，`origin` 指向 xuandyy/link-downloader，`upstream` 指向 MoyerZhang-Claude/link-downloader。当前 `main` 跟踪的是 `origin/main`。它和两个远端跟踪分支都在 `fa17df1`。这是本地保存的快照，没有联网刷新。两个 remote 已经够用。原作者在 [开发说明](../../使用文档/开发说明.md#平台支持说明) 中明确不接收 Mac 适配 PR。即使双方源码一模一样，Git 也不会自动把未来的更新带到你的 Mac 分支。

推荐让 main 只快进到上游版本，`codex/macos` 做个人长期开发分支。较大的功能从它另开短分支，合回个人分支。不要把自己的 Mac 工作合向原作者。长期分支用 merge 保留历史，减少反复解决同一补丁的机会。分支名是建议。本次只写审查材料，没有切分支、提交或推送。

**第一次**，若保留这份审查，在当前 main 基线上先运行 `git switch -c codex/macos`，确认新文件只有预期的六份，再仅在该分支提交 docs/macos-review。这样 main 仍然干净。之后按需要把分支推到自己的 origin。任何一次上游合并前，先完成或妥善保存手头工作。

**以后每次同步**，以下分段手动执行，中间出现意外就停下来检查。例子假定本地已有 codex/macos，工作区干净。

```sh
git status --short --branch
git remote -v
git fetch upstream
git fetch origin
git log --oneline main..upstream/main
git diff --stat main upstream/main
git rev-list --left-right --count main...upstream/main
git rev-list --left-right --count origin/main...upstream/main
```

两行计数各自左边应为 0，说明两个 main 都没有上游缺少的提交。非零先查清分叉，不强推。重点看依赖、解析入口、任务状态、数据迁移、Go 协议和工作流。最近 40 个提交里，manager.py 出现过 7 次，gui.py 出现过 5 次，改这些文件的代价会持续累积。

```sh
git switch main
git merge --ff-only upstream/main
git switch codex/macos
git log --oneline HEAD..main
git diff --stat HEAD...main
```

如果最后没有新增提交就结束。如果有，先在测试用副本备份任务和历史，记录当前通过的测试。在 Mac 分支创建一个临时检查分支，名称用本次上游短提交号避免重复。

```sh
git switch -c "codex/check-$(git rev-parse --short main)"
git merge --no-ff --no-commit main
git status
```

冲突时按行为逐段处理。例如原作者加了取消清理保护，本地仅换工具名，就保留新保护，在调用工具处重新加上 Mac 路径。逐个 git add 已处理文件，再查 `git diff --cached`。有疑问用 `git merge --abort` 回到检查分支起点。已经完成合并提交就切回未动过的 codex/macos 排查。Git 回退不会撤销数据库迁移，所以测试不要直接用日用目录。

检查顺序为共享回归、协议样例、实际进程启动/退出、本地下载与恢复、从 Finder 启动。通过后在检查分支执行以下命令。若日志显示已经合并，不额外创建空提交。

```sh
git commit -m "Merge upstream main after macOS checks"
git switch codex/macos
git merge --ff-only "codex/check-$(git rev-parse --short main)"
```

需要同步到自己的 GitHub 时，核对 origin 后分别执行 `git push origin main`、`git push -u origin codex/macos`。不向 upstream 推送。自动化初期只做新提交提醒和测试，不让机器人自动处理冲突或发布。上游新 UI 不会自己出现在 Swift 界面里。每次合并在记录里区分“已沿用内核修复”“需要补界面”“暂不支持”。

## 环境与依赖

遵循个人偏好，能隔离的开发环境尽量隔离。仓库目前已有 Python 3.13 的 .venv，先用它跑上游基线，不升级、不重装。Mac 专用实验用单独环境。先在个人分支忽略 `/.venv-macos/`，或把环境建在仓库外。以下是未来初始化示例，尚未执行。

```sh
.venv/bin/python -m venv .venv-macos
.venv-macos/bin/python -m pip install -r requirements.txt
.venv-macos/bin/python -m pip check
```

这是起点，包含 Qt 和打包工具。等无界面流程跑通后，按真实导入和测试裁剪；用 Mac 专属锁文件固定间接依赖。上游调整版本时先在全新临时环境验证。不要用全局 pip 或 sudo pip。虚拟环境不会隔离用户文件、浏览器或网络，测试还必须使用临时目录和虚构数据。开发阶段直接指定解释器绝对路径，避免 Finder 继承不到终端配置。打包时在干净环境生成可移动的运行时，避免直接复制带本机路径的 venv。

Go 用原 pan/go.mod、go.sum 和只读依赖模式，隔离 GOCACHE 和产物。Swift 用 Xcode 工程或 SwiftPM，项目独立 DerivedData / .build。FFmpeg、ffprobe 和 JS 运行时不由 Python 虚拟环境管理，显式配置路径、版本、架构。首版只做本机 arm64，先手动升级依赖，记录可回退组合。

## 本机签名与数据

普通 Mac 应用先尝试 Xcode 的 Sign to Run Locally，不需要先购买发布证书。它是本机临时签名，构建变化后系统可能无法把两个版本视为同一身份。用虚构条目测一次“存入 → 重新构建 → 读取 → 拒绝访问”。如果授权失效，保留旧数据并提示恢复。需要特定能力时再检查相应签名要求。参考 [Apple 本地签名示例](https://developer.apple.com/documentation/uikit/implementing-modern-collection-views) 和 [Apple TN3127](https://developer.apple.com/documentation/technotes/tn3127-inside-code-signing-requirements)。

建议把设置、队列和数据库放到 Application Support 的应用专属子目录，测试和开发各自独立。用户成品放用户所选位置。Keychain 由原生层管理，Python 存储后端和 Go 引擎分别接入，避免共享同一密钥。不要默认启用上游更新器。先自用，保留原有 LICENSE、署名和 notices，准备分发时再逐项核对许可证、签名、公证、嵌套可执行文件和依赖来源。
