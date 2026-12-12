# Guest-side Assets (`templates/guest/`)

This directory tracks non-secret guest VM scripts and systemd/sshd units (never `/etc/mihomo/config.yaml` credentials or `~/.claude/.credentials.json`):

- `claude-browser-session.sh` (`/home/<guest_user>/.local/bin/claude-browser-session.sh`)
- `orca-serve.service` (`/home/<guest_user>/.config/systemd/user/orca-serve.service`)
- `mount-agentspeed-claude-projects.sh` (`/usr/local/sbin/mount-agentspeed-claude-projects.sh`)
- `agentspeed-claude-projects.service` (`/etc/systemd/system/agentspeed-claude-projects.service`)
- `agentspeed-nnp-exec` (`/usr/local/bin/agentspeed-nnp-exec`)
- `90-agentspeed.conf` (`/etc/ssh/sshd_config.d/90-agentspeed.conf`)

When the target VM is running, pull or audit these read-only with:

```sh
./bin/sync-guest.sh claude-review
```

## 安装器创建的新实例

`asvm` 打开的网页使用这里的客机资源。实例使用专用 `~/.lima-asvm`。宿主以只允许 IP 回环出站的进程启动 Lima 2.3.0，客机从 Ubuntu 24.04 ARM64 镜像启动后加载 nftables。宿主通过 SSH 反向隧道给 Mihomo 提供所选的 Clash 首跳。

默认从 Lima、Canonical 和 Mihomo 公开发布页准备启动材料。客机通过出口校验后，从 Ubuntu 与 Mozilla 的签名软件源安装 Firefox 和 noVNC，并校验 Anthropic Linux ARM64 CLI 与 Orca 服务包的 SHA-256。宿主缓存位于 `~/DevTools/state/asvm-install-assets`。网页「指定本机离线材料」也可填写 `lima`、`image`、`mihomo`、`claude`、`orca`，每项包含 `path`（绝对文件路径）及 `sha256`。离线镜像须与已校验首启依赖的镜像一致。

安装后使用 `~/DevTools/state/<实例名>-vm/ctl.sh dashboard` 打开面板。需要远程派单时，在实例详情点击「在本机终端生成配对链接」，或在本人终端运行同目录的 `pair-orca`，在 Orca 的远程服务设置中加入这条配对链接，并以实例名保存连接。然后运行 `ctl.sh ready --json` 检查就绪状态。Claude Code 登录在客机的 `reviewer` 账号中完成。
