![ASVM · Agent Sandbox VM — Claude Code on Apple Silicon](docs/assets/asvm.svg)

<p align="center">
  <a href="#快速开始"><strong>快速开始</strong></a>　·
  <a href="#日常使用">日常使用</a>　·
  <a href="#两个-claude-账号的使用情况">双账号用量</a>　·
  <a href="#常见问题与维护">常见问题与维护</a>　·
  <a href="https://github.com/poco0222/agent-sandbox-vm/releases/latest">下载最新版 ↗</a>
</p>

# 在 Mac 上一键部署 Claude Code

ASVM 为浏览器和 Claude Code 配置同一个网络出口，启动 Claude Code 前会核对出口 IP。你可以直接使用 Mac 上的项目，也可以在独立的 Linux 虚拟机里工作。

![ASVM 控制台模拟演练，展示出口 IP、终端入口和检查结果](docs/assets/vm-console.png)

## 快速开始

### 安装控制台

使用 **Apple Silicon Mac** 的普通用户账号。若未安装 Apple Command Line Tools，先运行 `xcode-select --install`。

在终端运行以下命令。无需克隆仓库或安装 Node.js、Homebrew。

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

<details>
<summary>可选演练 · 在「更多工具」中试用主机或 VM 部署</summary>

- **主机**　选示例专用代理，按向导模拟检测和接入。也可以选「新建双跳」或「从准备依赖开始」。
- **VM**　选示例节点，点「填入示例落地」→「一键部署」。试着切换到「出口不匹配」，再点「全面检查」看哪里出了问题。

演练只用示例数据，不连接真实代理、不安装应用或创建 VM。刷新或关闭演练页即可清空，结果不代表真实环境。

</details>

### 选择运行环境

| 选择 | 适合的场景 | 代理支持 |
| --- | --- | --- |
| [主机环境](docs/host.md) | 直接使用 Mac 项目和工具，沿用当前用户权限 | 接入 Clash Verge 或新建代理连接 |
| [虚拟机（VM）](docs/vm.md) | 在独立的 Ubuntu 中工作，默认不挂载 Mac 目录 | Clash Verge、Clash Party、FlClash |

<details>
<summary>查看两种环境的网络架构</summary>

<picture>
  <source media="(max-width: 640px)" srcset="docs/assets/architecture-mobile.svg">
  <img src="docs/assets/architecture.svg" alt="ASVM 本机控制台管理主机环境和虚拟机。主机使用专用 Chrome 和独立账号目录，沿用当前用户权限。Lima 虚拟机使用 Ubuntu 和 Firefox，默认不挂载 Mac 目录。">
</picture>

[主机网络图](docs/host.md#网络请求怎么走) · [虚拟机网络图](docs/vm.md#网络请求怎么走)

</details>

### 确认出口并部署

1. 在控制台顶部选择环境。主机可直接接入[已有的 Clash Verge 专用代理](docs/host.md#已有专用代理的条件)，按向导确认即可。
2. 新建双跳时，从「本机代理」选首跳，或在「首跳 VPS」粘贴链接。再把落地节点的分享链接粘贴到「出口 VPS」。**落地节点决定网站看到的 IP**。双 VPS 仍需 Clash Verge。
3. VM 会自动检测出口，主机需点「联网检测出口」。核对 IP、地区和时区后，点「一键部署」。按提示确认组件下载或网络变更，重载共享代理可能短暂影响其他连接。

## 日常使用

- **打开控制台**　在终端运行 `asvm`。只看状态用 `asvm status`，不会启动 VM 或访问公网。
- **启动 Claude Code**　选好环境，VM 先开机。点「在终端启动 Claude Code」，在新窗口查看出口检查结果。
- **首次登录**　按「首次登录」提示，用专用 Chrome 或 VM 里的 Firefox 打开授权链接。回到 Claude Code 输入 `/status` 核对账号。

## 两个 Claude 账号的使用情况

我在同一台 Mac 上用两个主机环境，各自使用独立的 Chrome 目录、Claude Code 会话和固定出口。我通过 Orca 使用命令行版，没装 Claude Desktop。

截至 2026 年 12 月 22 日 01:05（洛杉矶时间），两个账号累计处理约 **2.45B Token**，其中约 97% 来自缓存读取。

| 项目 | NY | Work |
| --- | --- | --- |
| 订阅 | Max（12 月 20 日从 Pro 升级） | Pro |
| Claude Code / 模型 | 2.1.354 / Opus 5.6 | 2.1.332 / Opus 5.5 |
| 首次使用 | 12 月 10 日 04:53 | 12 月 16 日 23:12 |
| 累计 Token | **1.70B** | **743.9M** |
| 其中输出 | 10.5M | 2.8M |
| 其中缓存读取 | 1.65B | 731.6M |
| 用满五小时额度 | 6 次 | 3 次 |

1K = 1 千，1M = 100 万，1B = 10 亿。各项独立四舍五入，合计可能略有差异。

<a id="每日-token-用量"></a>

### 每日用量

周额度列显示 Orca 当天最后一次读数，重置日另列重置前的读数。五小时限额时间结合 Claude Code 提示核对。“—”表示没有对应记录。

<details>
<summary>NY · 12 月 10 日至 22 日的额度和 Token 明细</summary>

18 日用满 Pro 周额度，20 日升级 Max 后，17:23 读数为 0%。21 日从 Claude Code 2.1.341 升到 2.1.354，模型从 Opus 5.5 切换到 5.6。22 日 00:56，五小时额度已用 24%。周额度预计在 22 日 09:00 重置。

| 日期 | 周额度已用 | Token 总量 | 其中输出 | 其中缓存读取 | 五小时额度用满时间 |
| --- | --- | ---: | ---: | ---: | --- |
| 12 月 10 日 | 无采样 | 53.80M | 0.28M | 52.14M | — |
| 12 月 11 日 | 无采样 | 14.96M | 0.13M | 14.21M | — |
| 12 月 12 日 | 无采样 | 20.03M | 0.27M | 18.76M | — |
| 12 月 13 日 | 无采样 | 132.04M | 0.94M | 127.52M | — |
| 12 月 14 日 | 74%（21:19） | 152.72M | 1.06M | 148.09M | 18:26 |
| 12 月 15 日 | 重置前 87%（01:42），重置后 25%（23:55） | 156.93M | 1.15M | 151.68M | 01:27、18:47 |
| 12 月 16 日 | 62%（23:07） | 269.58M | 1.23M | 263.85M | 00:37、23:10 |
| 12 月 17 日 | 81%（23:57） | 124.53M | 0.69M | 121.37M | 19:00 |
| 12 月 18 日 | **100%**（10:12） | 136.26M | 0.75M | 133.33M | — |
| 12 月 19 日 | 无采样 | — | — | — | — |
| 12 月 20 日 | Max 8%（23:42） | 257.03M | 1.32M | 250.64M | — |
| 12 月 21 日 | Max 17%（22:43） | 345.82M | 2.34M | 330.66M | — |
| 12 月 22 日 | Max **19%**（00:51） | 38.21M | 0.35M | 35.60M | — |

NY 在 12 月 10 日至 13 日缺少周额度读数。按本地 Token 记录估算，这四天每天消耗的 Pro 周额度分别约为 10.8%、4.1%、7.0% 和 29.6%。

</details>

<details>
<summary>Work · 12 月 16 日至 22 日的额度和 Token 明细</summary>

18 日 05:02 周额度归零，20 日 16:03 后没有新采样。下次周额度重置时间为 25 日 05:00。

| 日期 | 周额度已用 | Token 总量 | 其中输出 | 其中缓存读取 | 五小时额度用满时间 |
| --- | --- | ---: | ---: | ---: | --- |
| 12 月 16 日 | 1%（23:14） | 5.95M | 0.03M | 5.77M | — |
| 12 月 17 日 | 18%（23:02） | 138.09M | 0.57M | 135.71M | 23:22 |
| 12 月 18 日 | 重置前 29%（04:50），重置后 28%（23:45） | 366.53M | 1.15M | 361.34M | 12:36 |
| 12 月 19 日 | 44%（07:06） | 122.86M | 0.52M | 120.65M | — |
| 12 月 20 日 | Pro 58%（16:03） | 110.44M | 0.49M | 108.07M | 05:37 |
| 12 月 21 日 | 无采样 | — | — | — | — |
| 12 月 22 日 | 无采样 | — | — | — | — |

</details>

<a id="各模型用量"></a>

<details>
<summary>Opus 5.5 和 5.6 的请求数与 Token 明细</summary>

NY 从 12 月 21 日 16:11 开始有 Opus 5.6 的记录。

| 环境 / 模型 | 请求数 | 普通输入 | 输出 | 缓存写入 | 缓存读取 | Token 总量 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| NY / Opus 5.5 | 9,560 | 19.57K | 8.56M | 30.67M | 1433.64M | 1472.89M |
| NY / Opus 5.6 | 1,273 | 2.63K | 1.95M | 12.87M | 214.20M | 229.03M |
| Work / Opus 5.5 | 3,134 | 6.36K | 2.76M | 9.55M | 731.55M | 743.88M |

Token 总量为普通输入、输出、缓存写入和缓存读取之和，不能直接换算成周额度。Claude Code 本地日志按请求 ID 和消息 ID 去重，跨日请求计入最后一条记录所在的日期。

</details>

<a id="注册和开通-pro-的经历"></a>

<details>
<summary>两个账号的注册、付款和身份认证（KYC）经历</summary>

两个账号从注册到付款和升级订阅，**全程未触发身份认证（KYC）**。

| 环境 | 注册邮箱 | 付款方式 | 订阅变化 |
| --- | --- | --- | --- |
| NY | Outlook | 美国虚拟卡 | Free → Pro → Max |
| Work | Gmail | 美国虚拟卡 | Free → Pro |

![主机环境部署后的终端入口和本机检查结果](docs/assets/host-console.png)

以上是我的个人经历，其他账号的验证和付款要求可能不同。

</details>

## 常见问题与维护

- **找不到 `asvm`？** 重新打开终端。非 zsh 用户可把安装命令末尾的 `export PATH` 加入对应的启动文件。若旧版同名命令导致安装停止，先确认哪些脚本仍在调用它。
- **终端没打开？** 首次启动可能需要允许控制“终端”。也可以点「复制命令」，在[项目目录](docs/host.md#运行程序与工作目录)手动运行。
- **部署中断或检查异常？** 查看[主机部署恢复](docs/host.md#部署中断后怎么继续)、[VM 初始化](docs/vm.md#初始化-vm)或[出口与浏览器检查](docs/checks.md)。
- **需要更新或卸载？** 参见[更新、修复、备份与卸载](docs/maintenance.md)。

[版本记录](https://github.com/poco0222/agent-sandbox-vm/releases) · [MIT 许可](LICENSE)
