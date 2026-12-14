# 客机安装与旧版文件同步

## 安装器创建的新实例

`asvm` 控制台使用 `templates/lima/managed.yaml.tmpl` 和这里的 `managed/` 脚本。实例位于专用的 `~/.lima-asvm`。宿主准备 Lima、Ubuntu 24.04 ARM64 镜像和 Mihomo，缓存位于 `~/DevTools/state/asvm-install-assets`。客机通过出口校验后，从 Ubuntu 和 Mozilla 的签名软件源安装 Firefox、noVNC 等依赖。保留 Liberation 字体，不预装 Noto CJK，部分中文可能无法显示。重新部署不移除已有字体。

每次在线部署安装应用时，客机通过 HTTPS 读取官方 Claude Code 2.1.332 发布清单。GPG 使用临时密钥环，按 [Anthropic 公布的主钥指纹](https://code.claude.com/docs/en/setup#binary-integrity-and-code-signing) 验证发布清单签名。安装器核对清单版本，确认清单中的 `linux-arm64` 摘要与固定摘要一致，校验文件 SHA-256并检查 ELF 架构。已匹配的 `/usr/local/bin/claude` 直接复用，其他权限安全、归 root 所有的普通可执行文件会在新文件通过校验后原子替换。路径含链接、权限异常、下载或校验失败时保留原件并停止安装。

网页不提供离线材料或采集组件安装选项。旧版预览接口仍接受 `assets` 中的 `lima`、`image`、`mihomo`、`claude`，每项需提供绝对路径 `path` 和 `sha256`。镜像须与已校验首启依赖的镜像一致。指定 `claude` 时所提供的摘要和文件都必须匹配官方 2.1.332 Linux ARM64 包，不请求在线清单，已装文件与指定摘要冲突时不覆盖。其他部署步骤仍可能联网。旧请求中的 `agentspeed` 只能省略或为 `false`。

安装后使用 `~/DevTools/state/<实例名>-vm/ctl.sh dashboard` 打开面板。用同目录的 `ctl.sh claude` 从本机终端进入已启动的 VM。命令核验隔离和出口后以 `reviewer` 身份复核实际程序摘要，只启动 2.1.332 并禁用更新。登录授权链接请在 `ctl.sh browser` 打开的客机 Firefox 中访问。

## 旧版手工实例

`templates/lima/sandbox.yaml.tmpl` 供旧版手工建机使用。下列 5 个文件用于同步已有采集配置，保留旧模板不会让新实例安装 AgentSpeed。新安装器复用 `claude-review/claude-browser-session.sh` 作为浏览器会话模板。不要在这里保存网络凭据或 Claude 登录数据。

- `claude-browser-session.sh` (`/home/<guest_user>/.local/bin/claude-browser-session.sh`)
- `mount-agentspeed-claude-projects.sh` (`/usr/local/sbin/mount-agentspeed-claude-projects.sh`)
- `agentspeed-claude-projects.service` (`/etc/systemd/system/agentspeed-claude-projects.service`)
- `agentspeed-nnp-exec` (`/usr/local/bin/agentspeed-nnp-exec`)
- `90-agentspeed.conf` (`/etc/ssh/sshd_config.d/90-agentspeed.conf`)

旧版实例运行时，可执行以下命令。脚本只读客机，停机时不会启动 VM。扫描通过后会覆盖源码目录 `templates/guest/<ENV_NAME>/` 中的同名文件。

```sh
ENV="example"  # 换成实际的旧版环境配置目录名
./bin/sync-guest.sh "$ENV"
```
