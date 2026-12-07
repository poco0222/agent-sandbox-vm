# agent-sandbox-vm

macOS Apple Silicon 隔离 AI Agent 沙箱环境（Lima VZ + `nftables` fail-closed + 两跳出口 + 客机原生 Firefox/noVNC + Orca 远端配对 + AgentSpeed 只读采集 + 目标时区电平触发整机启停）的通用控制面与基础设施模板仓库。

## 架构边界：通用源码与示例入库，个人实例配置、运行态与密钥留在本地

- **本仓库管理（Git 跟踪）**：
  - `host/`：宿主机控制面脚本（`ctl.sh`、`proxy-tunnel.sh`、`open-claude-browser.sh`），强制读取部署目录的 `env.sh`（缺失则 fail-closed）；
  - `templates/launchd/`：4 个 macOS LaunchAgent 模板（`vm`、`proxy-tunnel`、`schedule`、`agentspeed-key`）；
  - `templates/lima/`：新增隔离实例用的参数化 Lima VZ 模板；
  - `templates/guest/`：客机非敏感脚本与 systemd/sshd 单元参考资产（由 `bin/sync-guest.sh` 在开机窗拉取并经过临时区脱敏检查）；
  - `envs/example/`：脱敏后的示例拓扑配置（`env.sh` + `example-sandbox.yaml`）；
  - `bin/deploy.sh`：将仓库源码与渲染后的 LaunchAgent 校验并部署到 `~/DevTools/state/<env>` 与 `~/Library/LaunchAgents/`，并在 `--diff` 时校验文件权限位、LaunchAgent 加载态以及与真实 `~/.lima/<inst>/lima.yaml`（经 `limactl template copy --embed-all` 展开）的一致性；
  - `scripts/host-snapshot.py`：按需使用的宿主机受保护路径基线快照脚本，不向实例目录复制；
  - `tests/test_suite.py`：语法、YAML、LaunchAgent 不变量、跨夏令时/禁派窗/停机故障断隧道替身、Clash 首跳离线 mock 及密钥防泄漏自检。
- **绝不入库（留在本地 `.gitignore` 忽略路径、`~/DevTools/state/<env>/` 或客机磁盘）**：
  - 真实个人实例配置（`envs/<your-env>/`，默认通过 `.gitignore` 忽略，仅跟踪 `envs/example/`）与个人验收台账（`docs/*-verification.md`）；
  - SSH 私钥、代理凭据、Claude OAuth 凭据、客机 `/etc/mihomo/config.yaml` 与 VPS `sing-box` 配置、Clash Verge 订阅配置；
  - 运行态标志、锁与日志（`.tunnel-enabled`、`.schedule-override`、`.schedule.lock`、`.browser.lock`、`schedule.log`、`baseline.json`、浏览器会话目录）；
  - 大体积二进制缓存与 VM 磁盘镜像（`mihomo-*.gz`、`orca-server-*.tar.gz`、`diffdisk`、`basedisk`）。

## 常用操作

```sh
# 1. 运行仓库自检（语法、YAML、plist 不变量、时区/故障边界、Clash 首跳 mock、防密钥泄漏）
python3 tests/test_suite.py

# 2. 检查本地实例配置与已部署文件、权限、LaunchAgent 加载态及真实 ~/.lima/<inst>/lima.yaml 漂移
./bin/deploy.sh --diff <env>

# 3. 演练或正式部署到 ~/DevTools/state/<env>-vm 与 ~/Library/LaunchAgents/
./bin/deploy.sh --dry-run <env>
./bin/deploy.sh <env>

# 4. 日常控制（以 STATE_DIR=~/DevTools/state/<env>-vm 为例）
~/DevTools/state/<env>-vm/ctl.sh schedule-status
~/DevTools/state/<env>-vm/ctl.sh status
~/DevTools/state/<env>-vm/ctl.sh override 2h
~/DevTools/state/<env>-vm/ctl.sh override-clear

# 5. 在 VM 开机窗内拉取客机侧非敏感脚本（停机时不唤醒 VM）
./bin/sync-guest.sh <env>
```

## 已有 VM 更新规则与重建/恢复要点

- **修改 Lima 配置（挂载、端口等）**：更新本地 `envs/<name>/<instance>.yaml` 后，需在 VM 停机态通过 `limactl edit` 同步到 `~/.lima/<instance>/lima.yaml`（或重建实例），再用 `./bin/deploy.sh --diff <name>` 确认与真实 `lima.yaml` 零漂移。
- **修改 `nftables` 防火墙规则**：`envs/<name>/<instance>.yaml` 的 boot provision 在检测到 `/etc/nftables.conf` 已有 `claude_egress` 表时会跳过重写，防止覆盖运行中规则。若需更新已有 VM 的防火墙规则，需在开机窗手工更新客机 `/etc/nftables.conf`，执行 `sudo nft -c -f /etc/nftables.conf && sudo nft -f /etc/nftables.conf`，并用 `ctl.sh status` 核验内核与文件一致。
- **从零重建/恢复实例前置条件**：基于 `envs/<name>/<instance>.yaml` 执行 `limactl create` / `start` 后，需补齐客机侧非敏感单元（参考 `templates/guest/`、`mihomo.service`、无 sudo 账号 `reviewer`/`agentspeed` 与目录权限）以及带外凭据（`/etc/mihomo/config.yaml`、`authorized_keys_agentspeed`、Orca 配对与 Claude OAuth 登录），最后执行 `./bin/deploy.sh <name>` 挂载宿主机控制面与定时守护。

## 新建隔离环境

1. 复制 `envs/example/env.sh` 为本地 `envs/<new-env>/env.sh`（默认被 `.gitignore` 忽略），分配不冲突的回环端口（`SSH_LOCAL_PORT`、`ORCA_PORT`、`VM_TUNNEL_PORT`、`BROWSER_VNC_PORT`）及目标出口 IP / 时区 / 禁派窗；
2. 基于 `templates/lima/sandbox.yaml.tmpl` 或 `envs/example/example-sandbox.yaml` 生成本地 `envs/<new-env>/<instance>.yaml` 并通过 `limactl validate`；
3. 先用 `limactl create` 创建实例（或先用 `./bin/deploy.sh --init <new-env>` 仅预铺宿主机脚本与 plist，不加载尚未建好实例的 `schedule` 守护），实例就绪后再执行 `./bin/deploy.sh <new-env>` 启用定时守护并确认 `--diff` 零漂移。
