# Guest-side Assets (`templates/guest/`)

This directory tracks non-secret guest VM scripts and systemd/sshd units (never `/etc/mihomo/config.yaml` credentials or `~/.claude/.credentials.json`):

- `claude-browser-session.sh` (`/home/<guest_user>/.local/bin/claude-browser-session.sh`)
- `orca-serve.service` (`/home/<guest_user>/.config/systemd/user/orca-serve.service`)
- `mount-agentspeed-claude-projects.sh` (`/usr/local/sbin/mount-agentspeed-claude-projects.sh`)
- `agentspeed-claude-projects.service` (`/etc/systemd/system/agentspeed-claude-projects.service`)
- `agentspeed-nnp-exec` (`/usr/local/bin/agentspeed-nnp-exec`)
- `90-agentspeed.conf` (`/etc/ssh/sshd_config.d/90-agentspeed.conf`)

When the target VM is running (outside its blackout window), pull or audit these read-only with:

```sh
./bin/sync-guest.sh claude-review
```
