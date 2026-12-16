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

> **我的使用经历**
>
> 我用的是**家宽落地节点**，出口 IP 来自住宅宽带。用 Gmail 注册 Claude 时，一次就通过了，没遇到手机号验证或身份认证（KYC）。在网页版正常聊了两天后，我用一张**美国虚拟信用卡**在网页上开通了 Claude Pro，付款时也没遇到 KYC。
>
> 现在我在 Mac 上通过 Orca 使用 Claude Code，只用命令行版（CLI），没装过 Claude Desktop。截至 2026 年 12 月 15 日，我已经两次用满了 5 小时额度，本周额度也用掉了 90%。这些是我的个人经历，其他账号的验证和付款要求可能不同。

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
