# 主机隔离网页部署

> 当前主机部署入口为 `./setup web`。早期记录中保留旧版 kit 安装、命令行和诊断的决定已取消，详见末节。已安装的个人文件和运行入口不受影响。

目标是在现有 `./setup web` 首页提供主机隔离入口，完成首次部署和复用。涉及共享 Clash 配置、个人文件权限及既有 CLI 兼容，按高风险开发处理。

## 设计和边界

- Astra 和 Neon 独立设计并互评一次。仓库禁止派发 Claude。主会话定案，由 Astra（codex）独立实现和合流，包括 native、vmsetup、控制台、生成 HTML、测试和文档。
- 网页主机部署与 VM 分开路由、票据和进度，沿用同源双令牌和单个后台部署线程。主机部署的私有运行锁覆盖整个执行段，命令和应用入口共用 CLI 安装锁。网页状态来自上次记录，失锁的执行转为需操作。恢复时重新预览，不重放输入、下载授权或维护许可。
- 订阅先验，配置、专用目录及已安装入口按原归属检查。缺依赖逐项确认，安装镜像保留系统隔离标记，在下次执行时清理已完成项。共享配置单独确认，使用已有快照、离线校验、写锁和备份机制。本人重载后重新检查。出口不符时停止，首次私有配置只在验证通过并复核预览后独占创建。
- 进度仅保存固定状态、步骤、提示代码和结果标志。主机沿用当前用户权限和系统网络防护。登录、现有配置编辑、环境诊断与应用启动不在本次范围内。

## 候选与检查

基线 `3dd45634670a1f9331a42f6e430e0f768a2f8a8d`，含既有 VM 控制台改动（差异 `e5692b8e`，未跟踪文件摘要 `b5d18fee`）。本次未提交候选排除本记录本身，`git diff HEAD` SHA-256 前缀 `4d4bf4b6`，未跟踪清单内容摘要 `72f56c66`。测试在公开源码副本、临时 HOME、合成订阅和替身下进行，构建使用锁定版本及离线缓存。

- RAN-PASS · Astra 自验，`python3 tests/test_suite.py` 全部通过（仅公开示例），`bash native/tests/test_all.sh` 31 项通过，指定本机 Mihomo 执行 `python3 -B -m unittest discover -s tests -p 'test_vm_*.py'` 71 项通过，`python3 -B -m unittest discover -s tests -p 'test_local_web.py'` 9 项通过。
- RAN-PASS · Astra 自验，`node dashboard/check.mjs`、`node dashboard/build.mjs`、`node dashboard/build.mjs --check`、`git diff --check`。初次离线构建未命中默认缓存，改用 DevTools 已有缓存的临时副本后通过。
- RAN-PASS · Astra 使用 Orca 专用页、临时 HOME 和合成服务，验证 1360 × 900 桌面与 390 × 844 模拟窄屏。覆盖同名 local VM 切换、首次配置、维护确认前禁止写入、写入后暂停、刷新接回、模拟重载、发布、重新部署与复用。使用替身模拟网络、系统登记和人工重载。安装镜像流程由自动化替身测试覆盖。
- RAN-PASS · 协调者在临时 HOME 中通过网页接口和真实 Mihomo 离线验证了监听预览、未确认时拒绝写入、合成配置备份及模拟重载后的续跑。出口和应用登记使用替身。
- Neon 独立复核因额度限制中断，未出具结论。按用户要求取消后续复核，Orca 已确认任务停止、进程退出。
- NOT-RUN 真实主机安装、个人环境迁移、共享配置更新、实际公网出口验证及在用 VM 生命周期，均超出本次授权。

## 2026-12-11 · 参照 NY 的主机环境管理

本节更新上面的首版流程。涉及个人数据、账号隔离、共享网络、系统链接和旧入口兼容，按高风险处理。用户指定 Astra 直接实施，跳过互评及独立复核。Astra（codex）负责本轮方案、实现、合流和自验，状态为 self-reviewed。未派 Claude，无其他作者或复核方。

### 交互和边界

- `dashboard/Local.tsx` 和 `dashboard/Console.module.css` 在「管理环境」展示原装 NY、旧版 kit、未完成任务和已部署环境。列表无需订阅，默认不出公网。选中环境后展示专属命令、Chrome 入口、链接归属及可执行的检查与修复步骤。旧版仍走 `./setup local` 和原有 doctor。
- `vmsetup/web.py`、`hosts.py`、`local.py` 和 `network_merge.rb` 从当前订阅合并结果列出有可用节点的代理组。复用安装器的备份、锁、预览和网络维护授权。专属端口检查系统监听、已知主机配置与 VM 预留。暂停保留环境名、端口和选择摘要，未验证的出口地址不落盘。继续时重新预览，下载、维护和链接确认分开。
- `native/environments.py`、`install.py` 和 `runtime.py` 在仓外分开保存环境配置、账号目录、Chrome 资料和版本化命令。原装 NY 仅静态识别，保留原路径和数据。运行时检查专用组绑定、拒绝规则次序及实际出口，清理外部认证和路由覆盖，保留 Orca 会话标记。WebRTC 与英文浏览器按专属实例设置。TUN、IPv6 和登录状态的含义单独展示。
- `native/links.py` 只接受支持的 `claude-cli://open` 链接。切换前展示原目标，独立授权后才创建处理应用，回读系统选择并保留恢复入口。支持的二次启动请求经固定 macOS 终端命令重新进入同一专属入口，不执行传入的 AppleScript，不支持的格式拒绝。Orca 由本人配置与登录。
- `README.md` 和 `PRODUCT.md` 更新入口与用户操作。单文件 `host/status-panel.html` 来自项目构建脚本，SHA-256 为 `b6a118e21e5995260c0f394523e998456580913ae74e37c076bdc2435ab1750c`。

### 候选与自验

基线 `3dd45634670a1f9331a42f6e430e0f768a2f8a8d`，包含原未提交差异 `4d4bf4b6` 和未跟踪文件内容摘要 `f89ee3f4`。本轮候选 `git diff HEAD` 摘要 `c6dbb9eb`，未跟踪文件按 Git 清单逐项计算 SHA-256 后汇总，排除本记录为 `4bac0b5f`。公开源码副本 112 个文件在追加本记录前逐字节核对一致。测试使用临时 HOME、合成数据、已有离线缓存和系统调用替身。

- RAN-PASS · `python3 tests/test_suite.py` 全部通过，覆盖公开示例、密钥扫描、Lima、控制面和并发回归。第一次临时 HOME 找不到 limactl，指向本机已有二进制后重跑通过。
- RAN-PASS · 指定本机 Mihomo 执行 `python3 -B -m unittest discover -s tests -p 'test_*.py' -v` 共 91 项，含 `tests/test_host_environments.py` 新增 11 项。覆盖原装与旧版共存、两套真实临时目录发布、账号及代理隔离、端口与路径冲突、保护缺失、重载恢复、双跳链接参数和授权。真实 Mihomo 只在隔离环境检查合成配置。最初测试辅助函数与线程同名，改名后重跑通过。
- RAN-PASS · `bash native/tests/test_all.sh` 共 31 项。原有安装、诊断、依赖及网络流程通过。
- RAN-PASS · `node dashboard/build.mjs`、`node dashboard/check.mjs`、`node dashboard/build.mjs --check`、`git diff --check`。实际构建与一致性检查使用项目锁定的依赖。
- RAN-PASS · Astra 用 Orca 任务专用页检查 1440 × 960 桌面和 390 × 844 模拟窄屏，覆盖 NY 与 kit 并存、新建、维护确认、刷新继续、错误地址拒绝、模拟重载、部署完成、模拟切换与恢复链接、进入 VM 创建页。部分控件操作使用该页 DOM 事件。页面与最终 HTML 相同，后续仅调整后端输入过滤及补测，相关接口通过自动化测试。
- NOT-RUN · 没有真实安装、访问个人配置与账号、改动共享网络、验证公网出口、更改真实默认应用、启动真实终端链接或验证 Orca 登录和派单。AppleScript 仅编译到临时脚本，系统处理器切换与恢复用替身验证。

## 2026-12-11 · 定向修复及网页范围调整

本节取代前文关于旧版 kit 网页兼容的描述。用户决定网页仅管理只读原装 NY 和本工具创建的独立环境。Astra（codex）在原工作区修复和自验，沿用高风险边界。用户免互评和独立复核，本轮为 self-reviewed。没有分派、提交或修改索引。

- `native/runtime.py` 和 `vmsetup/web.py` 共用公共保护目标，网页清单、发布检查、启动及状态检查覆盖域名与两种 IP 地址族。逐条核对有效拒绝，提前命中、重叠网段、不明选项和歧义会阻止通过。正常的无解析选项和无关规则可用。仅从许可的原装启动器静态核对公共目标，不运行脚本。
- `native/environments.py` 与预览接口拒绝保留名称 `env`，发布前复核完整目标，避免两个命令互相覆盖。原装 NY 及已发布目录的路径保持不变。
- `vmsetup/hosts.py`、`local.py` 和 `web.py` 移除旧版网页探测、配置选择和发布分支。无名旧进度不再显示，依赖进度单独标识。仅新建或续跑时避开可解析旧配置的端口和路径，损坏的旧配置不影响常规使用。保留 CLI、doctor、共享锁及真实监听检查。未迁移或更新已安装的运行副本。
- `dashboard/Local.tsx`、`Console.module.css` 只显示 NY 和新环境。填写名称与选择出口时标明第二步，验证发布时标明第三步。`README.md` 和 `PRODUCT.md` 同步最新边界。

### 本轮候选与自验

HEAD `3dd45634670a1f9331a42f6e430e0f768a2f8a8d`，接续候选 `c6dbb9eb / 4d666a48`。本轮跟踪差异 SHA-256 前八位 `2c8287a6`，按上节同一算法排除本记录的未跟踪文件摘要 `820892ff`。生成 HTML 的 SHA-256 为 `aaf030311eaef1d3f964d2e85f210d5f6a74614b75160c488650e917aafab51f`。追加本节前，隔离副本的 112 个文件与工作区逐字节一致。

- RAN-PASS · 修复前复现只含域名、提前重叠和入口重名三个问题。修复后用 AST 比对原装 NY 的全部 15 项公共目标与清单，集合、顺序均一致。
- RAN-PASS · `tests/test_host_environments.py` 15 项、`tests/test_local_web.py` 9 项。首次旧测试适配中，快照包含测试替身自己的调用日志，模拟状态父目录权限过宽。改用合成 HOME 快照和私有状态目录后重跑通过。
- RAN-PASS · `python3 tests/test_suite.py` 全部通过，`bash native/tests/test_all.sh` 31 项通过，指定现有 Mihomo 执行 `python3 -B -m unittest discover -s tests -p 'test_*.py' -v` 95 项通过。仅使用临时 HOME、合成数据和本机离线工具。
- RAN-PASS · `node dashboard/build.mjs`、`node dashboard/check.mjs`、`node dashboard/build.mjs --check`、`git diff --check`。
- RAN-PASS · Orca 独立标签页绑定 `--page`，使用合成服务和页面 DOM 事件。1440 × 960 与 390 × 844 模拟窄屏均显示第二步，无横向溢出。验证 NY 与旧版并存时首页及管理页只列 NY、无名旧进度不占用页面、清单类型与数量、重名提示、维护确认、刷新恢复、仅域名时拒绝、补齐后发布、首页更新、切回 VM 创建页。已关闭任务页和合成服务。系统链接界面沿用上一轮证据，相关自动化用例本轮重新通过。
- NOT-RUN · 未安装或操作真实个人环境、访问公网、更改真实共享网络、设置默认处理器、验证实际登录或启动在用 VM。没有独立复核。

本地临时证据包括 `before.log`、`comparison.log`、`target.log`、`localweb2.log`、`suite.log`、`native.log`、`all.log`、`ui.log`、`candidate.log`、`browser.log`、`serve.log` 和同目录 PNG 截图。

## 2026-12-11 · 移除旧版 kit 命令行

用户取消保留旧版命令行和诊断的要求。本节取代前文及初版设计里的对应承诺。仍按高风险处理，Astra（codex）作为唯一作者直接修复、合流和自验，用户免互评与独立复核，状态为 self-reviewed。未派 Claude。

- `setup` 只列出 Web 和 VM。旧版命令及其选项一律按不支持的参数退出，退出码 2，不调用 Python、打开网页或写入配置。
- `native/install.py` 删除单环境安装、提示和配置写入，`native/runtime.py` 移除共用账号启动和旧诊断，删除 `native/config.example.env`。发布必须指定独立环境，监听检查要求组绑定，Chrome 检查始终核对专用防护。保留原装 NY 的只读识别、已发布环境的路径与入口格式以及共享依赖、网络和文件锁。
- `vmsetup/hosts.py` 仅为资源避让读取能识别的历史配置，不执行原入口。`README.md`、`PRODUCT.md` 与原设计说明同步新范围。没有迁移、重命名或卸载本机文件。
- 合成主机夹具迁至 `tests/host_fixture.py`。原安装测试改为覆盖拒绝旧入口、匿名运行配置、锁、文件保护和浏览器复用。主机回归运行临时发布的专属命令以及两种 status，外部工具和公网全部使用替身。VM 流程直接测试共享订阅读取和网页，保留 VM CLI 验证。

### 候选与自验

HEAD `3dd45634670a1f9331a42f6e430e0f768a2f8a8d`，接续未提交候选 `2c8287a6 / 4b2da374`。被验跟踪差异为 `608707d6`，同一算法排除本记录的未跟踪摘要为 `85ac1ed0`。追加本节前，隔离副本的 112 个公开文件与工作区逐字节一致，已确认不含移除的示例。

- RAN-PASS · `./setup --help` 正常返回，仅列出 VM 和 Web。五组旧命令均退出 2，临时 HOME 仍为空。测试另设工具替身确认没有调起 Web。
- RAN-PASS · `python3 tests/test_suite.py` 全部通过，`bash native/tests/test_all.sh` 22 项通过，涵盖依赖 7 项、网络 10 项及发布边界 5 项。已删除只服务于旧安装和诊断的测试。
- RAN-PASS · 指定既有 Mihomo 在合成环境运行 `python3 -B -m unittest discover -s tests -p 'test_*.py' -v` 共 95 项通过。首次组合检查中 `tests/test_vm_cli.py` 仍将已取消的路由视为成功，出现 `AssertionError: 2 != 0`。删除过时的模拟安装器，改为检查拒绝退出，定向 5 项及完整组合重跑通过。
- RAN-PASS · `git diff --check`、入口生成函数的 AST 对比和共享模块一致性检查。HTML 与上一候选一致，保留原界面验收结果。
- NOT-RUN · 不重复 UI 验收，未访问个人配置、真实 NY 或公网，未进行实际安装部署、卸载、系统默认项调整或 VM 操作。已有运行副本不会因本次源码调整自动更新。

本地临时证据包括 `commands.log`、`targeted.log`、`vmcli.log`、`suite-final.log`、`native-final.log`、`all-final.log`、`compatibility.log`、`candidate-final.log` 及 `final.log`。
