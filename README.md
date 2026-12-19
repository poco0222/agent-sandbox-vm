![ASVM · Agent Sandbox VM — Claude Code on Apple Silicon](docs/assets/asvm.svg)

<p align="center">
  <a href="#快速开始"><strong>快速开始</strong></a>　·
  <a href="#选择运行环境">选环境</a>　·
  <a href="#使用手册">使用手册</a>　·
  <a href="https://github.com/poco0222/agent-sandbox-vm/releases/latest">下载最新版 ↗</a>
</p>

# 在 Mac 上一键部署 Claude 环境

**这是我目前在用的 Claude 环境。** 从注册、登录到日常写代码，我希望 Claude 网页版和 Claude Code 都走同一个出口 IP，尽量减少网络环境变化带来的风控风险。选好节点后，ASVM 会为浏览器和命令行配好代理，并在启动 Claude Code 前核对出口 IP。

![ASVM 控制台的 VM 模拟演练，展示公网出口、Claude Code 启动入口和全面检查结果](docs/assets/vm-console.png)

## 两个 Claude Pro 账号的使用情况

**2026 年 12 月 18 日更新**　我在同一台 Mac 上用两个独立的主机环境，分别登录 NY 和 Work。每个账号都有自己的 Chrome 用户目录、Claude Code 会话和固定出口。我通过 Orca 使用 Claude Code 写代码，只用命令行版，没装过 Claude Desktop。

下面是 Orca 和 Claude Code 的本地记录，时间均为洛杉矶时间。两个账号的周额度在不同日期重置。

| 账号 | 首次记录到 Claude Code 请求 | 用满的五小时窗口（累计） | 12 月 18 日周额度已用 | 下次周额度重置 |
| --- | --- | ---: | --- | --- |
| NY | 12 月 10 日 04:53 | 6 次 | **100%**（10:12） | 12 月 22 日 09:00 |
| Work | 12 月 16 日 23:12 | 2 次 | **21%**（17:40） | 12 月 25 日 05:00 |

- **NY**　12 月 15 日上午重置前，最后一次周额度读数是 87%。重置后，16 日晚已用 62%，17 日晚已用 81%，18 日上午用满了这一周的额度。
- **Work**　12 月 18 日 04:50 周额度已用 29%，05:02 回到 0%。表中的 21% 是当天重置后用掉的额度。这个账号在 17 日 23:22 和 18 日 12:36 两次用满五小时窗口。

### 注册和开通 Pro 的经历

**Work**　12 月 16 日，我用 ASVM 新建了一个主机环境，从注册 Claude 账号到在终端登录并使用 Claude Code，全程都在这个环境里完成。这次我没有先“养号”，注册后就**直接从 Free 升级到 Pro**，全程没有遇到身份认证（KYC）。

![ASVM 主机环境部署完成后的控制台，显示 Claude Code 终端入口和本机检查结果](docs/assets/host-console.png)

**NY**　这个账号用的是家宽落地节点，出口 IP 来自住宅宽带。我用 Gmail 注册 Claude 时，一次就通过了，没遇到手机号验证或 KYC。在网页版正常聊了两天后，我用一张**美国虚拟信用卡**在网页上开通了 Claude Pro，付款时也没遇到 KYC。

这些是我的个人经历，其他账号的验证、付款要求和用量可能不同。

<details>
<summary>展开查看 NY 在 12 月 10 日至 16 日的 Claude Pro 用量记录和每日估算</summary>

这段时间我用 Opus 5.5 写代码，截至 12 月 16 日 18:26，用满了 4 个五小时窗口。按洛杉矶时间统计。12 月 15 日上午 9 点左右周额度重置，所以当天分两行列出。

| 日期 | 估算消耗（占一周额度） | Claude Code 和 Orca 的本地记录 |
| --- | ---: | --- |
| 12 月 10 日 | 10.8% | 04:53 开始有模型请求记录 |
| 12 月 11 日 | 4.1% | 缺少额度读数 |
| 12 月 12 日 | 7.0% | 缺少额度读数 |
| 12 月 13 日 | 29.6% | 缺少额度读数 |
| 12 月 14 日 | 31.0% | 18:26 触及五小时上限，21:19 周额度已用 74% |
| 12 月 15 日重置前 | 4.6% | 01:27 触及五小时上限，01:42 周额度已用 87% |
| 12 月 15 日重置后 | 25.3% | 15:53 周额度已用 0%，18:47 触及五小时上限，23:55 周额度已用 25% |
| 12 月 16 日截至 18:26 | 17.7% | 00:37 触及五小时上限，05:55 周额度已用 37%，18:26 已用 43% |

**怎么算的？** 假设 12 月 10 日开始时周额度已用 0%，期间没有其他客户端消耗额度。以本地周额度读数划分时段，在每段内分别计算各天的缓存写入、缓存读取和输出 Token 占比，取三项占比的平均值来分摊该段的额度增量。例如，15 日 23:55 到 16 日 00:31，周额度已用比例从 25% 升到 26%。按这段时间的 Token 记录估算，15 日占其中约 0.3 个百分点，16 日占约 0.7 个百分点。

每日消耗是个人估算，Claude 未提供这些每日百分比。各行独立四舍五入，合计可能与读数略有差异。

</details>

## 快速开始

### 安装控制台

在 **Apple Silicon Mac** 上用普通用户登录。若还没装 Apple Command Line Tools，先运行 `xcode-select --install`，等安装完成。

打开终端，粘贴并运行下面整段命令。无需克隆仓库，也不用安装 Node.js 或 Homebrew。

```sh
(
  set -eu
  f="$(mktemp)"
  trap 'rm -f "$f"' EXIT
  /usr/bin/curl -q -fsSL --proto '=https' --proto-redir '=https' \
    https://github.com/poco0222/agent-sandbox-vm/releases/latest/download/install.sh -o "$f"
  /bin/sh "$f"
) && export PATH="$HOME/DevTools/tools/asvm/bin:$PATH"
```

脚本会从 GitHub 下载并校验发行包，按需更新 `~/.zprofile`，然后打开本机控制台。控制台链接含操作凭证，请勿分享。

**先试试演练**　打开「更多工具 → VM 模拟演练」，选一个示例节点，点「填入示例落地」，再点「一键部署」。演练不访问公网，也不会创建虚拟机。

### 选择运行环境

正式部署时，在控制台顶部选择「主机环境」或「VM 环境」。

<picture>
  <source media="(max-width: 640px)" srcset="docs/assets/architecture-mobile.svg">
  <img src="docs/assets/architecture.svg" alt="ASVM 本机控制台管理主机环境和虚拟机。主机使用专用 Chrome 和独立账号目录，沿用当前用户权限。Lima 虚拟机使用 Ubuntu 和 Firefox，默认不挂载 Mac 目录。">
</picture>

- **[主机环境](docs/host.md)** 直接使用 Mac 上的项目和工具，沿用当前用户的文件权限。可接入 Clash Verge 已有的专用代理，也可新建代理连接。
- **[虚拟机（VM）](docs/vm.md)** 在独立的 Linux 系统里工作，默认不挂载 Mac 目录。支持 Clash Verge、Clash Party 和 FlClash。

### 确认出口并部署

如果用两个节点接力（双跳），**首跳**负责中转，**落地节点**决定网站看到的 IP。填好两个节点后，虚拟机会自动联网检测，主机环境需要点「联网检测出口」。

核对 IP、地区和时区后，按提示一键部署。如果需要重载共享代理，其他连接可能短暂中断。

[完整部署步骤](docs/start.md#第一次真实部署) · [主机网络图](docs/host.md#网络请求怎么走) · [虚拟机网络图](docs/vm.md#网络请求怎么走)

## 日常使用

- **打开控制台**　随时在终端运行 `asvm`。只想看状态，用 `asvm status`，不会启动虚拟机或访问公网。
- **启动 Claude Code**　选好环境，点「在终端启动 Claude Code」。使用虚拟机时，先开机。
- **首次登录**　按「首次登录」提示，用专用 Chrome 或虚拟机里的 Firefox 打开授权链接。回到 Claude Code，输入 `/status` 核对账号。

## 使用手册

| 从这里开始 | 遇到问题时 |
| --- | --- |
| [首次使用与模拟演练](docs/start.md) | [如何读懂出口和浏览器检测结果](docs/checks.md) |
| [主机部署与已有代理接入](docs/host.md) | [更新、修复、备份与卸载](docs/maintenance.md) |
| [新建和切换多台 VM](docs/vm.md) | [旧版实例维护与恢复](docs/legacy.md) |

[开发与发行](docs/development.md) · [设计说明](DESIGN.md) · [版本记录](https://github.com/poco0222/agent-sandbox-vm/releases) · [MIT 许可](LICENSE)
