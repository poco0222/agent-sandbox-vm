#!/bin/bash
set -euo pipefail
umask 077

[[ $(id -un) == reviewer ]] || { echo 'Run this session as reviewer.' >&2; exit 1; }
cd /home/reviewer
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 TZ=America/New_York
export DISPLAY=:1 XAUTHORITY="$XDG_RUNTIME_DIR/claude-browser-session/Xauthority"

unit=claude-browser.service
runtime=$XDG_RUNTIME_DIR/claude-browser-session
profile=/home/reviewer/.mozilla/firefox/claude-review
# Lock the existing profile directories to avoid lock-file unlink races.

die() { printf '%s\n' "$*" >&2; exit 1; }
ready() { [[ -f "$runtime/ready" ]] && systemctl --user is-active --quiet "$unit"; }
invocation() { systemctl --user show -p InvocationID --value "$unit"; }

read_url() {
  url=${1:-}
  if [[ -z "$url" && ! -t 0 ]]; then
    IFS= read -r url || true
  fi
  url=${url:-about:home}
  [[ "$url" == about:home || "$url" == https://?* || "$url" == http://?* ]] || die 'Expected an HTTP or HTTPS URL.'
}

open_tab() {
  DBUS_SESSION_BUS_ADDRESS=$(<"$runtime/bus-address") \
    timeout 10s /usr/bin/firefox --profile "$profile" --new-tab "$url" >/dev/null 2>&1
}

launch_session() {
  request=$(mktemp "$XDG_RUNTIME_DIR/claude-browser-url.XXXXXXXX")
  printf '%s\n' "$url" >"$request"
  if ! systemd-run --user --quiet --collect --unit="$unit" \
    --property=Type=exec --property=RuntimeDirectory=claude-browser-session \
    --property=RuntimeDirectoryMode=0700 --property=TimeoutStopSec=5s \
    /usr/bin/dbus-run-session -- "$0" run "$request"; then
    rm -f -- "$request"
    return 1
  fi
  for ((i = 0; i < 150; i++)); do
    if ready; then
      return
    fi
    systemctl --user is-active --quiet "$unit" || break
    sleep 0.2
  done
  stop_unit
  rm -f -- "$request"
  die 'Graphical session did not start. Check the reviewer service journal.'
}

start_session() {
  flock 8
  if ready; then open_tab; else launch_session; fi
} 8<"$profile"

audit_open() (
  flock -w 3 8 || { echo busy; exit 0; }
  if ready; then
    session_id=$(invocation)
    open_tab
    printf 'existing %s\n' "$session_id"
  elif [[ $1 == start-if-needed ]]; then
    launch_session
    # Keep the profile lock until this session is closed, even if the collector disconnects.
    trap 'stop_unit || exit 1' EXIT
    printf 'temporary %s\n' "$(invocation)"
    IFS= read -r -t 30 _ || true
  else
    echo inactive
  fi
) 8<"$profile"

firefox_windows() {
  wmctrl -lx 2>/dev/null | awk 'tolower($3) ~ /^(navigator|firefox)[.]firefox$/ {print $1}'
}

close_firefox() {
  local pid windows window
  [[ -s "$runtime/firefox.pid" ]] || return 0
  pid=$(<"$runtime/firefox.pid")
  windows=$(firefox_windows) || return 0
  [[ -n "$windows" ]] || return 0
  while IFS= read -r window; do
    wmctrl -ic "$window" >/dev/null 2>&1 || true
  done <<<"$windows"
  for ((i = 0; i < 20; i++)); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.2
  done
}

stop_unit() {
  close_firefox
  if [[ $(systemctl --user show -p LoadState --value "$unit") != not-found ]]; then
    systemctl --user stop "$unit"
  fi
}

stop_session() {
  flock 8
  if [[ $# == 0 || $(invocation) == "$1" ]]; then
    stop_unit
  fi
} 8<"$profile"

open_session() {
  for ((i = 0; i < 120; i++)); do
    if ready; then
      flock 8
      if ready; then
        open_tab
        return
      fi
      flock -u 8
    fi
    sleep 0.2
  done
  die 'The graphical session is no longer active. Run ctl.sh browser again.'
} 8<"$profile"

run_session() {
  IFS= read -r url <"$1"
  rm -f -- "$1"
  printf '%s\n' "$DBUS_SESSION_BUS_ADDRESS" >"$runtime/bus-address"
  openssl rand -base64 6 | tr '+/' '-_' >"$runtime/password"
  tigervncpasswd -f <"$runtime/password" >"$runtime/vnc.passwd"
  touch "$XAUTHORITY"
  printf 'add %s MIT-MAGIC-COOKIE-1 %s\n' "$DISPLAY" "$(openssl rand -hex 16)" | xauth -q source -

  Xvnc "$DISPLAY" -localhost yes -interface 127.0.0.1 -nolisten tcp \
    -rfbport 5901 -SecurityTypes VncAuth -PasswordFile "$runtime/vnc.passwd" \
    -auth "$XAUTHORITY" -geometry 1440x900 -depth 24 &
  vnc_pid=$!
  for ((i = 0; i < 100; i++)); do
    xdpyinfo >/dev/null 2>&1 && break
    kill -0 "$vnc_pid" 2>/dev/null || die 'Xvnc could not start.'
    sleep 0.1
  done
  xdpyinfo >/dev/null 2>&1 || die 'Xvnc did not become ready.'

  openbox &
  wm_pid=$!
  autocutsel -selection CLIPBOARD &
  clipboard_pid=$!
  websockify --web=/usr/share/novnc 127.0.0.1:16080 127.0.0.1:5901 &
  web_pid=$!
  /usr/bin/firefox --profile "$profile" "$url" &
  firefox_pid=$!
  printf '%s\n' "$firefox_pid" >"$runtime/firefox.pid"

  for ((i = 0; i < 100; i++)); do
    kill -0 "$firefox_pid" "$web_pid" "$wm_pid" "$clipboard_pid" 2>/dev/null \
      || die 'Firefox or a graphical session process exited during startup.'
    if [[ -n $(firefox_windows) ]] && \
      curl -q --noproxy '*' -fsS --max-time 1 -o /dev/null http://127.0.0.1:16080/vnc.html; then
      touch "$runtime/ready"
      wait -n "$vnc_pid" "$wm_pid" "$clipboard_pid" "$web_pid" "$firefox_pid"
      return
    fi
    sleep 0.2
  done
  die 'Firefox window or noVNC did not become ready.'
}

case "${1:-start}" in
  start)
    read_url "${2:-}"
    start_session
    ;;
  open)
    read_url "${2:-}"
    open_session
    ;;
  audit-open)
    read_url "${2:?missing diagnostic URL}"
    audit_open "${3:-existing-only}"
    ;;
  attach)
    exec 9<"${profile%/*}"
    flock -n 9 || die 'Another viewer already owns this session.'
    IFS= read -r initial_url || exit 1
    [[ -n "$initial_url" ]] || exit 1
    read_url "$initial_url"
    start_session
    attached=$(invocation)
    trap 'stop_session "$attached"' EXIT
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM
    cat "$runtime/password"
    while ready; do
      result=0
      IFS= read -r -t 1 unused || result=$?
      [[ "$result" != 1 ]] || break
    done
    ;;
  run)
    run_session "$2"
    ;;
  stop)
    stop_session
    ;;
  status)
    if ready; then echo active; else echo inactive; fi
    ;;
  egress)
    curl -q --noproxy '*' --proto '=https' -fsS --connect-timeout 4 --max-time 12 \
      'https://ipinfo.io/json'
    ;;
  check)
    [[ -x /usr/bin/firefox && $(dpkg-query -W -f='${db:Status-Status} ${Architecture}' firefox) == 'installed arm64' ]] \
      || die 'Native ARM64 Firefox is unavailable.'
    python3 -c 'import struct; h = open("/usr/bin/firefox", "rb").read(20); assert h[:6] == b"\x7fELF\x02\x01" and struct.unpack_from("<H", h, 18)[0] == 183'
    [[ -z $(ss -H -ltn '( sport = :16080 or sport = :5901 )') ]] || die 'A VM graphical listener is already active.'
    ;;
  *) die 'Usage: claude-browser-session.sh {start [URL]|stop|status}' ;;
esac
