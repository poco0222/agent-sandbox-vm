# 主机网络验收

基线 `b50af36ab95c573750bb338aec4e1838637f03ff`，接续[启动检查](host-network-checks.md)和[双跳与订阅刷新](host-network-sequences.md)。本期开始时跟踪差异 SHA-256 为 `1d2574f5251bdaede8f81e77b9450ef730f844d831b654cd12cb21958bff4ff2`。网络验收和旧结果失效涉及安全边界，按高风险变更处理。Astra 与 Neon 联合设计，整包仅 Codex 实现和合流。仓库禁派 Claude，由协调方安排全新 Neon 会话独立复核。

## 核对范围

- `vmsetup/network_probe.py` 在完整联网验收时把域名交给专用监听，校验证书后保持连接，用与监听同进程的本机控制器核对源和入站地址、端口、目标、监听名、组和所选链。中转记录单独提供旁证，不具有请求级关联标识。用同一条连接读取限长 IPv4，不跟随重定向。缺少或无法唯一匹配的连接不会通过。仅检查该探针，不评估其他应用是否共用节点。
- `vmsetup/acceptance.py` 区分代理与 Chrome 的结果。Claude Code 业务连接未测，最终 DNS 解析路径未确认。WireGuard 落地未确认远端 DNS 时只提示核对。独立命令、日常启动、发布及 VM 的检查条件不变，原装入口只读。没有新服务、配置迁移或强制入口更新。
- `vmsetup/browser_probe.py` 核对两次回调的进程树及唯一 Chrome 根进程和启动时间。仅当代理符合采样条件并已确认联网时，Chrome 才用现有目标检查 IPv4、IPv6 和 WebRTC。跨域异常不能证明 IPv6 阻断。主地址和关联地址都参与判断，IPv6 与 ICE 地址只回传分类。服务方可见来源。
- `vmsetup/web.py` 按环境撤销旧联网票及冲突中的在途验收，签票和复查时核对浏览器身份。网页提示、结果与恢复方法见 [README](../../README.md#如何看主机结果)。`dashboard/Care.tsx`、`Local.tsx` 和 `api.ts` 负责展示和跨页复查，单文件面板随构建更新。

## 自验

仅用临时副本、临时 HOME、合成配置、回环服务和离线缓存。以下结果由 Codex 执行。未访问个人环境或公网。

- RAN-FAIL　修正前两项回归共四处失败。代理 IPv6 可达或超时时详情仍返回成功，验收超时后旧票仍有效，mDNS 主地址带内网关联地址时仅报 mDNS。
- RAN-PASS　隔离 Mihomo 与回环 HTTPS 验证单跳和双跳的连接字段、同套接字固定 IPv4 比对。测试替代监听归属、配置读取和测试证书信任根，实际经过本地控制器 PID 校验。浏览器脚本使用合成 ICE 和网络回执。单独核对测试进程的启动时间读取。
- NOT-RUN　真实网络、浏览器跨域行为、真实 Chrome 和 Claude Code、原装入口、部署及视觉验收。本轮独立复核由协调方另行记录。
- RAN-PASS　`python3 tests/test_suite.py` 通过（含泄漏扫描、示例 Lima 校验与面板一致性），`bash native/tests/test_all.sh` 23 项通过。指定离线 Mihomo 后，`python3 -B -m unittest discover -s tests -p 'test_*.py' -v` 224 项全部通过。补查了其他环境票据保留、同一进程号更换启动时间、并发失效，以及错误 PID、错误监听、错误出口和不可信证书。
- RAN-PASS　`node dashboard/check.mjs`、`node dashboard/build.mjs`、`node dashboard/build.mjs --check` 及 `git diff HEAD --check` 通过。被验候选跟踪差异 SHA-256 为 `b6977ede6ae69079cc519e12a15467f1d74d8def7bfef1c0ff6b628efac42682`，补记本节前 31 个文件的校验清单 SHA-256 为 `1fbc36ce061038e97f07ad8b415270a327f98d774226639e20abf560779eaaaf`。

## 旧版双跳兼容回修

Neon 独立初审发现，旧版按代理组选定的域名落地或部分 UDP 落地会误报缺少中转证据。Codex 仅调整旧版主机验收的中转匹配。域名必须与中转记录的主机名完整相符，只忽略 ASCII 大小写和一个末尾点，不在本机解析。字面 IP 仍须精确匹配。TUIC、Hysteria、Hysteria2 和 WireGuard 按 UDP 核对，仍要求协议、端口与链一致，证据不足仍暂停采样。受管固定双跳和 VM 的判据不变。

- RAN-FAIL　修复前 6 个合成样本出现 `'unknown' != 'pass'`。禁外网 Mihomo 回环复现了嵌套代理组中的域名落地误判，字面 IP 对照通过。
- RAN-PASS　修复后同一回环场景的域名和字面 IP 都通过，域名有已解析 IP 的情形另用合成样本验证。四种 UDP 协议各自的本机首跳握手与中转记录在两轮组合实验中均匹配。额外重复实验曾在首跳接受连接时超时，未取得记录的轮次不计为通过，未验证完整 UDP 落地服务。
- RAN-PASS　`python3 tests/test_suite.py`、`python3 -B -m unittest -v test_host_probes test_host_network test_vm_network test_checkup`（80 项）及 `git diff HEAD --check`。回修跟踪差异 SHA-256 为 `d24fdf6f382ff8139bab390f1c4c8ea9e0751f22f9e174c3497f7dde90db3de9`，补记前清单 SHA-256 为 `27ba86555c112929067c4dafcca0e4f8a8a28400693177ea1cdd17179fd1402e`。
- NOT-RUN　实现方未重跑其他未受影响的测试，沿用上次原生和前端自验。未访问公网、个人环境或真实客户端，未部署。

## 独立复验与页面验收

Neon 独立复验通过。复验前后及协调方补记本节前，31 个文件与清单一致，清单 SHA-256 为 `0cff1ae9946492f53f6110236412f4520a60134fc86dee51bef4ddff4243fde7`。本次补记仅更新复验记录。

- RAN-PASS　Neon 核对了 23 组中转匹配边界，确认旧版域名、UDP 兼容问题已解决，受管主机和 VM 的严格条件未放宽。独立运行 80 项定向测试，78 项通过，2 项需启动内核的测试跳过，已核对实现方同版 80 项全部通过的记录。
- RAN-PASS　协调方用隔离的 Mihomo 回环环境复测嵌套中转组。域名落地从无法确认变为通过，字面 IP 落地仍通过。部分仅发 CONNECT 的样本曾在首跳接入前超时。补发 TLS ClientHello 后，四种 UDP 协议连续三轮均观察到预期首跳和中转记录。
- RAN-PASS　隔离页面用五组验收回执和三组主机详情回执检查状态切换。补齐模拟服务缺少的本地检查接口后，首页正常显示。IPv6 无法确认或可达时，旧成功提示均被替换。
- NOT-RUN　未验证完整远端 UDP 链路、真实公网、浏览器跨域响应或 Claude Code 业务流量。未部署。
