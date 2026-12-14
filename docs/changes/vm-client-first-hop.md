# VM 使用本机代理的具体首跳

高风险变更，涉及首次授权、网络隔离、启动控制和旧实例。基线为 `123a3ee5837748f9918b333c4118807660ccb6c3` 加工作区差异 `e99712d6f25d1a6eeed41bc9c75b100e41c446c5fb005e2f7934c65a513c64bf`，保留原有两份未跟踪界面文件。联合设计由 Astra 和 Neon 完成，Astra（codex）负责前后端、集成、测试和面板构建。仓库禁止 Claude，独立复核交给新开的 Neon 会话。

## 范围与取舍

- 只为 VM 增加 Clash Party、FlClash。原 Clash Verge 合并流程、首跳 VPS、主机环境、既有控制脚本文件集合及发行包清单保留。无新标记的实例沿用原路径。换客户端、换节点或改监听时，预览与实际创建都会检查维护许可，并在切换前停止旧隧道。
- [Clash Party 内核位置](https://github.com/mihomo-party-org/clash-party/blob/6b94497f/src/main/utils/dirs.ts)和 [FlClash 的内核路径](https://github.com/concord-net/FlClash/blob/3a209900/lib/common/path.dart)用于限定自带内核。两款均使用带密钥、拒绝匿名读取的回环控制接口。通过进程可执行文件、权限、签名完整性、监听和已建立连接的本机端口归属核验。未采用客户端私有订阅、任意控制器地址、自动修改覆写或系统代理。签名完整性不等于厂商身份认证，请从可信来源安装应用。
- 只接受明确绑定到具体节点的生效精确规则。域名需先经指定首跳解析，单靠落地地址的精确规则无法保证该路径。两款新增入口限公网 IPv4、TCP 落地。缺规则时用户自行决定是否添加，保存后需重新读取，控制台不会覆盖冲突规则。
- [Mihomo 节点 ID](https://github.com/MetaCubeX/mihomo/blob/v1.19.34/adapter/outbound/base.go) 随节点重建而变化。绑定涵盖客户端、控制口、代理监听、具体节点类型、名称、ID 和落地地址端口。测量与部署前复测另按完整落地参数和实例验证。出口相同不能替代首跳证明。
- 从控制台加载仓内 `host/status-panel.py`，与独立部署入口共用核验实现。测量经受限临时工具，部署及启动复验新连接，运行时 SSH 反向隧道只转发给私有 Unix 套接字。每条请求只接受绑定的 CONNECT 目标，核对 [Mihomo 新连接](https://github.com/MetaCubeX/mihomo/blob/v1.19.34/tunnel/statistic/tracker.go) 的 ID、来源、入口、落地和实际规则链后才转发。周期复查失败时关闭隧道。状态查询只读本机控制器，空闲不报告实测通过。

## 验证记录

本次使用公开源码的临时副本、隔离 HOME、回环服务和合成数据。可选实机检查与独立复核另记。工作区最终差异和未跟踪文件摘要由协调者随冻结候选记录，避免文档自引用。

- RAN-PASS　离线重建面板，`npm_config_offline=true node dashboard/build.mjs --check`、`node dashboard/check.mjs` 和 `git diff --check` 通过。
- RAN-PASS　隔离副本运行 `python3 tests/test_suite.py` 全部通过，包含 Verge 6 组模拟、就绪 37 组、部署清理和保密检查。运行 `python3 -B -m unittest discover -s tests -p 'test_*.py' -v`，共 186 项、181 项通过、5 项跳过。原有发布包构建、安装、升级、修复及卸载回归均通过。运行 `bash native/tests/test_all.sh`，22 项通过。
- RAN-PASS　`tests/test_vm_clients.py` 的 7 项覆盖两款客户端的模拟读取、测量、预览、部署和复检，以及错绑、直连、旧连接、端口顶替、匿名访问、缓存篡改和启动阻断。应用归属、出口查询和实际安装用替身，控制器、HTTP 与 Unix 套接字使用隔离回环。另用合成进程检查监听和连接归属、沙盒只允许指定回环端口，以及 OpenSSH 反向转发参数解析。
- RAN-FAIL（已解决）　早期副本缺少 Git 元数据和离线 npm 缓存，另一次回归暴露旧 Verge 检查入口的兼容问题。为副本初始化独立 Git 元数据，指定已有离线缓存，保留原函数并增加分发入口后完成上述复跑。
- NOT-RUN　5 项需另给真实 Mihomo 的可选测试，真实两款客户端签名、安装包及控制器行为，实际下载和联网出口，浏览器交互，VM 开机与部署。未读取个人配置、提交或发布。独立复核待协调者发起。

## 首轮独立复核后的回修

Neon 对 `9a1bee06` 的整包复核发现两个阻断。普通用户按进程枚举文件描述符时看不到提权内核，已完成实例在节点 ID 变化后也没有重新选择入口。以下修改仍由原作者 codex 完成。

- B1　`host/status-panel.py` 逐行读取系统 TCP 表，只保留目标监听及同一连接对端的 PID。支持带进程名的 PID 列及旧版独立 PID 列。要求唯一回环监听、完整已建立连接四元组和进程路径同时相符。连接尚未分配时最多再查三次，每次间隔 40 毫秒。归属冲突、地址不符、格式无法解析或命令失败时停止，返回端口归属提示。未确认的连接收不到授权密钥或业务请求。无需提权、常驻辅助程序或保存连接表。
- B2　`dashboard/VMHome.jsx` 和 `dashboard/Deployment.tsx` 可从当前已完成实例直接进入「重新选择首跳」。保留实例名，即使只有一个节点也需手选。重新输入落地、测量和复核后必须确认网络维护。`vmsetup/web.py`、`engine.py`、`guest.py` 在预览、运行和创建阶段复核原实例，缺盘或归属记录不完整时中止。沿用已有挂载校验、先停旧隧道、再同步控制脚本和启动复检的流程。绑定失效后仍须手动恢复。
- 修正中继转发沿用握手超时、规则元数据为空、损坏授权无法重设和首次下载错误指引。节点名可含斜线、冒号等常用符号，仍拒绝控制符、逗号、可疑凭据和链接。复制规则继续使用带引号的单个 YAML 字符串。
- RAN-PASS　`tests/test_vm_clients.py` 和 `test_vm_guest.GuestTests.test_prepare_create_and_resume_preserve_disk_and_separate_ips` 定向共 11 项。两款客户端提权进程与老版连接表使用合成数据，当前 macOS 格式另用真实回环套接字、两个同用户子进程复用同一端口验证，替换前后的错误 PID 均被拒绝。重建面板、离线 `node dashboard/build.mjs --check`、`node dashboard/check.mjs`、`git diff --check` 均通过。
- RAN-PASS　隔离公开源码副本的 `python3 tests/test_suite.py` 全部通过，`python3 -B -m unittest discover -s tests -p 'test_*.py' -v` 共 189 项，184 项通过、5 项跳过，`bash native/tests/test_all.sh` 22 项通过。用独立回环传输检查中继进入转发时两个套接字的超时均已清除。
- NOT-RUN　回修作者未执行 5 项真实 Mihomo 可选检查、跨用户真机提权内核、真实安装包、浏览器、联网代理和 VM 部署。不同系统若无法提供可确认的进程归属，仍会拒绝授权或连接。

## 最终验证与独立复验

基于上述 HEAD，回修后 `git diff HEAD` 的 SHA-256 为 `a8b82fe5e9eaa114d3e608b9dd028efba22cb66385fe5174470bccb565b6e0c6`。含未跟踪文件的 159 个文件在补记本节前与隔离测试副本逐字节一致，合计摘要为 `cbedc674665288dfabf6fdc9a4aeefb058f44cbfb3da4d77aeb9bd065a929d35`。

- RAN-PASS　协调者使用 Mihomo 1.19.33，在隔离副本设置 `ASVM_TEST_MIHOMO` 后重跑全部 189 项单测，无跳过。两条新增路径另以模拟应用身份和本机回环服务验证真实内核的连接归属、规则命中、双跳检测与数据传输。
- RAN-PASS　浏览器使用构建出的控制台与模拟接口，从已完成的非默认实例进入「重新选择首跳」。实例名不变，单节点仍要求手选。测量和预览请求均携带原实例及重绑标记，维护确认前返回可保留输入。未执行真实维护。
- RAN-PASS　Neon 独立定向复验通过，B1、B2 均关闭。11 项定向测试通过，另检查了普通用户读取高权限进程监听归属和拒绝多进程端口接管。仓库禁派 Claude，本次由 Neon 单独复核。
- NOT-RUN　未使用官方 Clash Party 安装包和 FlClash 的普通及 TUN 授权模式验证完整流程，未实测首次工具下载、公网双跳或 Lima 实例启停及重绑。逐连接核验和客户端嗅探可能增加延迟。运行中短暂失去核验证据会停止隧道，需手动恢复。若隧道与首跳同时报错，首页可能先提示检查首跳。
