#!/bin/sh
set -eu
SRC=/home/reviewer/.claude/projects
DST=/home/agentspeed/.claude/projects
if mountpoint -q "$DST"; then
  exit 0
fi
exec /usr/bin/mount --bind -o "ro,nosuid,nodev,noexec,X-mount.idmap=u:1000:1001:1 g:1001:1002:1" "$SRC" "$DST"
