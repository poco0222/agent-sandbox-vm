# ASVM 正式包与网页维护

## 范围与作者

2026-12-11，Apple Silicon macOS，高风险变更。基线 `3dd45634670a1f9331a42f6e430e0f768a2f8a8d`，保留既有未提交 Web 工作。起始 `git diff HEAD` SHA-256 为 `608707d63e3cd3baf209d24883139ddaf2fec0ca5de1c78c6629414fd4fe407c`，未跟踪文件校验清单摘要为 `f174959486299d5efe19539c4cb4d6ecc2d65bdfccd86df97adb867b06fe5bdb`。

Astra（Codex）独立设计、单写手实施、合流和自验，self-reviewed。Neon 受限，仓库禁止 Claude。按用户本次决定免互评与独立复核，没有独立审查结论。

## 取舍与兼容

- `scripts/build-release.py` 只打包指定运行文件。正式渠道为 GitHub Releases，三件发行文件与发布步骤见 README。采用同渠道 HTTPS 清单与 SHA-256，未提供独立签名。保留系统 Python 3.9+ 和 Ruby 的依赖，缺少 Apple 开发工具时先提示由本人安装。没有引入 Git、Node 或 Homebrew 运行依赖，也没有安装应用图标。
- `launcher.py` 对外仅接受 `asvm` 和 `asvm status`。使用独立进程组、本机私有套接字和单实例锁。服务端继续使用回环地址、来源检查、双令牌、限长 JSON、CSP 和任务锁。无任务且闲置 15 分钟退出。状态命令不启动控制台、不执行主动公网检测。
- 发行程序版本、私有配置源与已部署副本分离。未自动迁移工作区配置。撤下 VM 终端向导，保留开发用 Web 入口、已部署脚本及内部部署检查。遇到同名旧命令拒绝覆盖。
- Web 先预览，再凭短时票据确认并重新检查。项目更新仅切换程序版本。环境维护只处理有归属证明的入口。主机要求退出 Chrome，卸载前解除默认链接接管。VM 要求先停机并卸载服务，核实安装记录、磁盘配置、控制文件、部署及启停锁。卸载将入口移到状态目录内的私有备份，保留磁盘、账号、浏览器数据、凭据、配对工具、网络与部署配置。配对链接留在本人终端。
- 浏览器实测发现卸载后状态不够明确，已改为「入口已卸载」并增加恢复提示，随后再次执行卸载和修复。旧原生测试仍要求展示已退役的 VM 命令，首次为 RAN-FAIL（`AssertionError: 2 != 0`），更新拒绝分发与无写入检查后通过。

## 自验对象和证据

源码候选的 `git diff HEAD | shasum -a 256` 为 `2d662033bbc6f4e5421d23bda83d4f89b58a9d62ec08e7203164053c7728e38f`。未跟踪文件清单排除本记录以避免自引用，其余路径逐文件 SHA-256 再求摘要为 `fb84dbcc97c5b9b24e2049d6d0612f89e5a0841b3a05f7bdba949fa770c84f15`。执行方均为 Astra。测试使用隔离 HOME、仅公开示例的工作区副本、临时 npm 缓存和合成环境。主测试通过后仅补文档和证据，另核对敏感文件扫描和工作区一致性。

| 结果 | 检查和证据 |
| --- | --- |
| RAN-PASS | `python3 -u tests/test_suite.py` 全部通过，真实 Lima 校验公开示例，旧单实例入口、部署差异、LaunchAgent、并发及故障分支使用替身。 |
| RAN-PASS | `bash native/tests/test_all.sh` 22 项通过。使用已有 Mihomo 对合成材料执行 `python3 -B -m unittest discover -s tests -p 'test_*.py' -v`，94 项通过。 |
| RAN-PASS | `node dashboard/build.mjs`、`node dashboard/check.mjs`、`node dashboard/build.mjs --check`、`git diff --check`。 |
| RAN-PASS | `python3 -B -I scripts/build-release.py 0.1.0 <隔离输出目录>`，ZIP SHA-256 为 `aca5b38582708d1034763e38a334d3d9435c980439c58dd6e7b18fd88d1aee78`，白名单 49 项，逐项核对版本和源码。 |
| RAN-PASS | `tests/test_release.py` 在空 HOME 内替代下载与浏览器打开，使用实际 ZIP 和独立服务进程，核对 PATH、任意目录调用、旧命令冲突、终端退出后复用、缩短超时的闲置退出与重启、坏包保护、网页升级、数据保留。真实内部部署脚本配合模拟 Lima 和 launchctl 验证 VM 入口修复、卸载、恢复后零漂移和拒绝覆盖未知文件。 |
| RAN-PASS | 独立合成调用确认新 API 拒绝缺失写权限、核对配对脚本摘要并仅请求打开终端，状态汇总可读取合成运行实例。未执行真实配对。 |
| RAN-PASS | Orca 专用页验证合成项目升级预览与取消、主机入口卸载及恢复、VM 向导维护确认前禁用提交、提交后跳转实例详情。用最终页面复查主机卸载状态与恢复，专用页与合成服务已关闭。 |
| NOT-RUN | 未在新 Mac 实装，未发布 GitHub Release、在线拉取正式包、运行真实终端配对、验证系统授权、修改实际服务或部署个人实例。未对真实环境执行部署前后差异或运行态验收。 |

## 2026-12-11 续作 · 环境体检、可恢复处理与登录前后验收

仍以 `3dd45634670a1f9331a42f6e430e0f768a2f8a8d` 为基线。承接上一阶段未提交成果，起始 diff 摘要 `2d662033bbc6f4e5421d23bda83d4f89b58a9d62ec08e7203164053c7728e38f`，起始未跟踪清单摘要 `372b779985ddf17fdb5f0f3ab11e70bdf34335d525190dc1e29bc48466486440`。高风险，Astra（Codex）独立设计、实现、合流、自验，self-reviewed。按用户决定免互评与独立复核。未改索引，未提交或发布。

- `dashboard/Care.tsx`、`main.tsx`、`Local.tsx` 和 `Console.module.css` 在首页、首次使用和部署后的详情提供体检、恢复和登录前后验收。构建到 `host/status-panel.html`，沿用本机同源、双令牌和控制台样式。独立实例面板仍可按原方式使用。
- `launcher.py` 通过私有套接字只传启动环境的两类变量存在标记。`vmsetup/checkup.py` 对常用启动文件做有界静态匹配，结果不含变量值。原装环境只读。常规首选新建环境。两项历史缓存和受管主机资料变更须扫描、选择、预览、独立确认，并在部署锁和安装锁内复核。用私有日志、目录描述符和禁止覆盖的移动保存原件，复查失败尝试回滚，中断可从备份列表恢复。资料已变化或归属不明则停止，保留两份资料。不会清理钥匙串或宣称已经注销。
- `vmsetup/web.py`、`acceptance.py`、`browser_probe.py` 与 `native/runtime.py` 将本机检查、主动联网、人工核对分开。主机检查入口版本及变量隔离，经专用代理和 Chrome 测试。Chrome 采样使用独立回环端口、短时挑战和连接所属进程树校验。运行中的 VM 复用状态、出口与 Firefox 审计，并核对运行代次和浏览器会话。Firefox 资料参数、浏览器出口比对、登录与认证方式须本人核对。未取得充分证据时不判通过。当前报告最多三分钟，重新采样清空手选结果。
- `vmsetup/release.py` 扩充发行白名单。此包替代上一阶段未发布的同版本候选。旧候选的 49 项固定清单与本包不同，没有从旧候选在线升级的兼容性结论。已部署入口不会被自动重写，在线主机验收要求先更新不匹配的受管入口。新版主动过滤继承的 `OPENAI_*` 变量。

### 本阶段验证

在临时 HOME 和仅含公开示例的测试副本中执行，使用离线依赖缓存。候选 `git diff HEAD | shasum -a 256` 为 `5339517f773b891fa67f4b780ff560d4774421f81789dd4a8711bdfce9b0657d`，未跟踪清单排除本记录后为 `1b57aeecfc28e2cf8b9f8a6cb04ca198dc6d37f2361f2ca6718e1141556ed756`。完整测试后只补文档，复查工作区、敏感文件扫描与 diff。

| 结果 | 命令与原始结果 |
| --- | --- |
| RAN-PASS | `python3 -u tests/test_suite.py` 输出 `ALL TESTS PASSED`，详见 `suite.log`。 |
| RAN-PASS | `python3 -B -m unittest discover -s tests -p 'test_*.py' -v` 输出 `Ran 108 tests in 80.241s`、`OK`，详见 `unit.log`。其中 `tests/test_checkup.py` 14 项覆盖空环境、权限和路径替换、忙碌拒绝、票据重放、回滚和中断恢复、已有配置保护、回调来源、停机拒绝、陈旧证据和缺失实测。 |
| RAN-PASS | `bash native/tests/test_all.sh` 三组 7、10、5 项均 `OK`，详见 `native.log`。 |
| RAN-PASS | `node dashboard/build.mjs`、`node dashboard/check.mjs`、`node dashboard/build.mjs --check` 和 `git diff --check`。见 `build.log`。 |
| RAN-PASS | `python3 -B -I scripts/build-release.py 0.1.0 "$HOME/release-0.1.0"`，核对 52 项文件及清单，ZIP SHA-256 为 `e122c3a9165426080d9b8078f88cb24a589fe0efcb1f0a6c36c1e830913c70f4`。发行回归覆盖隔离安装、复用、闲置退出、版本切换、坏包保护。临时 `python3 -I -B "$QA/ipc.py"` 输出 `PASS packaged launcher IPC reuse, terminal flags refreshed, no value/name echoed, idle stop`。 |
| RAN-PASS | Orca 任务专用页实际操作合成数据。空 HOME 发行包首页「开始体检」进入无环境状态，后续「准备此应用」需单独同意。历史缓存、受管主机分别预览、确认和恢复，页面提示「已恢复原始资料并复查。」。主机模拟出口一致、WebRTC 无证据时显示「无法确认」。VM 模拟出口与 Firefox 结果，浏览器资料和出口比对仍需本人核对。切换登录阶段清空勾选。修正 VM 文案后在最终构建复查。各页及临时服务已关闭。 |
| NOT-RUN | 真实新 Mac、正式发布或下载、个人配置和凭据、真实清理与部署、真实 VM / 专用 Chrome / Firefox、外部网络和 STUN、本人登录与第三方风控。合成验证不代表这些操作已在真实环境成功。 |

## 原装主机离线复现与验收修正

高风险续作，基线仍为 `3dd45634670a1f9331a42f6e430e0f768a2f8a8d`，承接上次未提交工作。起始 diff SHA-256 为 `5339517f773b891fa67f4b780ff560d4774421f81789dd4a8711bdfce9b0657d`，未跟踪清单摘要为 `7ec21cbe5c9d6cba4c8cbabc19f8de0adbdf5395500bf34a1cee32876ca8ef63`。Astra（Codex）负责仓库、独立入口的定点修正、合流和自验，self-reviewed，用户免互评与独立复核。未清理个人资料，未自动更新受管环境。

- `native/runtime.py` 与独立入口统一使用 curl 返回码、隧道状态和有效地址判断 IPv6 证据。只有明确拒绝本次 CONNECT 或隧道建立后无响应即断开算作信号。TLS、DNS、超时、其他未分类结果和有效 IPv6 地址均不能通过网络门禁。离线状态检查不触发公网探测。
- `vmsetup/hosts.py`、`acceptance.py`、`web.py` 分开报告配置、默认路由和专用代理实测。原装 NY 仅识别入口，命令隔离仍需本人核对。确认后用系统工具经专用监听检查出口。网页不执行原装脚本，只有已运行且参数匹配的 NY 专用 Chrome 才能接收一次性采样引导。回调复核进程树及采样凭证。不会传递控制台凭证给采样页。
- `vmsetup/browser_probe.py` 对正常零候选、仅 mDNS、地址暴露、超时、STUN 报错、初始化与协商失败分别报告。零候选不等于 STUN 可达、UDP 阻断或整体通过。未改变 VM 评分。`dashboard/Local.tsx`、`Care.tsx` 和构建产物 `host/status-panel.html` 提供对应说明和单独授权。
- 仅按本次专项授权，在内存中模拟独立入口的两个变量分支和状态门禁，随后重新核对原件、先做私有备份再原子替换。原件副本和新入口均由本人独占，权限 0700。两条命令路径共用过滤规则，排除 `OPENAI_*` 与 `NODE_OPTIONS` 并保留 Orca 需要的启动变量。真实路径及独立文件摘要仅另行私下交付。仓库与发行包不含独立入口副本。

候选 diff SHA-256 为 `70e0669ee901b436690b8347f98d9ff95cfa260ef2caa7a231af3f6031c8f1d2`，未跟踪清单排除本记录后为 `56026e6677a7a34f602b27fe1ebfc9f94fb8e4c378bdb050717cc847b93cec9f`。以下回归均在隔离 HOME、仅公开示例的测试副本中完成，真实入口仅执行授权的两种离线检查。

| 结果 | 检查与证据 |
| --- | --- |
| RAN-FAIL | 修复前合成 TLS 35 且 CONNECT 200 被原入口误判成功，两条变量分支未清除指定占位值。旧仓库对无隧道证据的 56 直接判阻断。新增回归首次执行返回 `Error: empty` 和原装验收 `409 != 200`，见 `pre.log`。 |
| RAN-PASS | 独立入口的模拟状态与检查命令均能区分 IPv6 地址、拒绝、断开、TLS、超时、解析和无证据。以占位值实际执行新旧入口 `cc env`，过滤结果由否变为是，保留项不变。两次 `status --no-network` 均返回 0。实际启动分支捕获的是隔离夹具内的模拟执行参数，没有启动模型。 |
| RAN-PASS | Orca 专用页走查合成 NY。未同意时按钮禁用，TLS 错误在主机详情和验收均标明原因，浏览器未测。合成断开信号及匹配进程出现后，显示一次性采样引导，模拟回调显示「ICE 采集完成，零候选」。最终构建复查「已识别 · 只读」和 TLS 门禁，专用页与合成服务均已关闭。 |
| RAN-PASS | `node dashboard/build.mjs`、`node dashboard/check.mjs`、`node dashboard/build.mjs --check`，见 `build-final.log`。`python3 -B -I scripts/build-release.py 0.1.0 <隔离输出目录>`，核对 52 个条目，ZIP SHA-256 为 `c84c67acced8c83cda54780f1c27165354eb397943a32dab55daaa74ed8cc58a`。 |
| RAN-PASS | `python3 -B -m unittest discover -s tests -p 'test_*.py' -v` 输出 `Ran 114 tests in 79.269s`、`OK`，见 `unit-final.log`。新增 `tests/test_host_probes.py` 使用真实 JS 脚本与合成 ICE 事件、真实回环回调和进程替身。另更新 `tests/test_checkup.py`、`tests/test_host_environments.py`、`tests/host_fixture.py`。`bash native/tests/test_all.sh` 三组 7、10、5 项均 `OK`，见 `native-final.log`。 |
| RAN-FAIL | `python3 -u tests/test_suite.py` 首轮输出 `ALL TESTS PASSED`。最终版本并行复跑时，原有 `test_dashboard_control_and_concurrency` 的 SIGINT 清理等待在 `tests/test_suite.py:1787` 和 `:1795` 出现 `subprocess.TimeoutExpired`、`timed out after 5 seconds`，详见 `suite-final.log`。本轮未修改面板进程控制、测试或超时设置。 |
| RAN-PASS | 最终版本串行复跑 `python3 -u tests/test_suite.py`，原 SIGINT 清理项通过，输出 `ALL TESTS PASSED`，详见 `suite-serial.log`。并行时出现的一次超时原因未确定。`git diff --check`、敏感文件扫描与隔离副本逐文件核对通过。 |
| NOT-RUN | 真实联网复验、真实专用浏览器和 STUN、用户账号或模型调用、环境清理、部署、发布和自动升级。联网实机复验由协调者另行执行。 |

### 本机 IPv6 默认路由误报续修

Astra（Codex）实施与自验，self-reviewed。沿用上述基线、授权和各项未受影响的结论。起始未跟踪清单 SHA-256 为 `6b3a814336019d733fcbeb13de94cfe07264096406b6b68db2f26b1f54b6011a`。仅修改 `vmsetup/acceptance.py` 的 `local_route`、`tests/test_host_probes.py` 中对应回归和本记录。前后 `git diff HEAD` SHA-256 均为 `70e0669ee901b436690b8347f98d9ff95cfa260ef2caa7a231af3f6031c8f1d2`，修正后未跟踪清单排除本记录为 `9424a3bb7696770466bd66925808c6eef8564f3fd7bd034c9abe0950b8cf4182`。

- RAN-FAIL　实机只读执行 `LC_ALL=C /sbin/route -n get -inet6 default`，返回 0，标准输出为空，诊断明确为 `not in table`。修正前分类为 `found`。补回归后首次执行出现 `AssertionError: 'found' != 'absent'`，共 8 个子用例未通过。
- RAN-PASS　相同实机查询修正后为 `absent`。优先采信明确缺失信息，只有成功返回、无异常诊断、默认目的地和有效接口字段均唯一时才判定存在。其他空白、异常或不足的证据为 `unknown`。隔离副本执行 `PYTHONPATH=tests python3 -B -m unittest test_host_probes -v`，6 项通过，含 12 组路由输入。合成 `/api/accept/read` 和 `/api/accept/test` 均报告路由缺失，独立的代理 TLS 异常仍暂停浏览器采样。
- RAN-PASS　`python3 -B -I scripts/build-release.py 0.1.0 <隔离输出目录>` 重建，ZIP SHA-256 为 `200df8b4c579215b580dfd0391cd744ac4909dccfa40e20fadfb34e51530591e`。核对发行清单、CRC、52 项白名单及逐文件内容，`/bin/sh -n install.sh` 和 `git diff --check` 均通过。
- NOT-RUN　本次未重复全套回归，未操作独立入口、个人环境或浏览器，未做联网复验、安装、部署或发布。

### 主机 Web 验收补查 IPv6 隧道提前关闭

Astra（Codex）实施与自验，self-reviewed。在仓库根目录执行，HEAD `3dd45634670a1f9331a42f6e430e0f768a2f8a8d`。本轮起始 `git diff HEAD` 与未跟踪文件逐项 SHA-256 清单的散列分别为 `70e0669ee901b436690b8347f98d9ff95cfa260ef2caa7a231af3f6031c8f1d2`、`3608ee4462d4d2a1468210a979642649edbac4784ed14250cb4f023d68fc24d5`。保留原有改动。使用临时目录隔离 HOME、测试副本、回环夹具和日志。

- `native/runtime.py` 读取代理 DNS 的明确开关。仅 Web 采集握手阶段信息，在 CONNECT 200、无 HTTP 响应及正文、已发送 ClientHello、curl 35 且 SSL_ERROR_SYSCALL、无证书或成功握手及告警信号时允许进入对照判断。缺少诊断字段的 curl 保留未确认。命令行的拒绝与连接断开判据保持不变。
- `vmsetup/hosts.py` 保留本地检查。`vmsetup/web.py` 在明确授权后由 `vmsetup/acceptance.py` 统一处理主机详情和验收。核实生效配置、默认路由明确缺失和固定 IPv4 后，同一回环监听上两次 IPv6 CONNECT 均须在完整 200 头后 1.5 秒内无数据 EOF，IPv4 对照须保持空闲 2.3 秒。拒绝非完整响应、附加数据和普遍断开。配置或路由变化使相关证据失效。只有合格的有限观察才可沿原有条件继续专用浏览器采样。
- `dashboard/Local.tsx`、`dashboard/Care.tsx` 共用联网说明，更新 `host/status-panel.html`、`README.md` 和 `PRODUCT.md`。不向页面回传原始响应、地址和 curl 诊断。未改变 VM、独立命令门禁或本机 NY 文件。

| 结果 | 证据 |
| --- | --- |
| RAN-FAIL | 修复前回环代理接受 CONNECT 后在 ClientHello 阶段关闭，系统 curl 返回 35，旧逻辑只给出 `tls`。新增 `tests/test_host_probes.py` 回归首次运行 `FAILED (errors=4)`，包含 `unexpected keyword argument 'web'`，见 `red.log`。补测漂移时测试预期误用 422，实际验收接口按约定返回 409，见 `target2.log`。已更正测试。 |
| RAN-PASS | `PYTHONPATH=. python3 -B "$QA/endtoend.py"` 通过实际系统 curl 和合成回环代理复现握手提前中断，固定出口、配置与路由使用替身。两条隧道各约 0.65 秒关闭，对照保持约 2.5 秒。核验三次 CONNECT 均无 TLS 负载，使用生产时间阈值得到 `observed`，见 `hello.log`、`comparison.log`。 |
| RAN-PASS | Orca 专用测试页对合成 NY 操作。未授权时两处按钮禁用，对照不成立时详情与验收均说明证据不足、暂停浏览器。合格后均显示「本次未观察到 IPv6 出口」，验收显示已打开的专用 Chrome 采样引导，回调替身返回「ICE 采集完成，零候选」。见 `ui-evidence.log`，专用页和临时服务已关闭。 |
| RAN-PASS | `node dashboard/build.mjs`、`node dashboard/check.mjs`、`node dashboard/build.mjs --check`，见 `build.log`。隔离副本执行 `python3 -B -I scripts/build-release.py 0.1.0 "$HOME/release-0.1.0"` 和 `/bin/sh -n` 检查生成的安装脚本，核对 52 项白名单、内容、CRC 和清单。ZIP SHA-256 为 `e3abe81891f8ddb7d7f1e490d5cf8dee38c1c371e2c129643aba705c74e14810`，见 `release.log`。 |
| RAN-PASS | `PYTHONPATH=tests python3 -B -m unittest test_host_probes -v` 12 项通过。包括回环协议与无负载核验、不完整响应、附加数据、对照也断开、路由与配置漂移、证书/超时/解析异常、IPv6 可达、既有拒绝与断开、未授权不补测以及 NY 和受管两入口与采样条件。见 `target-final.log`。 |
| RAN-PASS | `python3 -B -m unittest discover -s tests -p 'test_*.py' -v` 输出 `Ran 120 tests in 95.844s`、`OK`。`bash native/tests/test_all.sh` 三组 7、10、5 项均 `OK`。见 `unit.log`、`native.log`。 |
| RAN-PASS | 项目套件单独串行运行，首轮 `python3 -u tests/test_suite.py` 及加入验收票据路由变化检查后的 `python3 tests/test_suite.py` 均输出 `ALL TESTS PASSED`，见 `suite.log` 和 `suite-final.log`。`git diff --check`、索引无变更及隔离副本逐文件散列核对通过，见 `sources.sha256`。 |
| NOT-RUN | 真实公网、真实浏览器或账号、原装脚本与用户环境、环境清理、部署和正式发布均未执行。实机的提前断开能否重复仍待本人另行授权验证。 |

停写候选 `git diff HEAD` SHA-256 为 `d1ae340295a94ee1b8809defec44fa1afe50816098b4a41ab3d5f218da425b96`。未跟踪文件逐项 SHA-256 清单排除本记录后为 `e3902cfadbfa55a0b2bbbbd5df52ed6003f30971446f1066d91cecbadd96ba3f`。含本记录的最终清单散列随派单结果回传。
