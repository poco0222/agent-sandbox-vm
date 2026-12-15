[← 返回 ASVM 首页](../README.md)

# 开发与发行

以下命令均从仓库根目录运行。普通安装请看[快速开始](../README.md#快速开始)。

## 本地开发

开发者可在仓库运行 `./setup web`，前台服务需保留终端。`./setup vm` 已退役。测试前端运行 `node dashboard/check.mjs`、`node dashboard/build.mjs` 和 `node dashboard/build.mjs --check`。执行 `python3 tests/test_suite.py`、`bash native/tests/test_all.sh` 和 `python3 -B -m unittest discover -s tests -p 'test_*.py'`。如需运行可选离线校验，设置 `ASVM_TEST_MIHOMO` 为本机已有的可执行文件。

## 生成发行文件

在干净、已验收的源码上执行 `python3 -I -B scripts/build-release.py 1.0.0 /tmp/asvm-1.0.0`（版本号与未占用的仓库外目录按实际替换）。检查 `vmsetup/release.py` 中的白名单及生成的清单。发行时将 `install.sh`、`release.json`、`asvm-macos-arm64.zip` 一起附在同一版本的 GitHub Release（如 `v1.0.0`），核对下载和校验后再设为最新。升级端只接受更高的三段数字版本和当前认可的文件清单。白名单变化时须先设计升级兼容路径。

## 仓库与本地边界

本仓库只跟踪通用源码、模板与脱敏示例；个人实例配置、密钥与运行态一律留在本地，绝不入库。

- **纳入 Git 跟踪**：
  - `host/`：宿主机控制面脚本（`ctl.sh`、`proxy-tunnel.sh`、`open-claude-browser.sh`）与状态面板/诊断组件（`status-panel.py`、`status-panel.html`、`guest-firefox-audit.py`），脚本强制读取部署目录的 `env.sh`，缺失即 fail-closed；
  - `dashboard/` 包含管理控制台和独立面板共用的 React 源码、样式、本地资源与构建脚本。两个入口共用 `host/status-panel.html`，随页面离线加载 [Liquid Glass](https://github.com/bilalgursen/liquid-glass) 控件和引擎。`main.tsx` 在首次渲染前调用 `setGlassTempo("quick")`，让支持调速的组件默认使用 Quick。组件选用见 [DESIGN.md](../DESIGN.md#components)，来源与许可见 `dashboard/assets/NOTICE`。玻璃背景只采样本地 CSS 网格，选择透镜只读取选项标签和图标，地球使用本地地图。表单和诊断数据不参与背景采样。WebGL2 不可用时保留常规控件和地图。
  - `vmsetup/` 包含 VM 部署引擎、发行更新与完整控制台的本机 HTTP 服务。
  - `templates/`：macOS LaunchAgent 模板（`launchd/`：`vm`、`proxy-tunnel`、`agentspeed-key`）、控制台受管实例模板（`lima/managed.yaml.tmpl`）、旧版手工实例模板（`lima/sandbox.yaml.tmpl`）、`asvm` 快捷命令模板（`asvm.sh.tmpl`），以及客机非敏感脚本与 systemd/sshd 单元参考（`guest/`）；
  - `envs/example/`：脱敏后的示例实例配置（`env.sh` 与 `example-sandbox.yaml`）；
  - `bin/`、`scripts/`、`tests/`：部署与漂移检查脚本（`bin/deploy.sh`）、客机只读拉取脚本（`bin/sync-guest.sh`）、按需使用的宿主机受保护路径基线快照脚本（`scripts/host-snapshot.py`，不向实例目录复制），以及防回归与密钥防泄漏自检（`tests/test_suite.py`）。
- **留在本地（绝不入库）**：
  - **个人配置与验收台账**（仓库 `.gitignore` 忽略）：真实实例配置 `envs/<env>/`（仅跟踪 `envs/example/`）与 `docs/*-verification.md`；
  - **密钥与代理凭据**：SSH 私钥、代理凭据、Claude OAuth 凭据、客机 `/etc/mihomo/config.yaml`、VPS `sing-box` 配置与 Clash Verge 订阅配置；
  - **实例运行态**（留在 `STATE_DIR` 或客机磁盘）：`.tunnel-enabled`、`.vm-lifecycle.lock`、`.browser.lock`、`.dashboard-egress-manual`、`.dashboard-egress-last.json`、`baseline.json` 与浏览器会话目录；旧版遗留的调度状态文件与 `schedule.log` 亦不入库（其中旧版 `schedule` LaunchAgent 以及部署脚本列举的 `.schedule-plist.sha256`、`.schedule-override`、`.schedule.lock`、`.drain-notified-date` 和 `.schedule-override.tmp.<数字>` 会在 `--diff` 时报告、`--dry-run` 时预告并在正式部署时自动清理，`schedule.log` 及其他同前缀文件不在清理清单内）；
  - **大体积二进制与磁盘镜像**：`mihomo-*.gz`、`diffdisk`、`basedisk`。

## 构建控制台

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

[旧版实例维护与客机同步](legacy.md)
