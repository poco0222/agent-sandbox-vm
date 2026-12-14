# agent-sandbox-vm

把我在 Apple Silicon Mac 上实测过的 Claude Code 环境整理成一键部署工具。你可以在独立虚拟机里运行 Claude Code，也可以在当前 Mac 上使用单独的账号目录和专用 Chrome。

## 快速开始

使用 Apple Silicon Mac 的普通登录账号。正式包包含已构建的网页，使用 macOS 的 Ruby 和 Apple Command Line Tools 提供的 Python 3.9 以上版本。无需克隆仓库，也无需 Git、Node.js 或 Homebrew。若缺少 Python，请先执行 `xcode-select --install` 并完成系统提示。

**发布状态**　本次变更只准备发行文件，尚未发布。以下命令适用于维护者把三个文件上传至[正式发行页](https://github.com/poco0222/agent-sandbox-vm/releases)并标记为最新版本之后。

```sh
( set -eu; f="$(mktemp)"; trap 'rm -f "$f"' EXIT; /usr/bin/curl -q -fsSL --proto '=https' --proto-redir '=https' https://github.com/poco0222/agent-sandbox-vm/releases/latest/download/install.sh -o "$f"; /bin/sh "$f" ) && export PATH="$HOME/DevTools/tools/asvm/bin:$PATH"
```

安装器检查版本、SHA-256、文件清单及可启动性，安装到 `~/DevTools/tools/asvm/releases/<版本>`。需要时会在本人的 `~/.zprofile` 末尾追加一行 PATH，并打开默认浏览器。其他 shell 请在自己的启动文件中加入上方的 `export PATH`。如果 PATH 中已有绑定单台 VM 的旧 `asvm`，安装会停止并保留它。先确认旧脚本的调用方和可用的完整路径，再自行解决同名冲突。

在任意目录使用两个命令。

| 命令 | 用途 |
| --- | --- |
| `asvm` | 打开或复用仅监听本机的管理控制台。退出终端不影响部署，关闭网页后无任务且闲置约 15 分钟自动退出。 |
| `asvm status` | 汇总当前版本、主机入口、本地监听、VM 状态与部署记录。不打开网页、不启动 VM、不主动访问公网。 |

顶部可在「VM 环境」和「主机环境」之间切换，分别一键部署或查看状态。打开状态页或点「刷新状态」只检查本机与客机，不访问公网。控制链接只供本人使用，请勿分享。

想先走一遍 VM 流程，可在「更多工具」中打开「模拟演练」。新标签页只使用虚构的 `sandbox-demo`，无需提供真实链接或密钥。选择 Clash Party、FlClash 或 Clash Verge 的示例节点，点「填入示例落地」。选择「首跳 VPS」时点「填入两跳示例」。点击「一键部署」，约 20 秒后即可体验全面检查、启停和重新选择首跳。

在演练顶栏切换「隧道断开」「出口不匹配」或「Firefox 异常」，再点「全面检查」查看差异。切回「正常运行」可重新检查。「重新开始」、刷新或关闭标签页都会清空演练。演练不会连接实际代理、创建 VM 或打开终端，演练结果不能用于判断真实环境。

### 首次使用

1. 选择「VM 环境」或「主机环境」。
2. 在 VM 里从「本机代理」选择具体首跳节点，支持 Clash Verge、Clash Party 和 FlClash。主机环境继续使用 Clash Verge。也可以切到「首跳 VPS」粘贴链接，双 VPS 仍需 Clash Verge。
3. 在「出口 VPS」粘贴落地节点的代理分享链接。页面会自动联网检测，核对公网 IP、地区和时区后点击「一键部署」。
4. 页面显示当前步骤。需要下载组件或更改网络时，按提示确认。
5. 部署完成后，点「在终端启动 Claude Code」。点「首次登录」查看如何用专用浏览器打开授权链接。

已有环境会直接显示状态。有多个 VM 时，先选择要打开的环境。

启动时会新开一个 macOS 终端窗口并联网核对出口，结果请看终端。首次使用可能需要允许控制“终端”。VM 需先开机。主机默认进入该环境的专用工作目录 `~/DevTools/workspaces/claude-<名称>`，仍拥有当前 Mac 用户的文件权限。想在已有项目中使用主机环境，或无法自动打开终端时，可点「复制命令」手动运行。

### 查看状态与联网检测

VM 部署时，页面按「准备环境、创建与联网、安装应用、完成验收」展示九项任务。已处理项数只表示步骤进度。中断后可从失败处查看原因，继续部署会重新预检。验收成功后回到当前 VM，验收时出口匹配不代表已有独立的公网 IP 样本。

VM 首页显示公网出口、Claude Code 启动入口和四项本地状态。网络连接、网络隔离、系统环境或 Claude Code 入口异常时，可在原处查看原因。停机时先启动 VM，再检查客机。命令可执行不代表已登录，登录后请在终端使用 `/status` 确认。

只想查看公网 IP、地区和时区时，使用出口区的检测按钮。需要排查整个 VM 时，点击「全面检查」并确认联网。页面依次检查启动与隔离条件、出口和 Firefox，显示当前进度与结果。出口没有通过时不会继续 Firefox 联网采样。启动 Claude Code 前仍会重新核验。

「联网检测出口」不会启动浏览器。主机通过专用代理向 ipify 核对固定 IPv4、检查 IPv6。IPv4 匹配后再经同一代理向 IPinfo 查询地区与时区。两家返回的 IP 不同时提示异常，不采用该地区或时区。主机出口时区不与 Mac 系统时区比较。

主机环境如需一起检查浏览器，展开「更多」，点「出口与浏览器检测」，再点「联网检测出口与 Chrome」。主机出口读数只保留在当前页面内存中，刷新网页后需重测。联网检测的服务方可看到连接来源。检测不调用模型，不启动已停止的 VM。

- **主机**　核对专用入口、变量过滤、目录、监听、TUN、IPv6 和 Chrome 策略。经专用代理访问 `api.ipify.org`、`api6.ipify.org`，并通过专用 Chrome 打开短时采样页，比较两端出口和 WebRTC 候选地址。无法核对 Chrome 的资料、启动参数或连接进程时不采信结果。HTTPS 域名连通性不能证明 DNS 没有泄漏。
- **VM**　复用客机隔离诊断和出口检查，访问 `ipinfo.io`，必要时访问 `1.1.1.1`，启用信誉检查时还会访问 `fuck-claude.vercel.app`。实例保留最近的出口样本。WebRTC 检查可使用临时 Firefox 会话。两种环境的 WebRTC 检查均尝试访问 `stun.l.google.com`，VM 还会尝试 Google 的备用主机 `stun1.l.google.com`。请在专用客机 Firefox 内核对配置目录、参数和实际出口。

VM 联网验收、自动出口检测和 Firefox 公网检测都要求 VM、启动与网络服务、防火墙、DNS、IPv6、时区、宿主代理、反向隧道及首跳检查通过。明确没有活动连接时可以继续采样，不能据此认定链路已通过实测。客机在下发 STUN 检测页和授权补测前分别检查隔离规则、接口与计数，无法核实时暂停该轮。

同一控制台内，Firefox 发现 IP 暴露、环境就绪检查确认出口不符、本机固定出口检测失败或联网验收发现冲突后，该环境之前的联网验收结果作废。其他标签页会向本机服务复核，浏览器不支持标签页通知时在切回页面或定时复核时更新。详情或验收发现必检项冲突后，原环境就绪结论作废，修复后请手动核验。

**如何看 VM Firefox 的 WebRTC 结果**

- **本次隔离生效**　联网检测时，Firefox 先预热 1.6 秒，再记录对照计数并开始最长 6 秒的 ICE 采集。若采集超时、未发现 IP 且没有报错，会核对同一客机 `tun0` 的 UDP 丢弃计数。只有实时规则与配置一致、对照期未见同型小包，且至少 8 个 48 字节小包分布在 4 个或更多短时段，符合成对重传、间隔逐渐延长的特征，才给出此结论。大包和混杂时段不作证据。计数由客机共享，不能确认具体哪个包来自 Firefox。ICE 超时不计算完整参考分。
- **自动补测**　联网检测时，只有首轮 WebRTC 协商成功、超时仍在采集、未见 IP 且没有报错，规则与计数持续正常，至少三个时段出现成对小包和重传迹象，但有混杂流量、证据不足时，才在同一诊断页重新建立连接，最多补测一次。补测另取对照和最长 6 秒的样本，两轮计数不相加。无流量、仅有大包、探测报错或规则漂移均不触发补测。报告的 `webrtc_attempts` 按顺序列出每轮结果和 UDP 判据。
- **完成，未见 IP 暴露**　ICE 正常结束，零候选或仅见 mDNS 名称。仅记为已采样，无法由此确认 STUN 可达或 UDP 已阻断。
- **无法确认**　超时且证据不足、采样异常、规则漂移或旧版结果。请核对隔离诊断后重新检测。
- **发现 IP 暴露**　即使超时或有丢弃记录，也优先报告内网或公网 IP 候选。报告不显示地址，候选可能来自代理，无法据此认定是宿主机地址。

**如何看主机结果**

- 代理配置、本机 IPv6 默认路由和专用代理实测分别展示。返回有效 IPv6 地址表示出口可达。明确拒绝隧道、建立后断开只算本次信号。证书错误、一般 TLS 失败、DNS 失败、超时或证据不足时，网页暂停浏览器采样。
- 主机详情和验收仅在你确认联网后做以下对照。若代理及其 DNS 均明确禁用 IPv6、本机无 IPv6 默认路由、固定 IPv4 出口匹配，且 IPv6 隧道建立后在收到服务端证书前握手中断，网页会经同一专用代理向 `api6.ipify.org:443` 请求两次隧道，再向 `api.ipify.org:443` 请求一次对照。三次均只发 CONNECT，不发 TLS 数据。只有前两次均无数据提前关闭且对照保持连接，才记录「本次未观察到 IPv6 出口」。这只描述本次目标，不能推断其他 IPv6 路径也被阻断。其余条件满足时可继续已授权的专用 Chrome 采样。独立入口和 VM 保留原有检查规则。
- Chrome 完成 ICE 采集但没有候选，或仅有 mDNS 名称时，页面显示「已采样」和具体观察。未观察到 IP 暴露不能证明 STUN 可达或 UDP 已阻断。地址暴露、采集超时、STUN 错误、初始化失败与协商失败会分别说明。
- **原装 NY** 只读。请先通过本人信任的原入口打开专用 Chrome，再在该环境的「出口与浏览器检测」页面点击「联网检测出口与 Chrome」。网页使用系统工具经专用监听核对出口，不执行原装脚本。网络检查达到采样条件且已有 Chrome 参数匹配时，将页面给出的一次性链接复制到该窗口的地址栏打开，约一分钟内有效，勿分享。普通浏览器、其他进程或超时回调不计入结果。原装命令的变量过滤需本人另行确认。

旧版受管入口可以继续运行。若「命令环境隔离」提示版本不一致，请先预览并确认入口更新，再做联网验收。专用命令过滤继承的 `OPENAI_*` 和 `NODE_OPTIONS`，依赖这些变量的工具请在各自的受信任配置内核对。

登录前后使用同一个入口。网页没有可靠的登录信息时显示「无法验证」，可在专用 Claude Code 中用 `/status` 查看账号和认证方式。联网检测报告最多保留三分钟，环境变化后需要重新检测。未测和无法验证的项目不计为通过。

### 更新、修复与卸载

- **控制台**　点右上角「更多工具 → 项目更新 → 检查新版本」才会访问 GitHub Releases。确认后再次核对清单，校验新包并切换入口，重新运行 `asvm` 生效。校验失败保留原版本。清单和压缩包来自同一 HTTPS 发行渠道，SHA-256 用于完整性核对，未提供独立签名。
- **环境**　在 VM 首页底部或主机环境的「更多」中点「维护」。先退出专用 Chrome 或停止 VM，再预览更新与修复或卸载。确认后重新核对归属和差异。未识别的旧环境保持原有运行方式。更改共享网络、客机应用或客机配置仍须走网页部署检查。
- **卸载保留数据**　卸载把托管入口移入对应状态目录的私有备份。主机移除命令及应用入口，保留账号、浏览器数据、配置和监听。若接管了系统链接，请先恢复默认处理器。VM 移除宿主控制脚本、状态面板和已停止的启动服务文件，保留磁盘、凭据、实例配置、进度与缓存。可再次点「维护 → 预览更新与修复」恢复入口。
- **配置与升级隔离**　正式安装的 VM 配置唯一来源为 `~/DevTools/state/asvm/envs/<实例名>/`，源码模式仍使用工作区 `envs/<实例名>/`。控制台通过受信任的运行目录发现已有实例，不自动迁移配置或改写旧实例。项目升级与环境更新分别确认。

## 在 VM 中使用 Clash Party 或 FlClash

1. 打开安装在「应用程序」或本人「应用程序」目录下的客户端，使用自带内核、规则模式和仅限本机的 mixed 或 HTTP 监听，关闭局域网访问。控制台自动选择检测到的单个新客户端，两款同时运行时请任选一个。选择 Clash Verge 可切回原流程。
2. 首次使用时，在客户端打开外部控制器，限制在 IPv4 回环地址并设置独立强密钥。FlClash 使用 `127.0.0.1:9090`，Clash Party 可选同一地址或 `127.0.0.1:9091`。在控制台「授权读取本机代理」中填入对应密钥。密钥只保存在本人专属的 `~/DevTools/state/asvm-clients/` 下，供该客户端关联的 VM 共用。更换密钥后重新授权。需要撤销时，关闭控制器或轮换密钥，相关 VM 将失去连接。
3. 选择具体首跳节点，填写落地**公网 IPv4 和 TCP 端口**。当前不接受落地域名、WireGuard 或 Hysteria2 落地。无需寻找订阅文件。控制台只读检查生效配置，不会改动这两款客户端的规则和代理组。
4. 如果缺少精确规则，检查共享影响后复制页面给出的单行配置，加到客户端生效配置的 `rules` 列表开头。它影响同一客户端访问该 IP 的所有连接，已有其他首跳时请先处理冲突。保存、重载后刷新节点并重新选择。已有合适规则时直接自动测量。
5. 首次测量需要直连 GitHub，下载并核对 [Mihomo v1.19.34 的 macOS arm64 文件](https://github.com/MetaCubeX/mihomo/releases/tag/v1.19.34) 的 SHA-256，用于离线校验和临时出口检测。检测工具仅能通过受核验的本机入口发起网络连接。运行 VM 时仍须保持所选客户端开启。

只接受能确认应用内核、监听进程、鉴权和实际链路的版本。控制台用 macOS 的连接表核对监听者和实际接收连接的进程，无需管理员权限。无法核对时停止，不会向未核实的进程发送密钥。运行中若失去绑定，隧道会停止，原 VM 磁盘保留。空闲表示当前没有可观察的连接。

**重启或重载后如何恢复**　先确认原客户端已启动、授权有效，然后在 VM 状态页手动恢复连接。若客户端重载或订阅更新改变了节点内部 ID，即使同名同出口也要在原 VM 首页或部署进度页点「重新选择首跳」。选中具体节点，重新填写落地，复测出口后点「预览网络维护」。核对实例名并确认维护后，控制台会复用原磁盘和只读挂载，更新隧道并重新验收。找不到原实例或挂载校验失败时不会新建替代 VM。

## 初始化 VM

在「VM 环境」初始化或继续上次部署。

1. **选首跳。** 打开本机客户端，选择具体节点。使用 Clash Verge 时沿用当前订阅。Clash Party 和 FlClash 的授权与规则见上一节。使用两台 VPS 时，切到「首跳 VPS」，填写机房或专线节点，再填写落地节点。两台都需要运行支持的代理服务，单独的 SSH 登录信息不能用作代理。两跳都支持粘贴分享链接、手填或导入单节点文件。
2. **填落地。** 粘贴单个节点链接、手动填写或导入 Mihomo 单节点 JSON / YAML。支持 Mixed（SOCKS5、HTTP/HTTPS）、VLESS（含 Reality / XTLS Vision）、Trojan、WireGuard、Hysteria2、SS 和 VMess。无协议的 `地址:端口:用户名:密码` 按 SOCKS5 处理。WireGuard 也可粘贴或导入含单个对端、IPv4 默认路由的 .conf。解析在本页完成。新 VM 使用名称 `sandbox`，默认不挂载 Mac 目录。
3. **确认出口。** 两跳填好后，页面自动联网检测。使用 Clash Verge 时，首跳 VPS 的域名通过本机解析并固定为公网 IPv4。临时 Mihomo 经所选首跳向 Google DoH 查询落地域名的公网 IPv4（数字地址跳过），再通过首跳和 VPS 请求 IPinfo，取得实际出口 IPv4 与时区。有定位数据时，页面显示国家和城市，并在地球上标记坐标。入口地址和出口 IP 可以不同。更换节点或修改连接信息会清除旧结果，填好后会重新检测。
4. **部署环境。** 点击「一键部署 VM 环境」时再次测量，查询失败、订阅节点变化、出口或时区不符时暂停。写入共享配置或调整已有 VM 连接前会提示影响。按提示重载 Clash 后继续，安装器会实测首跳、核对客机网络隔离、出口和时区，再安装 Firefox/noVNC 和 Claude Code。

刷新页面可继续查看同一次部署。遇到错误按步骤提示修正后继续部署，保留已创建的实例。验收通过后，当前页面自动进入该实例的本地状态页。点「在终端启动 Claude Code」或复制命令手动运行。以 `work` 为例，`~/DevTools/state/work-vm/ctl.sh claude` 会检查 VM 状态和出口，随后以客机普通用户 `reviewer` 启动 Claude Code。登录授权请用 `~/DevTools/state/work-vm/ctl.sh browser` 打开客机 Firefox。登录后用 `/status` 查看账号。[安装材料与启动说明](templates/guest/README.md#安装器创建的新实例)

新建 VM 无需安装或配对 Orca。旧 VM 请先停止并在「维护」中预览、确认更新控制脚本后再使用新命令。更新保留磁盘、已有服务、旧端口和账号数据，不自动卸载软件。读取就绪结果的脚本请使用 `ready --json` 的 `ready` 与 `blockers`，旧配对检查已移除。

双 VPS 不需要订阅节点。部署时仍需 Clash Verge 选中本地配置或订阅并启用规则模式。WireGuard 和 Hysteria2 落地需要支持 UDP 的首跳。宿主 Clash 通过当前配置的合并扩展保存双跳节点，并只在回环地址监听。客机仍通过现有反向 TCP 隧道访问该监听，防火墙不放开客机 UDP 直连。其他协议仍在客机连接落地节点。已有实例的目录和时区需与原设置一致。

宿主下载 Ubuntu 镜像、Mihomo 和 Lima 时，进度显示尝试次数和已接收大小。每项最多尝试 3 次，共用 15 分钟。连续 30 秒低于 1 KiB/s 时中止本次传输。同一 SHA-256 的材料可续传，服务器拒绝续传时从头下载。

新建 VM 保留 Liberation 字体，不再预装 Noto CJK，Firefox 可能无法显示部分中文。重新部署不会卸载已有字体，Firefox 地区参考分仍按实际检测到的字体计算。当前网页不提供离线材料或 AgentSpeed 采集组件的安装选项。

受管 VM 和主机只允许官方 **Claude Code 2.1.332**，高于或低于此版本都不能启动。受管入口禁用自动和手动更新。已有环境须先更新入口才能应用此规则，原装 NY 例外。

每次在线部署到达应用安装步骤时，客机通过已核验的出口获取 2.1.332 的发布清单，核验 GPG 签名、版本和固定的 Linux ARM64 文件 SHA-256。系统路径 `/usr/local/bin/claude` 已匹配时直接复用，版本不同时校验新文件后原子替换，包括手动升级过的普通文件。遇到链接、异常权限或校验失败时，安装停止并保留原件。仅启动 VM 或更新宿主控制脚本不会触发这一步。旧控制脚本请停机后在「维护」中更新。客机程序不合规时，可从「重新选择首跳」沿用原节点，重新填写落地，确认网络维护后重新部署。

Claude Code 在线下载时，部署进度会显示当前尝试次数和已接收字节数。连续 45 秒低于 1 KiB/s 时中止本次传输，每个包最多尝试 3 次，共用 20 分钟下载时限。中断后可继续部署。仅续传同一 SHA-256 的材料，服务器拒绝续传时从头下载。完整性校验通过后才安装。

## 在当前 Mac 上部署

从顶部打开「主机环境」。可直接查看原装 NY、本工具创建的独立环境和未完成的新部署。已有 NY 只读接入，不启动原装脚本，不复制凭据、浏览器或登录数据。主机隔离统一从网页部署。已有文件和运行入口不会自动迁移或删除。打开页面只做本机检查。如只需验证出口，点击「联网检测出口」。当前检查、上次部署和账号登录各自独立。

1. 在 Clash Verge 中选中本地配置或已授权的订阅，使用规则模式。使用订阅节点时请更新节点缓存。缺少应用时按页面提示逐项准备。
2. 和 VM 一样选择订阅节点或填写首跳 VPS，再填写落地 VPS，页面自动检测实际出口、所在地和时区。点击「一键部署主机环境」后，系统复核出口，为 `work` 分配专用监听、账号目录、浏览器数据、命令和应用。不会修改 Mac 系统时区。
3. 需要更新网络时，核对影响并点击「备份并添加连接」。安装器自动生成当前配置的合并扩展，包含专用双跳、回环监听和 Anthropic 防直连规则。专用应用经双跳连接，普通入口对清单内域名和 IP 的访问会被拒绝。已有自定义脚本无法安全核实时暂停。扩展和备份含连接凭据，不要分享。
4. 按提示重载配置，或写入前退出 Clash Verge、写入后重新打开。留在当前页可以直接重新检测，刷新后需重新提供未保存的节点。只有配置、实测双跳和出口通过才发布入口。不会自动换组或更改系统 PF、TUN、IPv6。
5. 在主机环境首页点「在终端启动 Claude Code」，按需登录。专用 Chrome 从启动台打开，使用英文及限制非代理 UDP 的 WebRTC 策略。如果程序参数不匹配，先退出该环境的 Chrome 再重试。

新装程序位于 `~/DevTools/cli/claude-code/2.1.332/bin/claude`。部署会优先检查此路径和原 DevTools 安装目录，再检查 PATH 和 `~/.local/bin/claude`。只复用摘要匹配的程序，不覆盖已有文件。显式设置 `CLAUDE_BIN` 时只检查该程序，不合规请修正路径。缺少合规程序时选择「继续部署」。已有合规程序但入口过旧时，在「维护」中更新入口。

新环境仍沿用当前 macOS 用户的文件权限。以 `work` 为例，专属入口在 `~/DevTools/tools/claude-env-kit/hosts/work/bin/claude-work`，同目录的 `claude-env status --no-network` 仅核对本机设置，`claude-env status` 还会检查出口。启动会核对专用监听、组绑定、域名与 IPv4/IPv6 拒绝规则及优先级、实际出口，版本或帮助查询不访问公网。TUN 与 IPv6 配置作为状态检查单独展示。

系统只允许一个默认 `claude-cli://` 入口。需要时，从「更多」点击「设为默认入口」，核对前后应用并另行确认。网页登记并回读默认处理器，普通网页不受影响。专用链接经该环境的命令交给 Claude Code，识别到支持的终端启动请求后，使用 macOS 终端重新进入同一环境。不支持的地址或命令将被拒绝。要撤回，请选「恢复上一个处理器」并确认。若系统提示权限，请本人处理，再刷新核对。

### 主机环境的缓存与备份（可选）

从右上角「更多工具」打开「缓存与备份」。只做本机扫描，任何资料变更都要先预览。两种部署都无需先清理 Mac。

1. 在「本机检查」查看应用、已知目录、旧 Claude Code 和 Desktop 痕迹、第三方工具及常用 shell 启动文件。启动终端一栏只反映最近一次运行 `asvm` 时传入的变量类别。启动文件只做静态匹配，不会执行，动态导入、登录项、IDE 和项目设置请另行核对。
2. 先退出相关程序。在「历史缓存」预览单项或全部缓存，或在「重置专用浏览器」预览指定环境的影响，确认后才会备份、处理并复查。历史目录只允许移动 `~/.claude/stats-cache.json` 和 `~/.claude/cache/changelog.md`。重置会备份并重新初始化专用 Chrome 资料，可能需要重设浏览器偏好、扩展和登录。专用命令目录为空或仅含上述缓存时一并重建，有其他内容则保留原目录，仅移动已知缓存。
3. 在「备份与恢复」中预览恢复并确认。若操作中断，重新扫描后先恢复中断项。备份保存在 `~/DevTools/state/claude-env-kit/backups/`，可能包含完整的浏览器资料，请勿上传或分享。若原位置已有新资料或归属发生变化，自动恢复会停止。保留两份资料，按备份时间在 Finder 核对，勿用旧资料覆盖新数据。

移动资料不会注销账号。请在原应用中核对和退出旧账号，重新打开后再确认。系统钥匙串只由本人核对。项目、Skills、MCP、自定义配置、第三方工具和系统登录项不做自动清理。

## 仓库与本地边界

本仓库只跟踪通用源码、模板与脱敏示例；个人实例配置、密钥与运行态一律留在本地，绝不入库。

- **纳入 Git 跟踪**：
  - `host/`：宿主机控制面脚本（`ctl.sh`、`proxy-tunnel.sh`、`open-claude-browser.sh`）与状态面板/诊断组件（`status-panel.py`、`status-panel.html`、`guest-firefox-audit.py`），脚本强制读取部署目录的 `env.sh`，缺失即 fail-closed；
  - `dashboard/` 包含管理控制台和独立面板共用的 React 源码、样式、本地资源与构建脚本。两个入口共用 `host/status-panel.html`，随页面离线加载 [Liquid Glass](https://github.com/bilalgursen/liquid-glass) 控件和引擎。`main.tsx` 在首次渲染前调用 `setGlassTempo("quick")`，让支持调速的组件默认使用 Quick。组件选用见 [DESIGN.md](DESIGN.md#components)，来源与许可见 `dashboard/assets/NOTICE`。玻璃背景只采样本地 CSS 网格，选择透镜只读取选项标签和图标，地球使用本地地图。表单和诊断数据不参与背景采样。WebGL2 不可用时保留常规控件和地图。
  - `vmsetup/` 包含 VM 部署引擎、发行更新与完整控制台的本机 HTTP 服务。
  - `templates/`：macOS LaunchAgent 模板（`launchd/`：`vm`、`proxy-tunnel`、`agentspeed-key`）、控制台受管实例模板（`lima/managed.yaml.tmpl`）、旧版手工实例模板（`lima/sandbox.yaml.tmpl`）、`asvm` 快捷命令模板（`asvm.sh.tmpl`），以及客机非敏感脚本与 systemd/sshd 单元参考（`guest/`）；
  - `envs/example/`：脱敏后的示例实例配置（`env.sh` 与 `example-sandbox.yaml`）；
  - `bin/`、`scripts/`、`tests/`：部署与漂移检查脚本（`bin/deploy.sh`）、客机只读拉取脚本（`bin/sync-guest.sh`）、按需使用的宿主机受保护路径基线快照脚本（`scripts/host-snapshot.py`，不向实例目录复制），以及防回归与密钥防泄漏自检（`tests/test_suite.py`）。
- **留在本地（绝不入库）**：
  - **个人配置与验收台账**（仓库 `.gitignore` 忽略）：真实实例配置 `envs/<env>/`（仅跟踪 `envs/example/`）与 `docs/*-verification.md`；
  - **密钥与代理凭据**：SSH 私钥、代理凭据、Claude OAuth 凭据、客机 `/etc/mihomo/config.yaml`、VPS `sing-box` 配置与 Clash Verge 订阅配置；
  - **实例运行态**（留在 `STATE_DIR` 或客机磁盘）：`.tunnel-enabled`、`.vm-lifecycle.lock`、`.browser.lock`、`.dashboard-egress-manual`、`.dashboard-egress-last.json`、`baseline.json` 与浏览器会话目录；旧版遗留的调度状态文件与 `schedule.log` 亦不入库（其中旧版 `schedule` LaunchAgent 以及部署脚本列举的 `.schedule-plist.sha256`、`.schedule-override`、`.schedule.lock`、`.drain-notified-date` 和 `.schedule-override.tmp.<数字>` 会在 `--diff` 时报告、`--dry-run` 时预告并在正式部署时自动清理，`schedule.log` 及其他同前缀文件不在清理清单内）；
  - **大体积二进制与磁盘镜像**：`mihomo-*.gz`、`diffdisk`、`basedisk`。

## 维护参考与旧版运行入口

下列内部命令供旧环境、脚本和维护人员使用，均指向实例 `env.sh` 中配置的 `STATE_DIR`。先在当前终端指定目标实例目录（以示例环境为例）：

```sh
STATE_DIR="$HOME/DevTools/state/example-sandbox-vm"
```

按用途选择单条命令执行：

| 命令 | 作用与网络影响 |
| --- | --- |
| `"$STATE_DIR/ctl.sh" status` | 检查宿主机与客机内部状态，不探测公网（VM 未运行时返回非零） |
| `"$STATE_DIR/ctl.sh" status --egress` | 从客机探测公网出口，并从所选宿主代理的本机控制接口校验首跳规则与活跃链路 |
| `"$STATE_DIR/ctl.sh" claude` | 在已启动的 VM 内运行 Claude Code，启动前联网核验出口 |
| `"$STATE_DIR/ctl.sh" ready [--json]` | 检查 Claude Code 环境。宿主与客机预检通过后，每次都从客机校验公网出口 IP 和时区 |
| `"$STATE_DIR/ctl.sh" dashboard` | 打开本机状态面板（退出命令即关闭服务；VM 运行中且未关闭自动检测时，经控制链接打开默认自动检测一次出口） |
| `"$STATE_DIR/ctl.sh" vm-start` | 启动 VM 并建立反向隧道 |
| `"$STATE_DIR/ctl.sh" vm-stop` | 先切断反向隧道，再停止 VM |
| `"$STATE_DIR/ctl.sh" browser` | 先从客机校验公网出口，再启动或打开客机原生 Firefox / noVNC 会话 |
| `"$STATE_DIR/ctl.sh" browser-stop` | 关闭客机 Firefox 会话 |

旧版单实例快捷命令由 `ASVM_COMMAND_PATH` 指定，保留原有调用方式。新控制台不会创建单实例快捷命令。内部部署脚本遇到内容不同的同名入口会拒绝覆盖。

### 环境就绪检查

脚本可直接执行 `"$STATE_DIR/ctl.sh" ready --json`。JSON 输出是一条脱敏记录，包含版本、UTC 检查时间、`ready`、`blockers`、`checks`、`egress` 和 `unverified`。省略 `--json` 时输出简短摘要。

| 退出码 | 含义 |
| --- | --- |
| `0` | 19 项检查均无阻断，VM 生命周期在检查期间未变，且本次公网出口 IP 与时区均匹配。本机代理没有活跃连接时，连接链路项记为 `not_run`，允许继续 |
| `1` | 检查发现阻断项或无法验证，见 `blockers` |
| `64` | 参数无效，用法输出到 stderr |

宿主预检失败会跳过客机 SSH 和公网探测。宿主预检通过后，通过一次 SSH 采集客机必检项，跳过 Firefox 状态和字体检查。客机必检通过且生命周期锁空闲、版本未变时，每次向 `ipinfo.io` 发起出口采样，结束后再次核对生命周期。采样不查询信誉源、不走备用地址，也不读写面板出口历史。

`claude_binary` 依次在 `/usr/local/bin` 和客机用户的 `~/.local/bin` 中查找首个可执行的普通文件，校验它是否匹配官方 2.1.332 的 SHA-256。启动时再次校验并执行同一已打开的文件。命令不运行 Claude、不读取或探查其凭据和配置、不请求 Claude 或 Anthropic。Claude 登录态、额度或限流及防火墙故障演练列在 `unverified` 中。

## 状态面板

打开「VM 环境」即可查看状态和诊断结果。也可以通过 `"$STATE_DIR/ctl.sh" dashboard` 单独打开该实例的面板。独立面板只监听 `127.0.0.1`，退出命令即关闭该面板。独立面板使用部署目录里的版本，更新仓库源码不会改写已有实例。

独立面板并列展示「VPS 公网出口」与「Firefox 环境检测」，下方按组折叠本机与客机检查。点击异常提示或单项可查看实测、预期与来源。下表中的独立 Firefox 操作适用于这个入口。

- **本机控制模式**下，通过带控制凭证的启动链接进入控制台或独立面板。控制台 VM 首页的本地刷新不访问公网。打开运行中实例的独立面板时，默认在首跳、隧道、网络服务、防火墙、DNS、IPv6 和时区检查通过后，从客机检测一次公网出口，可通过「打开时自动检测」按实例关闭。支持直接启停 VM、写入出口历史，以及在 Firefox 未启动时临时拉起会话完成检测。停机需要二次确认，先切断反向隧道再停止 VM。
- **只读模式**（「源码预览 · 只读」或「只读视图 · 缺少控制凭证」）：禁止启停 VM、不自动探测公网、不写入偏好或出口历史，也不临时拉起 Firefox；仍可查看上次保存的出口样本、手动点击检测出口，或检测已打开的 Firefox 会话。

### 操作与联网边界

| 操作 | 前提 | 公网请求 |
| --- | --- | --- |
| 「刷新状态」与 `ctl.sh status` | 任意模式 | 无（仅查宿主机、Lima 与客机内部） |
| 打开独立面板时自动检测出口（默认开启） | 「本机控制」模式、VM 运行中、网络隔离检查通过且未关闭「打开时自动检测」 | 从客机请求 `ipinfo.io`；失败且非 SSH 失败或客机超时时，以 `1.1.1.1` 复核 HTTPS；可按配置查询信誉源 |
| 「检测出口」/「重新检测出口」 | VM 运行中 | 同上。隔离未确认时，手动检测可能暴露当前出口，结果仅供诊断 |
| 「运行 Firefox 检测」 | VM 运行中且网络隔离检查通过，只读模式需已有 Firefox 会话 | 向 Google 的 `stun.l.google.com` 和 `stun1.l.google.com` 探测 WebRTC，服务方可看到来源。若需临时启动 Firefox，会先经 `ipinfo.io` 校验出口 |
| 「仅检查浏览器配置」（位于「检测明细」内） | VM 运行中，只读模式或隔离未确认时仅检查已打开的会话 | Firefox 已打开时无公网请求。若需临时启动 Firefox，会先经 `ipinfo.io` 校验出口 |

### 诊断项说明

- **VPS 公网出口**：深色卡片对齐展示实测与预期 IP；「出口明细」提供地区、归属（ASN / Org）与三方时区校验。超过 5 分钟的结果标为「待复测」；重新打开面板会先回显上次保存的样本。控制台详情或验收检测到出口与预期不符时，原环境就绪结果立即作废，恢复后须重新核验。
- **IP 纯净度（可选）**：在实例 `env.sh` 设置 `DASHBOARD_IP_REPUTATION_SOURCE="fuckclaude"` 并部署后，仅在状态面板出口检测取得出口 IP 时向 FuckClaude 公开接口查询一次（`ctl.sh status`、`ctl.sh status --egress` 与 Firefox 启动前出口校验均不触发）。原站所见 IP 与本次采样一致且返回有效评分时，「出口明细」显示综合评分（满分 100，越高代表信誉越好）、等级（部分来源不可用时注明「部分来源」），以及 `proxycheck.io` 与 `AbuseIPDB` 状态；未返回评分时显示具体原因（如上游未配置、降级或数据不足）。`ipwho.is` 状态单独列在「原站地理与归属数据」下。
- **Firefox 环境检测**：报告区显示覆盖项数；完整采样（含公网 STUN）后显示第三方参考分（仅供环境自查），部分采样或仅检查浏览器配置时不计算完整参考分。临时启动的 Firefox 会话在检测完成后自动关闭。

## 开发与发行

开发者可在仓库运行 `./setup web`，前台服务需保留终端。`./setup vm` 已退役。测试前端运行 `node dashboard/check.mjs`、`node dashboard/build.mjs` 和 `node dashboard/build.mjs --check`。执行 `python3 tests/test_suite.py`、`bash native/tests/test_all.sh` 和 `python3 -B -m unittest discover -s tests -p 'test_*.py'`。如需运行可选离线校验，设置 `ASVM_TEST_MIHOMO` 为本机已有的可执行文件。

在干净、已验收的源码上执行 `python3 -I -B scripts/build-release.py 1.0.0 /tmp/asvm-1.0.0`（版本号与未占用的仓库外目录按实际替换）。检查 `vmsetup/release.py` 中的白名单及生成的清单。发行时将 `install.sh`、`release.json`、`asvm-macos-arm64.zip` 一起附在同一版本的 GitHub Release（如 `v1.0.0`），核对下载和校验后再设为最新。升级端只接受更高的三段数字版本和当前认可的文件清单。白名单变化时须先设计升级兼容路径。

## 旧版实例的源码维护与验收

以仓库示例 `envs/example/` 为参考，区分以下配置标识：

- `<env>`：`envs/` 下的配置目录名，传给 `deploy.sh` 与 `sync-guest.sh`（示例中为 `example`）；
- `<ENV_NAME>` 与 `<LIMA_INSTANCE>`：定义在 `envs/<env>/env.sh` 中，分别决定 LaunchAgent 标签、`templates/guest/<ENV_NAME>/` 目录，以及同目录 Lima 配置文件名 `envs/<env>/<LIMA_INSTANCE>.yaml`（示例中均为 `example-sandbox`）；
- `<STATE_DIR>` 与 `<LIMA_HOME>`：分别对应 `env.sh` 中的宿主机部署与运行态目录（示例为 `~/DevTools/state/example-sandbox-vm`）以及 Lima 实例根目录（示例为 `~/.lima`）。

### 手工创建旧版实例

1. 复制 `envs/example/env.sh` 为本地 `envs/<env>/env.sh`，分配不冲突的回环端口（`SSH_LOCAL_PORT`、`VM_TUNNEL_PORT`、`BROWSER_VNC_PORT`）及目标出口 IP / 时区。若修改了 `BROWSER_VNC_PORT` 等端口（如示例中为 `16081`，参考脚本 `templates/guest/claude-review/claude-browser-session.sh` 中写死为 `16080`），须同步调整客机侧会话脚本与对应服务的监听和检查端口。
2. 基于 `templates/lima/sandbox.yaml.tmpl` 或 `envs/example/example-sandbox.yaml` 生成本地 `envs/<env>/<LIMA_INSTANCE>.yaml`，并通过 `limactl validate` 校验。
3. 用 `limactl create` 创建实例（如需先预铺宿主机脚本与 LaunchAgent，可先执行 `./bin/deploy.sh --init <env>`）。实例就绪后按下方步骤正式部署并确认 `--diff` 零漂移，再执行 `<STATE_DIR>/ctl.sh vm-start` 启动 VM，最后运行 `<STATE_DIR>/ctl.sh status` 核验运行态。

### 自检与部署

按步骤在仓库根目录执行（先设置目标环境名与 `STATE_DIR`）：

```sh
ENV="example"
STATE_DIR="$HOME/DevTools/state/example-sandbox-vm"
```

1. 运行仓库自检（语法、YAML、plist 不变量、停机故障边界、Clash 首跳 mock、密钥防泄漏）：

```sh
python3 tests/test_suite.py
```

2. 部署前核对文件差异、权限、遗留/孤儿 LaunchAgent 及实例磁盘上的 Lima 配置漂移：

```sh
./bin/deploy.sh --diff "$ENV"
```

3. 演练部署（仅预览变更，不写入目标文件）：

```sh
./bin/deploy.sh --dry-run "$ENV"
```

4. 正式部署到 `STATE_DIR` 与 `~/Library/LaunchAgents/`：

```sh
./bin/deploy.sh "$ENV"
```

5. 部署后确认零漂移：

```sh
./bin/deploy.sh --diff "$ENV"
```

6. 在 VM 运行态核验实例状态（新建实例须先用 `"$STATE_DIR/ctl.sh" vm-start` 启动 VM）：

```sh
"$STATE_DIR/ctl.sh" status
```

`bin/deploy.sh` 会将本地 `envs/<env>/<LIMA_INSTANCE>.yaml` 经 `limactl template copy --embed-all` 展开后，与实例磁盘上的 `<LIMA_HOME>/<LIMA_INSTANCE>/lima.yaml`（默认如 `~/.lima/<LIMA_INSTANCE>/lima.yaml`，VM 停机态同样可比对）原文比对。正式部署发现漂移时会打印提示，但仅 `--diff` 会以非零退出码表示存在漂移。

## 已有 VM 更新与重建

以下步骤仅适用于旧版手工实例。AgentSpeed 账号和授权文件仅在恢复原有采集配置时需要。

- **修改 Lima 配置（挂载、端口等）**：更新本地 `envs/<env>/<LIMA_INSTANCE>.yaml` 后，在 VM 停机态通过 `limactl edit` 同步到 `<LIMA_HOME>/<LIMA_INSTANCE>/lima.yaml`（或重建实例），再用 `./bin/deploy.sh --diff <env>` 确认零漂移。
- **修改 `nftables` 防火墙规则**：`envs/<env>/<LIMA_INSTANCE>.yaml` 的 boot provision 在检测到 `/etc/nftables.conf` 已有 `claude_egress` 表时会跳过重写，防止覆盖运行中规则。更新已有 VM 的防火墙规则须在 VM 运行态手工修改客机 `/etc/nftables.conf`，执行 `sudo nft -c -f /etc/nftables.conf && sudo nft -f /etc/nftables.conf`，并用 `<STATE_DIR>/ctl.sh status` 核验内核与配置一致。
- **从零重建或恢复实例**：基于 `envs/<env>/<LIMA_INSTANCE>.yaml` 执行 `limactl create` / `start` 后，补齐客机侧非敏感单元（参考 `templates/guest/`、`mihomo.service`、无 sudo 账号 `reviewer` / `agentspeed`、目录权限，以及与 `env.sh` 匹配的 `BROWSER_VNC_PORT` 监听和检查端口）及带外凭据（`/etc/mihomo/config.yaml`、`authorized_keys_agentspeed`、Claude OAuth 登录），最后执行 `./bin/deploy.sh <env>` 挂载宿主机控制面。

## 源码维护与客机同步

源码工作区预览状态面板（复用已部署实例配置，保持只读）：

```sh
STATE_DIR="$HOME/DevTools/state/example-sandbox-vm"
/usr/bin/python3 -I host/status-panel.py "$STATE_DIR"
```

修改 `dashboard/` 下的 React 源码或样式后，在仓库根目录自检、构建并校验 `host/status-panel.html`。控制台使用 TypeScript、React Router、CSS Modules 和 Lucide。`dashboard/liquid-glass/` 保存使用 shadcn CLI 引入的组件源码，交互由 UI SDK 提供。`utilities.css` 仅扫描该组件目录生成 Tailwind 工具类，页面基础样式仍由控制台维护。以下命令使用 Node.js 24 和 npm。构建脚本在临时目录安装锁定依赖，执行类型检查，再通过 Vite 将图像、脚本与样式打包到同一个文件。

```sh
node dashboard/check.mjs
node dashboard/build.mjs && node dashboard/build.mjs --check
```

仅对已配置旧版 AgentSpeed 的手工实例，在 VM 运行时拉取浏览器脚本和 4 个采集相关文件，共 5 个文件（对客机只读、停机时不唤醒 VM；经临时目录脱敏扫描通过后，会覆盖工作树 `templates/guest/<ENV_NAME>/` 下的同名文件）：

```sh
ENV="example"
./bin/sync-guest.sh "$ENV"
```
