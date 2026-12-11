# agent-sandbox-vm

macOS Apple Silicon 隔离 AI Agent 沙箱环境的通用控制面与基础设施模板仓库。每个隔离实例运行在独立的 Lima VZ 虚拟机内，组合 `nftables` fail-closed 防火墙、两跳公网出口、客机原生 Firefox / noVNC、Orca 远端配对与 AgentSpeed 只读采集。

## 在当前 Mac 上部署

本机模式提供专用 Chrome 和 Claude Code 两个入口，沿用当前 macOS 用户的文件权限。已有 Claude-env-kit 的用户可选中原来的私有配置，继续使用同一个 Chrome 数据目录。先预览，再按需部署。

```sh
./setup local --dry-run
./setup local
```

预览不下载依赖、不请求公网、不启动应用，也不写入配置。正式部署优先复用现有依赖。确有缺失时，交互界面会列出下载来源和安装位置，并在下载前询问。Chrome 和 Clash Verge 的首次应用安装由用户在 macOS 安装窗口确认。命令行依赖优先复用已有 `claude`，新装路径为 `~/DevTools/cli/claude-code/bin/claude`。[Chrome 官方下载说明](https://support.google.com/chrome/a/answer/12818048) · [Clash Verge Rev 发布页](https://github.com/clash-verge-rev/clash-verge-rev/releases) · [Claude Code 安装说明](https://code.claude.com/docs/en/setup)

- **已有配置。** 使用默认的 `~/.config/claude-env-kit/config.env`，也可通过 `CLAUDE_ENV_CONFIG` 指定旧配置的绝对路径。配置应由当前用户所有，权限设为 `0600`。安装器不复制浏览器数据或账号凭据。已有专用浏览器目录按配置中的 `CHROME_DATA_DIR` 复用。
- **首次配置。** 准备好授权使用的 Clash 订阅及预期出口 IPv4。按终端提示输入本机 HTTP 或 mixed 监听端口、预期出口，或根据[配置示例](native/config.example.env)准备仓库外的私有配置。正式部署会通过该监听访问 ipify 验证出口，检查通过后再发布启动入口。
- **已有监听可直接复用。** 缺少专用监听时，可以选择当前订阅里已有的代理组。安装器先给出变更预览，离线校验候选配置，在你确认维护时间后才备份和写入。按提示手动重新加载订阅，或在需要修改订阅索引时退出再打开 Clash Verge。运行中的 VM 与本机应用都可能受这次重载影响，忙时直接暂停即可。原监听已存在但出口不匹配时，安装器停止，不自动换组。本机入口沿用 Mac 现有的 PF 防火墙与 IPv6 设置。
- **部署结果。** 图形入口默认是 `~/Applications/Claude Chrome.app`。在项目目录调用 `"$HOME/DevTools/tools/claude-env-kit/bin/claude-env" cc` 可启动 Claude Code。安装本身不启动 Claude、清理 Cookie、操作钥匙串或退出正在使用的 Chrome。账号登录由本人在应用内完成。

### 核对本机语言与专用环境

已有本机私有配置时，在仓库根目录直接运行：

```sh
./setup local doctor --environment
```

报告列出 macOS 首选语言和地区、当前接收 `claude-cli://` 的应用及 Bundle ID、专用 Chrome 启动参数和各配置文件保存的语言偏好，以及匹配的 Claude Code 进程启动时的 `LANG`、`LC_ALL`。检查全程离线，无需启动应用或部署。安装本仓版本后也可运行 `"$HOME/DevTools/tools/claude-env-kit/bin/claude-env" doctor --environment`。

默认按 `CHROME_DATA_DIR` 查 Chrome，按 `CLAUDE_CONFIG_DIR`（缺省为 `~/.claude`）和本项目的专用 HTTPS 代理匹配 Claude Code。要查另一套环境，可加 `--chrome-dir` 和 `--claude-dir`，各自传入目录的绝对路径。显式指定 `--claude-dir` 时按该目录匹配，并显示进程是否设置了 HTTPS 代理。

核对某个终端启动的 Claude Code 时，保持该进程运行，再从另一终端执行检查。未发现匹配进程会标为 `NOT-RUN`。要核对 Chrome 实际发出的 `Accept-Language`，请在该专用 Chrome 的开发者工具 Network 中查看实际请求的 Request Headers。

## 仓库与本地边界

本仓库只跟踪通用源码、模板与脱敏示例；个人实例配置、密钥与运行态一律留在本地，绝不入库。

- **纳入 Git 跟踪**：
  - `host/`：宿主机控制面脚本（`ctl.sh`、`proxy-tunnel.sh`、`open-claude-browser.sh`）与状态面板/诊断组件（`status-panel.py`、`status-panel.html`、`guest-firefox-audit.py`），脚本强制读取部署目录的 `env.sh`，缺失即 fail-closed；
  - `dashboard/`：状态面板的 React 源码、样式、本地资源与构建脚本（`build.mjs`），构建产物输出到 `host/status-panel.html`；
  - `templates/`：macOS LaunchAgent 模板（`launchd/`：`vm`、`proxy-tunnel`、`agentspeed-key`）、新增实例的 Lima VZ 模板（`lima/sandbox.yaml.tmpl`）、`asvm` 快捷命令模板（`asvm.sh.tmpl`），以及客机非敏感脚本与 systemd/sshd 单元参考（`guest/`）；
  - `envs/example/`：脱敏后的示例实例配置（`env.sh` 与 `example-sandbox.yaml`）；
  - `bin/`、`scripts/`、`tests/`：部署与漂移检查脚本（`bin/deploy.sh`）、客机只读拉取脚本（`bin/sync-guest.sh`）、按需使用的宿主机受保护路径基线快照脚本（`scripts/host-snapshot.py`，不向实例目录复制），以及防回归与密钥防泄漏自检（`tests/test_suite.py`）。
- **留在本地（绝不入库）**：
  - **个人配置与验收台账**（仓库 `.gitignore` 忽略）：真实实例配置 `envs/<env>/`（仅跟踪 `envs/example/`）与 `docs/*-verification.md`；
  - **密钥与代理凭据**：SSH 私钥、代理凭据、Claude OAuth 凭据、客机 `/etc/mihomo/config.yaml`、VPS `sing-box` 配置与 Clash Verge 订阅配置；
  - **实例运行态**（留在 `STATE_DIR` 或客机磁盘）：`.tunnel-enabled`、`.vm-lifecycle.lock`、`.browser.lock`、`.dashboard-egress-manual`、`.dashboard-egress-last.json`、`baseline.json` 与浏览器会话目录；旧版遗留的调度状态文件与 `schedule.log` 亦不入库（其中旧版 `schedule` LaunchAgent 以及部署脚本列举的 `.schedule-plist.sha256`、`.schedule-override`、`.schedule.lock`、`.drain-notified-date` 和 `.schedule-override.tmp.<数字>` 会在 `--diff` 时报告、`--dry-run` 时预告并在正式部署时自动清理，`schedule.log` 及其他同前缀文件不在清理清单内）；
  - **大体积二进制与磁盘镜像**：`mihomo-*.gz`、`orca-server-*.tar.gz`、`diffdisk`、`basedisk`。

## 日常操作

日常命令均指向实例 `env.sh` 中配置的 `STATE_DIR`。先在当前终端指定目标实例目录（以示例环境为例）：

```sh
STATE_DIR="$HOME/DevTools/state/example-sandbox-vm"
```

按用途选择单条命令执行：

| 命令 | 作用与网络影响 |
| --- | --- |
| `"$STATE_DIR/ctl.sh" status` | 检查宿主机与客机内部状态，不探测公网（VM 未运行时返回非零） |
| `"$STATE_DIR/ctl.sh" status --egress` | 从客机探测公网出口，并从宿主 Clash 控制接口（Unix socket）校验首跳规则与活跃链路 |
| `"$STATE_DIR/ctl.sh" ready [--json]` | 检查 Orca 派单环境。宿主与客机预检通过后，每次都从客机校验公网出口 IP 和时区 |
| `"$STATE_DIR/ctl.sh" dashboard` | 打开本机状态面板（退出命令即关闭服务；VM 运行中且未关闭自动检测时，经控制链接打开默认自动检测一次出口） |
| `"$STATE_DIR/ctl.sh" vm-start` | 启动 VM 并建立反向隧道 |
| `"$STATE_DIR/ctl.sh" vm-stop` | 先切断反向隧道，再停止 VM |
| `"$STATE_DIR/ctl.sh" browser` | 先从客机校验公网出口，再启动或打开客机原生 Firefox / noVNC 会话 |
| `"$STATE_DIR/ctl.sh" browser-stop` | 关闭客机 Firefox 会话 |

### 可选：`asvm` 快捷命令

在本地 `envs/<env>/env.sh` 中设置 `ASVM_COMMAND_PATH`，指向 `PATH` 内以 `/asvm` 结尾的绝对路径（须为非符号链接的普通文件或尚不存在的路径），例如：

```sh
ASVM_COMMAND_PATH="$HOME/DevTools/containers/agent-sandbox-vm/bin/asvm"
```

部署时会自动生成并绑定当前实例，`--diff` 会同步核对内容与权限；多个实例应安装到不同目录。

| 命令 | 对应操作 |
| --- | --- |
| `asvm --status` | 等同 `ctl.sh status`（不探测公网） |
| `asvm --egress` | 等同 `ctl.sh status --egress` |
| `asvm --ready [--json]` | 等同 `ctl.sh ready [--json]` |
| `asvm --dashboard` | 等同 `ctl.sh dashboard` |
| `asvm --start` | 等同 `ctl.sh vm-start` |
| `asvm --stop` | 等同 `ctl.sh vm-stop` |
| `asvm --help` | 显示可用参数 |

### Orca 派单前检查

Orca 编排脚本可执行 `asvm --ready --json`，或直接执行 `"$STATE_DIR/ctl.sh" ready --json`。JSON 输出是一条脱敏记录，包含版本、UTC 检查时间、`ready`、`blockers`、`checks`、`egress` 和 `unverified`。省略 `--json` 时输出简短摘要。

| 退出码 | 含义 |
| --- | --- |
| `0` | 22 项检查均无阻断，VM 生命周期在检查期间未变，且本次公网出口 IP 与时区均匹配。Clash 没有活跃连接时，连接链路项记为 `not_run`，允许继续 |
| `1` | 检查发现阻断项或无法验证，见 `blockers` |
| `64` | 参数无效，用法输出到 stderr |

宿主预检失败会跳过客机 SSH 和公网探测。宿主预检通过后，通过一次 SSH 采集客机必检项，跳过 Firefox 状态和字体检查。客机必检通过且生命周期锁空闲、版本未变时，每次向 `ipinfo.io` 发起出口采样，结束后再次核对生命周期。采样不查询信誉源、不走备用地址，也不读写面板出口历史。

`claude_binary` 按 Orca 服务的 `PATH` 验证客机用户能否执行解析到的普通文件。命令不运行 Claude、不读取或探查其凭据和配置、不请求 Claude 或 Anthropic。Claude 登录态、额度或限流、真实派单及防火墙故障演练列在 `unverified` 中。

## 状态面板

通过 `"$STATE_DIR/ctl.sh" dashboard` 或 `asvm --dashboard` 启动本机状态面板（仅监听 `127.0.0.1`，退出命令即关闭服务）。首屏并列展示「VPS 公网出口」与「Firefox 环境检测」，下方按三组折叠 23 项本机与客机检查（21 项必检 + 2 项观察），点击异常提示或单项可查看实测、预期与来源。

- **本机控制模式**：从已部署目录启动并经带控制凭证的启动链接打开。VM 运行时默认自动从客机检测一次公网出口（可通过「打开时自动检测」按实例关闭）；支持直接启停 VM（停止前需二次确认，沿用先切断反向隧道再停机）、写入出口历史，以及在 Firefox 未启动时临时拉起会话完成检测。
- **只读模式**（「源码预览 · 只读」或「只读视图 · 缺少控制凭证」）：禁止启停 VM、不自动探测公网、不写入偏好或出口历史，也不临时拉起 Firefox；仍可查看上次保存的出口样本、手动点击检测出口，或检测已打开的 Firefox 会话。

### 操作与联网边界

| 操作 | 前提 | 公网请求 |
| --- | --- | --- |
| 「刷新状态」与 `ctl.sh status` | 任意模式 | 无（仅查宿主机、Lima 与客机内部） |
| 打开面板时自动检测出口（默认开启） | 「本机控制」模式、VM 运行中且未关闭「打开时自动检测」 | 从客机请求 `ipinfo.io`；失败且非 SSH 失败或客机超时时，以 `1.1.1.1` 复核 HTTPS；可按配置查询信誉源 |
| 「检测出口」/「重新检测出口」 | VM 运行中 | 同上 |
| 「运行 Firefox 检测」 | VM 运行中；只读模式需已有 Firefox 会话 | 向 Google STUN 探测 WebRTC；若需临时启动 Firefox，会先经 `ipinfo.io` 校验出口 |
| 「仅检查浏览器配置」（位于「检测明细」内） | 同上 | Firefox 已打开时无公网请求；若需临时启动 Firefox，会先经 `ipinfo.io` 校验出口 |

### 诊断项说明

- **VPS 公网出口**：深色卡片对齐展示实测与预期 IP；「出口明细」提供地区、归属（ASN / Org）与三方时区校验。超过 5 分钟的结果标为「待复测」；重新打开面板会先回显上次保存的样本。
- **IP 纯净度（可选）**：在实例 `env.sh` 设置 `DASHBOARD_IP_REPUTATION_SOURCE="fuckclaude"` 并部署后，仅在状态面板出口检测取得出口 IP 时向 FuckClaude 公开接口查询一次（`ctl.sh status`、`ctl.sh status --egress` 与 Firefox 启动前出口校验均不触发）。原站所见 IP 与本次采样一致且返回有效评分时，「出口明细」显示综合评分（满分 100，越高代表信誉越好）、等级（部分来源不可用时注明「部分来源」），以及 `proxycheck.io` 与 `AbuseIPDB` 状态；未返回评分时显示具体原因（如上游未配置、降级或数据不足）。`ipwho.is` 状态单独列在「原站地理与归属数据」下。
- **Firefox 环境检测**：报告区显示覆盖项数；完整采样（含公网 STUN）后显示第三方参考分（仅供环境自查），部分采样或仅检查浏览器配置时不计算完整参考分。临时启动的 Firefox 会话在检测完成后自动关闭。

## 新建、部署与验收

以仓库示例 `envs/example/` 为参考，区分以下配置标识：

- `<env>`：`envs/` 下的配置目录名，传给 `deploy.sh` 与 `sync-guest.sh`（示例中为 `example`）；
- `<ENV_NAME>` 与 `<LIMA_INSTANCE>`：定义在 `envs/<env>/env.sh` 中，分别决定 LaunchAgent 标签、`templates/guest/<ENV_NAME>/` 目录，以及同目录 Lima 配置文件名 `envs/<env>/<LIMA_INSTANCE>.yaml`（示例中均为 `example-sandbox`）；
- `<STATE_DIR>` 与 `<LIMA_HOME>`：分别对应 `env.sh` 中的宿主机部署与运行态目录（示例为 `~/DevTools/state/example-sandbox-vm`）以及 Lima 实例根目录（示例为 `~/.lima`）。

### 新建隔离环境

1. 复制 `envs/example/env.sh` 为本地 `envs/<env>/env.sh`，分配不冲突的回环端口（`SSH_LOCAL_PORT`、`ORCA_PORT`、`VM_TUNNEL_PORT`、`BROWSER_VNC_PORT`）及目标出口 IP / 时区。若修改了 `BROWSER_VNC_PORT` 等端口（如示例中为 `16081`，参考脚本 `templates/guest/claude-review/claude-browser-session.sh` 中写死为 `16080`），须同步调整客机侧会话脚本与对应服务的监听和检查端口。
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

- **修改 Lima 配置（挂载、端口等）**：更新本地 `envs/<env>/<LIMA_INSTANCE>.yaml` 后，在 VM 停机态通过 `limactl edit` 同步到 `<LIMA_HOME>/<LIMA_INSTANCE>/lima.yaml`（或重建实例），再用 `./bin/deploy.sh --diff <env>` 确认零漂移。
- **修改 `nftables` 防火墙规则**：`envs/<env>/<LIMA_INSTANCE>.yaml` 的 boot provision 在检测到 `/etc/nftables.conf` 已有 `claude_egress` 表时会跳过重写，防止覆盖运行中规则。更新已有 VM 的防火墙规则须在 VM 运行态手工修改客机 `/etc/nftables.conf`，执行 `sudo nft -c -f /etc/nftables.conf && sudo nft -f /etc/nftables.conf`，并用 `<STATE_DIR>/ctl.sh status` 核验内核与配置一致。
- **从零重建或恢复实例**：基于 `envs/<env>/<LIMA_INSTANCE>.yaml` 执行 `limactl create` / `start` 后，补齐客机侧非敏感单元（参考 `templates/guest/`、`mihomo.service`、无 sudo 账号 `reviewer` / `agentspeed`、目录权限，以及与 `env.sh` 匹配的 `BROWSER_VNC_PORT` 监听和检查端口）及带外凭据（`/etc/mihomo/config.yaml`、`authorized_keys_agentspeed`、Orca 配对与 Claude OAuth 登录），最后执行 `./bin/deploy.sh <env>` 挂载宿主机控制面。

## 源码维护与客机同步

源码工作区预览状态面板（复用已部署实例配置，保持只读）：

```sh
STATE_DIR="$HOME/DevTools/state/example-sandbox-vm"
/usr/bin/python3 -I host/status-panel.py "$STATE_DIR"
```

修改 `dashboard/` 下的 React 源码或样式后，在仓库根目录重新构建并校验 `host/status-panel.html`（使用 Node.js、npm 与锁定依赖；图像、脚本与样式均内联打包，运行时仅需系统 Python）：

```sh
node dashboard/build.mjs && node dashboard/build.mjs --check
```

在 VM 运行态拉取客机侧 6 个非敏感脚本与 systemd/sshd 单元（对客机只读、停机时不唤醒 VM；经临时目录脱敏扫描通过后，会覆盖工作树 `templates/guest/<ENV_NAME>/` 下的同名文件）：

```sh
ENV="example"
./bin/sync-guest.sh "$ENV"
```
