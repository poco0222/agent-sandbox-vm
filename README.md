# agent-sandbox-vm

macOS Apple Silicon 隔离 AI Agent 沙箱环境（Lima VZ + `nftables` fail-closed + 两跳出口 + 客机原生 Firefox/noVNC + Orca 远端配对 + AgentSpeed 只读采集）的通用控制面与基础设施模板仓库。

## 架构边界：通用源码与示例入库，个人实例配置、运行态与密钥留在本地

- **本仓库管理（Git 跟踪）**：
  - `host/`：宿主机控制面脚本（`ctl.sh`、`proxy-tunnel.sh`、`open-claude-browser.sh`），强制读取部署目录的 `env.sh`（缺失则 fail-closed）；
  - `templates/launchd/`：3 个 macOS LaunchAgent 模板（`vm`、`proxy-tunnel`、`agentspeed-key`）；
  - `templates/lima/`：新增隔离实例用的参数化 Lima VZ 模板；
  - `templates/guest/`：客机非敏感脚本与 systemd/sshd 单元参考资产（由 `bin/sync-guest.sh` 在 VM 运行态拉取并经过临时区脱敏检查）；
  - `envs/example/`：脱敏后的示例拓扑配置（`env.sh` + `example-sandbox.yaml`）；
  - `bin/deploy.sh`：将仓库源码与渲染后的 LaunchAgent 校验并部署到 `~/DevTools/state/<env>` 与 `~/Library/LaunchAgents/`，并在 `--diff` 时校验文件权限位、孤儿/遗留 LaunchAgent 清理态以及与真实 `~/.lima/<inst>/lima.yaml`（经 `limactl template copy --embed-all` 展开）的一致性；
  - `scripts/host-snapshot.py`：按需使用的宿主机受保护路径基线快照脚本，不向实例目录复制；
  - `tests/test_suite.py`：语法、YAML、LaunchAgent 不变量、停机故障断隧道替身、Clash 首跳离线 mock 及密钥防泄漏自检。
- **绝不入库（留在本地 `.gitignore` 忽略路径、`~/DevTools/state/<env>/` 或客机磁盘）**：
  - 真实个人实例配置（`envs/<your-env>/`，默认通过 `.gitignore` 忽略，仅跟踪 `envs/example/`）与个人验收台账（`docs/*-verification.md`）；
  - SSH 私钥、代理凭据、Claude OAuth 凭据、客机 `/etc/mihomo/config.yaml` 与 VPS `sing-box` 配置、Clash Verge 订阅配置；
  - 运行态标志、锁与历史日志（现役 `.tunnel-enabled`、`.browser.lock`、`baseline.json`、浏览器会话目录，以及历史遗留 `.schedule-*`、`schedule.log`）；
  - 大体积二进制缓存与 VM 磁盘镜像（`mihomo-*.gz`、`orca-server-*.tar.gz`、`diffdisk`、`basedisk`）。

## 常用操作

```sh
# 1. 运行仓库自检（语法、YAML、plist 不变量、停机故障边界、Clash 首跳 mock、防密钥泄漏）
python3 tests/test_suite.py

# 2. 检查本地实例配置与已部署文件、权限、遗留 LaunchAgent 及真实 ~/.lima/<inst>/lima.yaml 漂移
./bin/deploy.sh --diff <env>

# 3. 演练或正式部署到 ~/DevTools/state/<env>-vm 与 ~/Library/LaunchAgents/
./bin/deploy.sh --dry-run <env>
./bin/deploy.sh <env>

# 4. 日常控制（以 STATE_DIR=~/DevTools/state/<env>-vm 为例）
~/DevTools/state/<env>-vm/ctl.sh status
~/DevTools/state/<env>-vm/ctl.sh status --egress
~/DevTools/state/<env>-vm/ctl.sh dashboard
~/DevTools/state/<env>-vm/ctl.sh vm-start
~/DevTools/state/<env>-vm/ctl.sh vm-stop

# 5. 在 VM 运行态拉取客机侧非敏感脚本（停机时不唤醒 VM）
./bin/sync-guest.sh <env>
```

`dashboard` 会打开本机状态面板（退出启动命令即可关闭面板服务）：

- **受控启停与预览边界**：从已部署目录通过 `ctl.sh dashboard` 或 `asvm --dashboard` 启动并经由启动链接打开时，可在面板内直接启动或停止 VM（停止前需二次确认，且沿用先切断反向隧道再停机的顺序）；在源码工作区直接启动的预览面板保持只读。
- **VPS 出口**。通过 Dashboard 启动链接打开时，若 VM 正在运行，默认从客机自动检测一次。先向 ipinfo.io 查询出口 IP 和时区，查询失败时再用独立的 HTTPS 目标 `1.1.1.1` 复核连通性。深色出口卡对齐显示实测与预期 IP；出口明细可查看地区、归属和三方时区。五分钟前的结果标为待复测；重新打开会先展示该实例上次的结果。「打开时自动检测」可按实例关闭，也可点击「重新检测出口」手动复测。
- **IP 纯净度**。在实例的 `env.sh` 设置 `DASHBOARD_IP_REPUTATION_SOURCE="fuckclaude"` 并部署后，每次面板检测取得出口 IP 时，客机会向 FuckClaude 的公开接口查询一次。原站所见 IP 与本次采样一致时，「出口明细」展示可用信誉数据的综合评分、等级，以及 proxycheck.io 和 AbuseIPDB 各自的返回状态。满分 100，越高代表信誉越好。ipwho.is 的状态单独列在地理与归属数据下。普通状态刷新和 Firefox 启动检查均不触发该查询。
- **本地状态刷新**。点击「刷新状态」只查询宿主机与 VM。只读预览、停止的 VM 和命令行 `ctl.sh status` 都不会自动探测公网。
- **Firefox 环境检测**。VM 运行时，首屏的「运行 Firefox 检测」会检查浏览器环境，并向 Google STUN 探测 WebRTC。若只想查看语言、时区等配置，可直接打开「检测明细」，点击「仅检查浏览器配置」。如果 Firefox 没开，控制面板会先校验公网出口，再临时启动 Firefox，检测完成后自动关闭。只读预览需要已打开的 Firefox 会话。

首屏优先展示公网出口和 Firefox。Firefox 报告区显示本次覆盖项数，完整采样后显示参考分。下方的 23 项检查按三组折叠，点击异常提示或单个检查可查看实测、预期和来源。

面板的 React 源码与样式在 `dashboard/`。修改后在仓库根目录运行 `node dashboard/build.mjs`，再用 `node dashboard/build.mjs --check` 核对生成物。构建使用 Node.js、npm 和锁定的依赖。部署沿用 `host/status-panel.html`，图像、脚本和样式均已嵌入，运行面板只需现有 Python 服务。

要安装 `asvm` 快捷命令，在本地 `env.sh` 设置 `ASVM_COMMAND_PATH`，填写 `PATH` 内的绝对路径，例如 `"$HOME/DevTools/containers/agent-sandbox-vm/bin/asvm"`。部署时会安装命令并绑定该实例，`--diff` 会核对内容和权限。多个实例应使用不同的安装目录。

```sh
asvm --start
asvm --stop
asvm --status
asvm --dashboard
asvm --egress
asvm --help
```

在源码工作区预览时，可直接复用已部署的环境配置。

```sh
/usr/bin/python3 -I host/status-panel.py ~/DevTools/state/<env>-vm
```

## 已有 VM 更新规则与重建/恢复要点

- **修改 Lima 配置（挂载、端口等）**：更新本地 `envs/<name>/<instance>.yaml` 后，需在 VM 停机态通过 `limactl edit` 同步到 `~/.lima/<instance>/lima.yaml`（或重建实例），再用 `./bin/deploy.sh --diff <name>` 确认与真实 `lima.yaml` 零漂移。
- **修改 `nftables` 防火墙规则**：`envs/<name>/<instance>.yaml` 的 boot provision 在检测到 `/etc/nftables.conf` 已有 `claude_egress` 表时会跳过重写，防止覆盖运行中规则。若需更新已有 VM 的防火墙规则，需在 VM 运行态手工更新客机 `/etc/nftables.conf`，执行 `sudo nft -c -f /etc/nftables.conf && sudo nft -f /etc/nftables.conf`，并用 `ctl.sh status` 核验内核与文件一致。
- **从零重建/恢复实例前置条件**：基于 `envs/<name>/<instance>.yaml` 执行 `limactl create` / `start` 后，需补齐客机侧非敏感单元（参考 `templates/guest/`、`mihomo.service`、无 sudo 账号 `reviewer`/`agentspeed` 与目录权限）以及带外凭据（`/etc/mihomo/config.yaml`、`authorized_keys_agentspeed`、Orca 配对与 Claude OAuth 登录），最后执行 `./bin/deploy.sh <name>` 挂载宿主机控制面。

## 新建隔离环境

1. 复制 `envs/example/env.sh` 为本地 `envs/<new-env>/env.sh`（默认被 `.gitignore` 忽略），分配不冲突的回环端口（`SSH_LOCAL_PORT`、`ORCA_PORT`、`VM_TUNNEL_PORT`、`BROWSER_VNC_PORT`）及目标出口 IP / 时区；
2. 基于 `templates/lima/sandbox.yaml.tmpl` 或 `envs/example/example-sandbox.yaml` 生成本地 `envs/<new-env>/<instance>.yaml` 并通过 `limactl validate`；
3. 先用 `limactl create` 创建实例（或先用 `./bin/deploy.sh --init <new-env>` 预铺宿主机脚本与 plist），实例就绪后再执行 `./bin/deploy.sh <new-env>` 并确认 `--diff` 零漂移，随后用 `<state_dir>/ctl.sh vm-start` 启动。
