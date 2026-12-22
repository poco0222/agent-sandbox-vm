[← 返回 ASVM 首页](../README.md)

# 旧版实例与脚本维护

面向已有手工实例的维护者。首次使用请从[快速开始](../README.md#快速开始)开始。以下命令从仓库根目录运行。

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

## 客机同步

仅对已配置旧版 AgentSpeed 的手工实例，在 VM 运行时拉取浏览器脚本和 4 个采集相关文件，共 5 个文件（对客机只读、停机时不唤醒 VM；经临时目录脱敏扫描通过后，会覆盖工作树 `templates/guest/<ENV_NAME>/` 下的同名文件）：

```sh
ENV="example"
./bin/sync-guest.sh "$ENV"
```
