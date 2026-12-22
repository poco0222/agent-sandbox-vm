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

## 两个 Claude 账号的使用情况

**2026 年 12 月 22 日更新**　12 月 21 日，NY 的 Claude Code 已从 2.1.341 升级到 2.1.354，模型也从 Opus 5.5 切换到了 Opus 5.6。

| 环境 | 订阅 | Claude Code 版本 | 当前模型 |
| --- | --- | --- | --- |
| NY | Max | 2.1.354 | Opus 5.6 |
| Work | Pro | 2.1.332 | Opus 5.5 |

我在同一台 Mac 上用两个独立的主机环境，分别登录 NY 和 Work。每个账号都有自己的 Chrome 用户目录、Claude Code 会话和固定出口。我通过 Orca 使用 Claude Code 写代码，只用命令行版，没装过 Claude Desktop。

### 每日用量

下表按洛杉矶日期列出 Orca 当天最后一次记录的周额度已用比例，括号内是采样时间。五小时限额同时参考 Claude Code 的限额提示。

| 日期 | NY 周额度已用 | Work 周额度已用 | 当天用满五小时额度的时间 |
| --- | --- | --- | --- |
| 12 月 14 日 | 74%（21:19） | 尚未使用 | NY 18:26 |
| 12 月 15 日 | 重置前 87%（01:42），重置后 25%（23:55） | 尚未使用 | NY 01:27、18:47 |
| 12 月 16 日 | 62%（23:07） | 1%（23:14） | NY 00:37、23:10 |
| 12 月 17 日 | 81%（23:57） | 18%（23:02） | NY 19:00，Work 23:22 |
| 12 月 18 日 | **100%**（10:12） | 重置前 29%（04:50），重置后 28%（23:45） | Work 12:36 |
| 12 月 19 日 | 无采样 | 44%（07:06） | 无记录 |
| 12 月 20 日 | Max 8%（23:42） | Pro 58%（16:03） | Work 05:37 |
| 12 月 21 日 | Max 17%（22:43） | 无采样 | 无记录 |
| 12 月 22 日 | Max **19%**（00:51） | 无采样 | 无记录 |

- **NY**　12 月 10 日 04:53 开始使用 Claude Code，累计用满 6 个五小时窗口。18 日用满 Pro 周额度后，20 日 01:39 仍收到周限额提示。20 日升级到 Max 后，17:23 读数为 0%。21 日切换到 Opus 5.6 前，04:47 的周额度读数为 12%，当晚 22:43 升至 17%。22 日 00:56，五小时额度已用 24%。下次周额度重置时间为 12 月 22 日 09:00。
- **Work**　12 月 16 日 23:12 开始使用 Claude Code，累计用满 3 个五小时窗口。18 日 05:02 周额度归零，随后三天的最后读数依次为 28%、44% 和 58%。下次周额度重置时间为 12 月 25 日 05:00。

NY 在 12 月 10 日至 13 日缺少周额度读数。按本地 Token 记录估算，这四天每天消耗的 Pro 周额度分别约为 10.8%、4.1%、7.0% 和 29.6%。

### 注册和开通 Pro 的经历

**Work**　12 月 16 日，我用 ASVM 新建了一个主机环境，从注册 Claude 账号到在终端登录并使用 Claude Code，全程都在这个环境里完成。这次我没有先“养号”，注册后就**直接从 Free 升级到 Pro**，全程没有遇到身份认证（KYC）。

![ASVM 主机环境部署完成后的控制台，显示 Claude Code 终端入口和本机检查结果](docs/assets/host-console.png)

**NY**　这个账号用的是家宽落地节点，出口 IP 来自住宅宽带。我用 Gmail 注册 Claude 时，一次就通过了，没遇到手机号验证或 KYC。在网页版正常聊了两天后，我用一张**美国虚拟信用卡**在网页上开通了 Claude Pro，付款时也没遇到 KYC。12 月 20 日从 Pro 升级到 Max 时，同样没有遇到 KYC。

这些是我的个人经历，其他账号的验证、付款要求和用量可能不同。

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
