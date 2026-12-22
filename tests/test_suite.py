#!/usr/bin/env python3
"""Self-check test suite for agent-sandbox-vm (fully isolated from host launchd/HOME/Clash)."""

import errno
import fcntl
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import plistlib
import py_compile
import re
import shlex
import shutil
import signal
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parent.parent

KEY_NAMES_RE = r"(?:password|secret|token|private[-_]?key|pre[-_]?shared[-_]?key|api[-_]?key|auth[-_]?token|access[-_]?token)"
SECRET_CONTENT_PATTERNS = [
    re.compile(r"BEGIN (?:OPENSSH |RSA |EC |)PRIVATE KEY"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{10,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._-]{20,}"),
    re.compile(rf"^\s*(?:-\s+)?['\"]?{KEY_NAMES_RE}['\"]?\s*:\s*['\"]?(?!\{{)[A-Za-z0-9+/=._-]{{8,}}", re.I | re.M),
    re.compile(rf"^\s*(?:-\s+)?['\"]?{KEY_NAMES_RE}['\"]?\s*:\s*[|>][+-0-9]*[ \t]*(?:#[^\n]*)?\r?\n(?:[ \t]*\r?\n)*[ \t]+\S+", re.I | re.M),
    re.compile(rf'"{KEY_NAMES_RE}"\s*:\s*"(?!\{{)[^"]{{8,}}"', re.I),
]
FORBIDDEN_DIRNAMES = {"mihomo", "sing-box"}
FORBIDDEN_FILENAMES = {
    ".credentials.json",
    "baseline.json",
    "after.json",
    "agentspeed_ed25519",
    "vps_ed25519",
    "config.yaml",
}
FORBIDDEN_PATH_PATTERNS = (
    re.compile(r"(?:^|/)mihomo/", re.I),
    re.compile(r"(?:^|/)sing-box/", re.I),
    re.compile(r"(?:^|/)mihomo[^/]*\.ya?ml$", re.I),
    re.compile(r"(?:^|/)sing-box[^/]*\.json$", re.I),
    re.compile(r"(?:^|/)[^/]*_ed25519(?:\.(?!pub$)[^/]+)?$", re.I),
    re.compile(r"\.(?:pem|key|tmp)$", re.I),
)


def run(cmd, **kwargs):
    return subprocess.run(cmd, capture_output=True, text=True, **kwargs)


def resolve_node():
    devtools_bin = Path.home() / "DevTools/runtimes/nodejs/current/bin"
    node = shutil.which("node") or shutil.which("node", path=str(devtools_bin))
    assert node, "node binary not found in PATH or ~/DevTools/runtimes/nodejs/current/bin"
    return str(Path(node).absolute())


PROFILE_HOME = r"\$(?:\{HOME\}|HOME(?![A-Za-z0-9_]))"
PROFILE_EXPANSION = r"\$(?=[A-Za-z0-9_@*#?$!{(-])"
PROFILE_PART = re.compile(rf"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|{PROFILE_HOME}|"""
                          rf"""\$(?![A-Za-z0-9_@*#?$!{{(-])|[^\s'"\\$`;&|<>()~\x00]""")
PROFILE_DOUBLE = re.compile(rf"""\\["\\$`]|{PROFILE_HOME}|{PROFILE_EXPANSION}|`""")


def parse_env_sh(path, home=None):
    """Read literal assignments and HOME references without evaluating the shell profile."""
    vals = {}
    home_str = str(home if home is not None else Path.home())

    def expand_double(match):
        part = match[0]
        if part.startswith("\\"):
            return part[1:]
        if part in ("$HOME", "${HOME}"):
            return home_str
        raise ValueError

    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.lstrip()
        if not line or line.startswith("#"):
            continue
        assignment = re.match(r"[A-Z_][A-Z0-9_]*=", line)
        error = f"unsupported shell profile assignment at line {number}"
        if not assignment:
            raise ValueError(error)
        parts = []
        end = assignment.end()
        while (match := PROFILE_PART.match(line, end)) is not None:
            part = match[0]
            end = match.end()
            if part.startswith("'"):
                parts.append(part[1:-1])
            elif part.startswith('"'):
                try:
                    parts.append(PROFILE_DOUBLE.sub(expand_double, part[1:-1]))
                except ValueError:
                    raise ValueError(error) from None
            elif part in ("$HOME", "${HOME}"):
                parts.append(home_str)
            else:
                parts.append(part.removeprefix("\\"))
        remainder = line[end:]
        if remainder and not re.fullmatch(r"[ \t]+(?:#.*)?", remainder):
            raise ValueError(error)
        vals[assignment[0][:-1]] = "".join(parts)
    return vals


def make_isolated_env(home_dir, bin_dir=None, extra=None):
    env = dict(os.environ)
    env["HOME"] = str(home_dir)
    if bin_dir is not None:
        env["PATH"] = f"{bin_dir}:{env.get('PATH', '/usr/bin:/bin')}"
    if extra:
        env.update(extra)
    return env


def write_mock_launchctl(bin_dir, state_file, log_file):
    """Create a stateful fake launchctl in bin_dir so tests never touch host launchd."""
    script = bin_dir / "launchctl"
    body = r'''#!/usr/bin/env python3
import json, sys
from pathlib import Path

state_path = Path(__STATE_FILE__)
log_path = Path(__LOG_FILE__)

def load_state():
    if state_path.exists():
        return json.loads(state_path.read_text(encoding="utf-8"))
    return {"loaded": {}, "fail_bootout": []}

def save_state(st):
    state_path.write_text(json.dumps(st), encoding="utf-8")

args = sys.argv[1:]
with log_path.open("a", encoding="utf-8") as fh:
    fh.write("launchctl " + " ".join(args) + "\n")

st = load_state()
loaded = st.setdefault("loaded", {})
fail_bootout = set(st.get("fail_bootout", []))

if not args:
    sys.exit(64)

cmd = args[0]
if cmd == "print" and len(args) >= 2:
    target = args[1]
    forced_rc = st.get("print_exit_code")
    if forced_rc is not None:
        print(f"simulated launchctl print error {forced_rc} for {target}", file=sys.stderr)
        sys.exit(int(forced_rc))
    if target in loaded:
        info = loaded[target]
        state = info.get("state", "not running")
        print(target + " = {\n\tstate = " + state + "\n\tlast exit code = 0\n}")
        sys.exit(0)
    print(f"Could not find service {target}", file=sys.stderr)
    sys.exit(113)

if cmd == "bootstrap" and len(args) >= 3:
    domain, plist = args[1], args[2]
    label = Path(plist).stem
    loaded[f"{domain}/{label}"] = {"state": "not running", "plist": plist}
    save_state(st)
    sys.exit(0)

if cmd == "bootout" and len(args) >= 2:
    target = args[1]
    if target in fail_bootout or any(target.endswith("/" + x) for x in fail_bootout):
        print(f"simulated bootout error for {target}", file=sys.stderr)
        sys.exit(1)
    if target in loaded:
        del loaded[target]
        save_state(st)
        sys.exit(0)
    print(f"Boot-out failed: 3: No such process ({target})", file=sys.stderr)
    sys.exit(3)

if cmd == "kickstart":
    target = args[-1]
    if target in loaded:
        loaded[target]["state"] = "running"
        save_state(st)
        sys.exit(0)
    sys.exit(113)

sys.exit(0)
'''
    body = body.replace("__STATE_FILE__", repr(str(state_file))).replace("__LOG_FILE__", repr(str(log_file)))
    script.write_text(body, encoding="utf-8")
    script.chmod(0o700)
    return script


def write_mock_limactl(bin_dir, log_file, mode="running_stop_fail", expanded_content="images: []\n"):
    """Create a configurable fake limactl in bin_dir."""
    script = bin_dir / "fake-limactl"
    script.write_text(
        f"""#!/usr/bin/env python3
from pathlib import Path
import sys

log_path = Path({str(log_file)!r})
mode = {mode!r}
expanded_content = {expanded_content!r}
args = sys.argv[1:]

with log_path.open("a", encoding="utf-8") as fh:
    fh.write("limactl " + " ".join(args) + "\\n")

if not args:
    sys.exit(1)
cmd = args[0]
if cmd == "validate":
    sys.exit(0)
if cmd == "template" and len(args) >= 5 and args[1] == "copy" and args[2] == "--embed-all":
    out = args[4]
    if out == "-":
        sys.stdout.write(expanded_content)
    else:
        Path(out).write_text(expanded_content, encoding="utf-8")
    sys.exit(0)
if cmd == "list":
    if mode == "list_fail":
        print("simulated lima list failure", file=sys.stderr)
        sys.exit(1)
    if mode == "stopped":
        print("Stopped")
        sys.exit(0)
    print("Running")
    sys.exit(0)
if cmd == "stop":
    if mode == "running_stop_fail":
        print("simulated lima stop error", file=sys.stderr)
        sys.exit(1)
    sys.exit(0)
sys.exit(1)
""",
        encoding="utf-8",
    )
    script.chmod(0o700)
    return script


def scan_path_metadata(rel_posix_path):
    name = Path(rel_posix_path).name
    if name in FORBIDDEN_FILENAMES:
        return f"forbidden filename: {rel_posix_path}"
    for pat in FORBIDDEN_PATH_PATTERNS:
        if pat.search(rel_posix_path):
            return f"forbidden path pattern {pat.pattern!r}: {rel_posix_path}"
    return None


def scan_path_for_secrets(rel_posix_path, text=None):
    meta_hit = scan_path_metadata(rel_posix_path)
    if meta_hit is not None:
        return meta_hit
    if text is not None:
        for pat in SECRET_CONTENT_PATTERNS:
            if pat.search(text):
                return f"forbidden secret pattern {pat.pattern!r}: {rel_posix_path}"
    return None


def scan_tree_for_secrets(root):
    """Two-pass walk without following symlinks: pass 1 validates all dirs/symlinks/paths before opening ANY file."""
    root = Path(root)
    walk_errors = []
    regular_files = []

    def on_walk_error(exc):
        walk_errors.append(str(exc))

    # Pass 1: metadata, symlink, forbidden directory/path, and readability sweep (zero file opens)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=on_walk_error):
        if walk_errors:
            return f"walk error (unreadable directory): {walk_errors[0]}", 0
        dirnames[:] = [d for d in sorted(dirnames) if d != ".git"]
        base = Path(dirpath)
        for dname in list(dirnames):
            dp = base / dname
            rel_d = dp.relative_to(root).as_posix()
            if dp.is_symlink():
                return f"forbidden symlink directory: {rel_d}", 0
            if dname.lower() in FORBIDDEN_DIRNAMES:
                return f"forbidden directory: {rel_d}", 0
        for fname in sorted(filenames):
            fp = base / fname
            rel = fp.relative_to(root).as_posix()
            if fp.is_symlink():
                return f"forbidden symlink file: {rel}", 0
            meta_hit = scan_path_metadata(rel)
            if meta_hit is not None:
                return meta_hit, 0
            if fp.is_file():
                regular_files.append((fp, rel))
    if walk_errors:
        return f"walk error (unreadable directory): {walk_errors[0]}", 0

    # Pass 2: content scan of allowed regular files via O_NOFOLLOW
    checked = 0
    for fp, rel in regular_files:
        if fp.suffix not in {".png", ".gz", ".tgz", ".zip"}:
            fd = os.open(fp, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as fh:
                text = fh.read().decode("utf-8", errors="replace")
            hit = scan_path_for_secrets(rel, text)
            if hit is not None:
                return hit, checked
        checked += 1
    return None, checked


def test_shell_syntax():
    scripts = sorted([
        *REPO.glob("bin/*.sh"),
        *REPO.glob("host/*.sh"),
        *REPO.glob("envs/*/env.sh"),
        *REPO.glob("templates/guest/*/*.sh"),
        *REPO.glob("templates/guest/*/agentspeed-nnp-exec"),
    ])
    assert scripts, "no shell scripts found"
    for script in scripts:
        first_line = script.read_text(encoding="utf-8", errors="replace").splitlines()[0]
        shell = "bash" if "bash" in first_line else "sh"
        r = run([shell, "-n", str(script)])
        assert r.returncode == 0, f"{shell} -n failed for {script}: {r.stderr}"
    print(f"[PASS] shell syntax ({len(scripts)} files)")


def test_shell_profile_parsing():
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-profile-") as td:
        home = Path(td) / "a home"
        profile = Path(td) / "env.sh"
        marker = Path(td) / "unexpected"
        literal = "a path with spaces, 'quotes', $HOME, #, and ;"
        profile.write_text(
            'LEGACY="$HOME/state with # marker" # inline comment\n'
            'BRACED=${HOME}/state\n'
            'PORT=7897\n'
            "EMPTY=''\n"
            f"LITERAL={shlex.quote(literal)}\n"
            r'ESCAPED="\$HOME\q"' + "\n"
            r"BARE=escaped\ value\ \$HOME" + "\n",
            encoding="utf-8",
        )
        assert parse_env_sh(profile, home=home) == {
            "LEGACY": str(home / "state with # marker"), "BRACED": str(home / "state"),
            "PORT": "7897", "EMPTY": "", "LITERAL": literal, "ESCAPED": r"$HOME\q",
            "BARE": "escaped value $HOME",
        }
        for unsafe in (f'FIELD="$(touch {shlex.quote(str(marker))})"',
                       f"FIELD=ok; touch {shlex.quote(str(marker))}",
                       'FIELD="$PATH"', 'FIELD="unterminated', "FIELD=one two", "touch unexpected"):
            profile.write_text(unsafe + "\n", encoding="utf-8")
            try:
                parse_env_sh(profile, home=home)
            except ValueError:
                continue
            raise AssertionError("unsupported shell profile syntax was accepted")
        assert not marker.exists(), "shell profile commands must stay inert"
    print("[PASS] shell profile literal assignments, quoting, and HOME expansion")


def test_lima_yaml_validation():
    validated = 0
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-limaval-") as td:
        iso_env = make_isolated_env(td, extra={"LIMA_HOME": td})
        for env_sh in sorted(REPO.glob("envs/*/env.sh")):
            cfg = parse_env_sh(env_sh)
            yaml_path = env_sh.parent / f"{cfg['LIMA_INSTANCE']}.yaml"
            if not yaml_path.is_file():
                continue
            lima_bin = Path(cfg["LIMA_BIN"])
            if not lima_bin.is_file():
                print(f"[SKIP] limactl not found at {lima_bin}")
                continue
            r = run([str(lima_bin), "validate", str(yaml_path)], env=iso_env)
            assert r.returncode == 0, f"limactl validate failed for {yaml_path}: {r.stdout} {r.stderr}"
            validated += 1
    assert validated >= 1, "expected at least one Lima YAML to validate"
    print(f"[PASS] limactl validate ({validated} YAML files)")


def test_deploy_isolated_lifecycle_and_plist_invariants():
    """Fully isolated deploy.sh tests (fake HOME + fake launchctl + fake limactl; never touches host state)."""
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-deploy-") as td:
        tmp = Path(td)
        fake_home = tmp / "home"
        fake_home.mkdir(mode=0o700)
        fake_bin = tmp / "bin"
        fake_bin.mkdir(mode=0o700)
        fake_repo = tmp / "repo"
        for sub in ("bin", "host", "templates", "envs"):
            shutil.copytree(REPO / sub, fake_repo / sub)

        lc_state = tmp / "launchctl_state.json"
        call_log = tmp / "calls.log"
        write_mock_launchctl(fake_bin, lc_state, call_log)
        expanded_yaml = "images:\n  - location: https://example.invalid/img\n"
        fake_lima = write_mock_limactl(fake_bin, call_log, mode="stopped", expanded_content=expanded_yaml)
        # Expose fake_lima at $HOME/DevTools/containers/lima/current/bin/limactl so real env.sh resolves cleanly in fake_home
        fake_home_lima = fake_home / "DevTools/containers/lima/current/bin/limactl"
        fake_home_lima.parent.mkdir(parents=True)
        fake_home_lima.symlink_to(fake_lima)
        env = make_isolated_env(fake_home, fake_bin)

        # 1. Dry-run all present repo profiles in complete isolation (fake HOME + fake launchctl)
        deploy_real = str(REPO / "bin/deploy.sh")
        profiles = sorted(p.parent.name for p in REPO.glob("envs/*/env.sh"))
        assert "example" in profiles, "expected envs/example/env.sh to exist"
        for profile in profiles:
            r = run([deploy_real, "--dry-run", profile], env=env)
            assert r.returncode == 0, f"isolated deploy --dry-run failed for {profile}: {r.stdout}\n{r.stderr}"

        # 2. Deploying non-existent example instance without --init fails closed (and --diff rejects missing YAML & conflicting flags)
        r = run([deploy_real, "example"], env=env)
        assert r.returncode != 0 and "refusing to deploy" in r.stderr, f"deploy example should fail closed: {r.stderr}"
        deploy_fake = str(fake_repo / "bin/deploy.sh")
        no_yaml_dir = fake_repo / "envs/no-yaml"
        no_yaml_dir.mkdir(parents=True)
        shutil.copy2(REPO / "envs/example/env.sh", no_yaml_dir / "env.sh")
        r = run([deploy_fake, "--diff", "no-yaml"], env=env)
        assert r.returncode != 0 and "Source Lima YAML missing" in r.stderr, f"diff missing YAML must fail: {r.stderr}"
        for bad_flags in (["--diff", "--dry-run", "example"], ["--diff", "--init", "example"], ["--diff", "--no-reload", "example"]):
            r = run([deploy_real, *bad_flags], env=env)
            assert r.returncode == 64 and "--diff cannot be combined" in r.stderr, (
                f"conflicting flags {bad_flags} must exit 64: rc={r.returncode} err={r.stderr}"
            )

        # 3. Empty ~/.lima/<inst> directory (without lima.yaml) must still be refused
        (fake_home / ".lima/example-sandbox").mkdir(parents=True)
        r = run([deploy_fake, "example"], env=env)
        assert r.returncode != 0 and "Live Lima config not found" in r.stderr, f"empty lima dir must be refused: {r.stderr}"

        # 4. --init on example deploys host scripts & plists without requiring live lima.yaml or creating a schedule agent
        r = run([deploy_fake, "--init", "example"], env=env)
        assert r.returncode == 0, f"--init failed when live lima.yaml absent: {r.stdout}\n{r.stderr}"
        assert not (fake_home / "Library/LaunchAgents/local.example-sandbox.schedule.plist").exists()
        st = json.loads(lc_state.read_text(encoding="utf-8")) if lc_state.exists() else {"loaded": {}}
        assert not any("schedule" in k for k in st["loaded"]), "no schedule agent should be loaded"

        # 5. Prepare a full synthetic env in fake_repo backed by fake_lima (independent of local non-example envs)
        synth_dir = fake_repo / "envs/synth"
        synth_dir.mkdir(parents=True)
        shutil.copy2(REPO / "envs/example/example-sandbox.yaml", synth_dir / "synth-vm.yaml")
        synth_env_path = synth_dir / "env.sh"
        synth_env_orig = (REPO / "envs/example/env.sh").read_text(encoding="utf-8")
        synth_env_orig = re.sub(r'ENV_NAME="[^"]*"', 'ENV_NAME="synth-vm"', synth_env_orig)
        synth_env_orig = re.sub(r'STATE_DIR="[^"]*"', 'STATE_DIR="$HOME/DevTools/state/synth-vm"', synth_env_orig)
        synth_env_orig = re.sub(r'LIMA_INSTANCE="[^"]*"', 'LIMA_INSTANCE="synth-vm"', synth_env_orig)
        synth_env_orig = re.sub(r'SSH_HOST="[^"]*"', 'SSH_HOST="lima-synth-vm"', synth_env_orig)
        synth_env_orig = re.sub(r'AGENTSPEED_KEY_FILE="[^"]*"', 'AGENTSPEED_KEY_FILE="agentspeed_ed25519"', synth_env_orig)
        synth_env_patched = re.sub(r'LIMA_BIN="[^"]*"', f'LIMA_BIN="{fake_lima}"', synth_env_orig)
        synth_env_path.write_text(synth_env_patched, encoding="utf-8")
        live_lima = fake_home / ".lima/synth-vm/lima.yaml"
        live_lima.parent.mkdir(parents=True)
        live_lima.write_text(expanded_yaml, encoding="utf-8")
        state_dir = fake_home / "DevTools/state/synth-vm"

        # 5a. Incomplete profile (missing EGRESS_IP or missing LIMA_HOME even when ambiently exported!) rejected BEFORE writing files
        broken_env = re.sub(r'^EGRESS_IP=.*\n', '', synth_env_patched, flags=re.M)
        synth_env_path.write_text(broken_env, encoding="utf-8")
        r = run([deploy_fake, "synth"], env=env)
        assert r.returncode != 0 and "EGRESS_IP" in r.stderr and not state_dir.exists(), (
            f"incomplete env.sh must fail before writing files: rc={r.returncode} err={r.stderr}"
        )
        no_lima_home_env = re.sub(r'^LIMA_HOME=.*\n', '', synth_env_patched, flags=re.M)
        synth_env_path.write_text(no_lima_home_env, encoding="utf-8")
        ambient_env = {**env, "LIMA_HOME": str(fake_home / ".lima")}
        r = run([deploy_fake, "synth"], env=ambient_env)
        assert r.returncode != 0 and "LIMA_HOME" in r.stderr and not state_dir.exists(), (
            f"ambient LIMA_HOME must NOT mask missing var in env.sh: rc={r.returncode} err={r.stderr}"
        )

        # 5b. Invalid EGRESS_TZ rejected BEFORE writing any files
        bad_tz_env = re.sub(r'EGRESS_TZ="[^"]*"', 'EGRESS_TZ="Mars/Olympus_Mons"', synth_env_patched)
        synth_env_path.write_text(bad_tz_env, encoding="utf-8")
        r = run([deploy_fake, "synth"], env=env)
        assert r.returncode != 0 and not state_dir.exists(), "invalid EGRESS_TZ must fail before deploy"

        # 5c. Non-executable LIMA_BIN must fail --diff (never report Zero drift)
        bad_bin_env = re.sub(r'LIMA_BIN="[^"]*"', f'LIMA_BIN="{tmp}/no-such-limactl"', synth_env_orig)
        synth_env_path.write_text(bad_bin_env, encoding="utf-8")
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode != 0 and "limactl not executable" in r.stderr, f"missing limactl must fail diff: {r.stderr}"

        # Restore valid patched env.sh and do normal deploy
        synth_env_path.write_text(synth_env_patched, encoding="utf-8")
        r = run([deploy_fake, "synth"], env=env)
        assert r.returncode == 0 and "Deploy complete for synth-vm." in r.stdout, (
            f"normal deploy failed: {r.stdout}\n{r.stderr}"
        )
        assert not (fake_home / "Library/LaunchAgents/local.synth-vm.schedule.plist").exists()
        audit_deployed = state_dir / "guest-firefox-audit.py"
        assert audit_deployed.is_file() and (audit_deployed.stat().st_mode & 0o777) == 0o600, (
            "guest-firefox-audit.py must be deployed with mode 0600"
        )
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode == 0 and "Zero drift" in r.stdout, f"expected zero drift after deploy: {r.stdout}\n{r.stderr}"
        audit_deployed.chmod(0o644)
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode == 1 and "mode 644 != expected 600" in r.stdout, f"audit mode drift missed: {r.stdout}"
        audit_deployed.chmod(0o600)
        assert not list(REPO.rglob("__pycache__")), "deploy/test must never create __pycache__ in repo"
        assert not list(fake_repo.rglob("__pycache__")), "deploy.sh must never create __pycache__ in source tree"

        # The shortcut is opt-in and is kept in sync with the selected instance.
        asvm_path = fake_home / "DevTools/user commands/bin/asvm"
        assert not asvm_path.exists()
        synth_env_patched += '\nASVM_COMMAND_PATH="$HOME/DevTools/user commands/bin/asvm"\n'
        synth_env_path.write_text(synth_env_patched, encoding="utf-8")
        r = run([deploy_fake, "--dry-run", "synth"], env=env)
        assert r.returncode == 0 and str(asvm_path) in r.stdout and not asvm_path.exists(), r.stdout
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode == 1 and f"{asvm_path} (missing on target)" in r.stdout, r.stdout
        r = run([deploy_fake, "--no-reload", "synth"], env=env)
        assert r.returncode == 0 and asvm_path.stat().st_mode & 0o777 == 0o700, r.stderr
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode == 0 and "Zero drift" in r.stdout, r.stdout
        asvm_path.chmod(0o600)
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode == 1 and f"{asvm_path} (mode 600 != expected 700)" in r.stdout, r.stdout
        asvm_path.chmod(0o700)
        ctl = state_dir / "ctl.sh"
        ctl_source = ctl.read_bytes()
        try:
            ctl.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n', encoding="utf-8")
            options = {
                "--start": ["vm-start"], "--stop": ["vm-stop"], "--status": ["status"],
                "--dashboard": ["dashboard"], "--egress": ["status", "--egress"],
            }
            for option, expected in options.items():
                r = run([asvm_path, option], env=env)
                assert r.returncode == 0 and r.stdout.splitlines() == expected, r
            assert run([asvm_path, "--stop", "extra"], env=env).returncode == 64
        finally:
            ctl.write_bytes(ctl_source)

        # 6. STATE_DIR permission drift caught by --diff
        state_dir.chmod(0o755)
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode != 0 and "dir mode 755 != expected 700" in r.stdout, f"dir mode drift missed: {r.stdout}"
        state_dir.chmod(0o700)

        # 7. Legacy schedule LaunchAgent & state files (incl. .schedule-override.tmp.<pid>) detected,
        # preserved on --dry-run / --no-reload, fail-closed on launchctl query errors (112/127), and cleaned on deploy
        uid = os.getuid()
        domain = f"gui/{uid}"
        legacy_sched_plist = fake_home / "Library/LaunchAgents/local.synth-vm.schedule.plist"
        legacy_sched_plist.write_text("<plist/>", encoding="utf-8")
        st = json.loads(lc_state.read_text(encoding="utf-8")) if lc_state.exists() else {"loaded": {}}
        st.setdefault("loaded", {})[f"{domain}/local.synth-vm.schedule"] = {"state": "not running"}
        lc_state.write_text(json.dumps(st), encoding="utf-8")
        legacy_files = [
            state_dir / ".schedule-plist.sha256",
            state_dir / ".schedule-override",
            state_dir / ".schedule-override.tmp.4242",
            state_dir / ".schedule.lock",
            state_dir / ".drain-notified-date",
        ]
        for lf in legacy_files:
            lf.write_text("legacy\n", encoding="utf-8")
        # Non-PID lookalike containing repeated prefix must NEVER be matched or deleted
        non_legacy_lookalike = state_dir / ".schedule-override.tmp.backup.schedule-override.tmp.4242"
        non_legacy_lookalike.write_text("keep-me\n", encoding="utf-8")

        # 7a. --dry-run and --dry-run --no-reload must NOT delete legacy plist/state and must report accurately
        r = run([deploy_fake, "--dry-run", "synth"], env=env)
        assert r.returncode == 0 and "would remove legacy schedule LaunchAgent" in r.stdout, f"--dry-run legacy notice missing: {r.stdout}"
        assert legacy_sched_plist.exists() and all(lf.exists() for lf in legacy_files), "--dry-run must not remove legacy files"
        r = run([deploy_fake, "--dry-run", "--no-reload", "synth"], env=env)
        assert r.returncode == 0 and "would leave loaded legacy local.synth-vm.schedule until reloaded" in r.stdout, (
            f"--dry-run --no-reload must not claim it would remove loaded legacy agent: {r.stdout}"
        )

        # 7b. --diff detects legacy LaunchAgent and all 5 legacy state files (incl. .schedule-override.tmp.<pid>), ignoring lookalike
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode != 0 and "legacy schedule LaunchAgent" in r.stdout and ".schedule-override.tmp.4242" in r.stdout, (
            f"legacy schedule drift missed: {r.stdout}"
        )
        assert non_legacy_lookalike.name not in r.stdout, f"lookalike file must not be flagged as legacy drift: {r.stdout}"

        # 7c. --no-reload leaves loaded legacy agent AND keeps its plist on disk so cleanup evidence is not lost
        r = run([deploy_fake, "--no-reload", "synth"], env=env)
        assert r.returncode == 0 and "left loaded until reloaded" in r.stdout, f"--no-reload legacy notice missing: {r.stdout}"
        assert legacy_sched_plist.exists(), "--no-reload must keep legacy plist while service stays loaded"
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode != 0 and "loaded=1" in r.stdout, f"--diff must still flag loaded legacy schedule: {r.stdout}"

        # 7d. launchctl print errors other than 113 (e.g. 112 domain unavailable, 127 missing binary) must fail closed
        for err_rc in (112, 127):
            st_err = json.loads(lc_state.read_text(encoding="utf-8"))
            st_err["print_exit_code"] = err_rc
            lc_state.write_text(json.dumps(st_err), encoding="utf-8")
            r_diff_err = run([deploy_fake, "--diff", "synth"], env=env)
            assert r_diff_err.returncode != 0 and "Zero drift" not in r_diff_err.stdout and f"exit {err_rc}" in r_diff_err.stderr, (
                f"--diff must fail closed on launchctl exit {err_rc}: rc={r_diff_err.returncode} out={r_diff_err.stdout} err={r_diff_err.stderr}"
            )
            r_dep_err = run([deploy_fake, "synth"], env=env)
            assert r_dep_err.returncode != 0 and legacy_sched_plist.exists(), (
                f"deploy must fail closed and keep plist on launchctl exit {err_rc}: rc={r_dep_err.returncode}"
            )
        st_ok = json.loads(lc_state.read_text(encoding="utf-8"))
        st_ok.pop("print_exit_code", None)
        lc_state.write_text(json.dumps(st_ok), encoding="utf-8")

        # 7e. Normal deploy boots out legacy schedule, removes plist and all legacy state files (re-seed tmp file to verify deploy cleanup)
        (state_dir / ".schedule-override.tmp.4242").write_text("legacy\n", encoding="utf-8")
        r = run([deploy_fake, "synth"], env=env)
        assert r.returncode == 0 and "[unload]  booted out legacy local.synth-vm.schedule" in r.stdout, (
            f"legacy schedule unload failed: {r.stdout}\n{r.stderr}"
        )
        assert not legacy_sched_plist.exists() and all(not lf.exists() for lf in legacy_files)
        assert non_legacy_lookalike.exists(), "non-PID lookalike file must NOT be deleted by legacy cleanup"
        non_legacy_lookalike.unlink()
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode == 0 and "Zero drift" in r.stdout, f"expected zero drift after legacy cleanup: {r.stdout}"

        # 8. Orphan agentspeed-key LaunchAgent detected by --diff and cleaned up by normal deploy
        no_key_env = re.sub(r'AGENTSPEED_KEY_FILE="[^"]*"', 'AGENTSPEED_KEY_FILE=""', synth_env_patched)
        synth_env_path.write_text(no_key_env, encoding="utf-8")
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode != 0 and "orphan agentspeed-key" in r.stdout, f"orphan key plist missed: {r.stdout}"
        r = run([deploy_fake, "synth"], env=env)
        assert r.returncode == 0 and "[removed] orphan agentspeed-key" in r.stdout, f"orphan cleanup failed: {r.stdout}"
        assert not (fake_home / "Library/LaunchAgents/local.synth-vm.agentspeed-key.plist").exists()
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode == 0 and "Zero drift" in r.stdout, f"drift remained after orphan cleanup: {r.stdout}"

        # 9. safe_diff redacts single-line secrets (incl. hyphenated keys), multi-line PEM blocks,
        # multi-line YAML block scalars, AND unchanged context lines whose header became a secret key on the other side
        synthetic_secret = "super" + "secret" + "12345"
        hyphen_secret = "WG_HYPHEN_SECRET_MARKER_99999"
        pem_hdr = "-----BEG" + "IN OPENSSH PRI" + "VATE KEY-----"
        pem_ftr = "-----E" + "ND OPENSSH PRI" + "VATE KEY-----"
        pem_body_1 = "FAKE_PEM_BODY_MARKER_ALPHA_11111"
        pem_body_2 = "FAKE_PEM_BODY_MARKER_BETA_22222"
        yaml_blk_1 = "FAKE_YAML_BLOCK_SECRET_LINE_ONE"
        yaml_blk_2 = "FAKE_YAML_BLOCK_SECRET_LINE_TWO"
        live_lima.write_text(
            expanded_yaml
            + f'pass{"word"}: "{synthetic_secret}"\n'
            + f'private-{"key"}: "{hyphen_secret}"\n'
            + f"{pem_hdr}\n{pem_body_1}\n{pem_body_2}\n{pem_ftr}\n"
            + f'private_{"key"}: | # inline comment\n  {yaml_blk_1}\n  {yaml_blk_2}\n'
            + "safe_trailing_key: visible_ok\n",
            encoding="utf-8",
        )
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode != 0
        combined = r.stdout + r.stderr
        for leaked in (synthetic_secret, hyphen_secret, pem_body_1, pem_body_2, yaml_blk_1, yaml_blk_2):
            assert leaked not in combined, f"safe_diff leaked sensitive line {leaked!r}:\n{combined}"
        assert "<REDACTED SENSITIVE DIFF LINE>" in r.stdout, f"expected redaction marker in diff: {r.stdout}"
        assert "safe_trailing_key: visible_ok" in r.stdout, f"YAML block redaction over-suppressed trailing key:\n{r.stdout}"

        # 9b. Equal context body whose header changed from non-secret (old) to secret (new) must STILL be redacted
        ctx_body = "UNCHANGED_CONTEXT_BODY_MARKER_777"
        write_mock_limactl(
            fake_bin,
            call_log,
            mode="stopped",
            expanded_content=expanded_yaml + f'pass{"word"}: | # comment\n  {ctx_body}\n',
        )
        live_lima.write_text(expanded_yaml + f"note: |\n  {ctx_body}\n", encoding="utf-8")
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode != 0
        assert ctx_body not in (r.stdout + r.stderr), f"safe_diff leaked equal context line sensitive in new file:\n{r.stdout}"
        assert "<REDACTED SENSITIVE DIFF LINE>" in r.stdout

        # 10. Assert AGENTS.md fail-closed LaunchAgent invariants on rendered plists
        cfg = parse_env_sh(synth_env_path, home=fake_home)
        agents_dir = fake_home / "Library/LaunchAgents"
        vm_pl = plistlib.loads((agents_dir / "local.synth-vm.vm.plist").read_bytes())
        assert vm_pl["RunAtLoad"] is False, "vm.plist must have RunAtLoad=false"
        assert vm_pl["KeepAlive"] is False, "vm.plist must have KeepAlive=false"

        tun_pl = plistlib.loads((agents_dir / "local.synth-vm.proxy-tunnel.plist").read_bytes())
        assert tun_pl["RunAtLoad"] is False, "proxy-tunnel.plist must have RunAtLoad=false"
        assert tun_pl["KeepAlive"] == {"PathState": {f"{cfg['STATE_DIR']}/.tunnel-enabled": True}}, (
            f"proxy-tunnel.plist KeepAlive.PathState invariant broken: {tun_pl['KeepAlive']!r}"
        )
        assert not (REPO / "templates/launchd/schedule.plist.tmpl").exists(), "schedule.plist.tmpl must remain removed"

    print("[PASS] isolated deploy lifecycle, guards, legacy schedule cleanup, redaction, and plist invariants")


def test_missing_and_incomplete_env_fail_closed():
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-noenv-") as td:
        tmp = Path(td)
        fake_home = tmp / "home"
        fake_home.mkdir(mode=0o700)
        fake_bin = tmp / "bin"
        fake_bin.mkdir(mode=0o700)
        lc_state = tmp / "lc.json"
        call_log = tmp / "calls.log"
        write_mock_launchctl(fake_bin, lc_state, call_log)
        fake_lima = write_mock_limactl(fake_bin, call_log, mode="stopped")
        iso_env = make_isolated_env(fake_home, fake_bin)

        for name in ("ctl.sh", "proxy-tunnel.sh", "open-claude-browser.sh"):
            dst = tmp / name
            shutil.copy2(REPO / "host" / name, dst)
            dst.chmod(0o700)
        flag = tmp / ".tunnel-enabled"
        flag.touch(mode=0o600)

        # Missing env.sh
        assert run([str(tmp / "ctl.sh"), "status"], env=iso_env).returncode != 0
        r_tun = run([str(tmp / "proxy-tunnel.sh")], env=iso_env)
        assert r_tun.returncode != 0 and not flag.exists(), "proxy-tunnel.sh must fail closed and clear flag without env.sh"
        assert run([str(tmp / "open-claude-browser.sh"), "--status"], env=iso_env).returncode != 0

        # Incomplete env.sh (missing VM_TUNNEL_PORT): proxy-tunnel.sh must still clear .tunnel-enabled via EXIT trap
        base_env = (REPO / "envs/example/env.sh").read_text(encoding="utf-8")
        incomplete_tun = re.sub(r'^VM_TUNNEL_PORT=.*\n', '', base_env, flags=re.M)
        (tmp / "env.sh").write_text(incomplete_tun, encoding="utf-8")
        flag.touch(mode=0o600)
        r_tun2 = run([str(tmp / "proxy-tunnel.sh")], env=iso_env)
        assert r_tun2.returncode != 0 and not flag.exists(), (
            "proxy-tunnel.sh must clear .tunnel-enabled even when env.sh is missing required vars"
        )

        # Emergency stop safety: vm-stop and tunnel-stop still work even if EGRESS_IP is missing from env.sh
        no_egress = re.sub(r'^EGRESS_IP=.*\n', '', base_env, flags=re.M)
        no_egress = re.sub(r'LIMA_BIN="[^"]*"', f'LIMA_BIN="{fake_lima}"', no_egress)
        (tmp / "env.sh").write_text(no_egress, encoding="utf-8")
        flag.touch(mode=0o600)
        r_stop = run([str(tmp / "ctl.sh"), "vm-stop"], env=iso_env)
        assert r_stop.returncode == 0 and not flag.exists(), f"vm-stop must still work without EGRESS_IP: {r_stop.stderr}"
        assert run([str(tmp / "ctl.sh"), "status"], env=iso_env).returncode != 0, "status must still require EGRESS_IP"

    print("[PASS] missing/incomplete env.sh fail-closed & emergency vm-stop safety")


def test_stop_failure_semantics():
    """Regression suite for shutdown ordering & error propagation (100% isolated)."""
    uid = os.getuid()
    domain = f"gui/{uid}"

    def setup_sandbox(tmp, lima_mode, loaded_agents=(), fail_bootout=()):
        fake_home = tmp / "home"
        fake_home.mkdir(mode=0o700, exist_ok=True)
        fake_bin = tmp / "bin"
        fake_bin.mkdir(mode=0o700, exist_ok=True)
        state_dir = tmp / "state"
        state_dir.mkdir(mode=0o700, exist_ok=True)
        shutil.copy2(REPO / "host/ctl.sh", state_dir / "ctl.sh")
        (state_dir / "ctl.sh").chmod(0o700)

        lc_state = tmp / "lc.json"
        call_log = tmp / "calls.log"
        if call_log.exists():
            call_log.unlink()
        lc_state.write_text(
            json.dumps({
                "loaded": {f"{domain}/{lbl}": {"state": "running"} for lbl in loaded_agents},
                "fail_bootout": list(fail_bootout),
            }),
            encoding="utf-8",
        )
        write_mock_launchctl(fake_bin, lc_state, call_log)
        fake_lima = write_mock_limactl(fake_bin, call_log, mode=lima_mode)

        env_text = (REPO / "envs/example/env.sh").read_text(encoding="utf-8")
        env_text = re.sub(r'ENV_NAME="[^"]*"', 'ENV_NAME="test-iso"', env_text)
        env_text = re.sub(r'LIMA_BIN="[^"]*"', f'LIMA_BIN="{fake_lima}"', env_text)
        env_text = re.sub(r'LIMA_INSTANCE="[^"]*"', 'LIMA_INSTANCE="test-iso"', env_text)
        (state_dir / "env.sh").write_text(env_text, encoding="utf-8")
        return state_dir, call_log, lc_state, make_isolated_env(fake_home, fake_bin)

    for enabled in (False, True):
        with tempfile.TemporaryDirectory(prefix="asvm-bootstrap-") as td:
            state, _, _, env = setup_sandbox(Path(td), "running_stop_fail")
            flag = state / ".tunnel-enabled"
            if enabled:
                flag.touch()
            launch = Path(td) / "bin/launchctl"
            launch.write_text("#!/bin/sh\nexit 17\n")
            result = run([str(state / "ctl.sh"), "tunnel-start"], env=env)
            assert result.returncode == 17 and flag.exists() == enabled

    # Stub guest SSH and the deadline in a disposable controller. Never call real SSH.
    for prior in ("new", "enabled", "running"):
        with tempfile.TemporaryDirectory(prefix="asvm-tunnel-") as td:
            tmp = Path(td)
            state, log, _, env = setup_sandbox(tmp, "running_stop_fail",
                loaded_agents=("local.test-iso.proxy-tunnel",) if prior == "running" else ())
            cfg = tmp / "home/.lima/test-iso/ssh.config"
            cfg.parent.mkdir(parents=True)
            cfg.touch()
            flag = state / ".tunnel-enabled"
            if prior == "enabled":
                flag.touch()
            ctl = state / "ctl.sh"
            source = ctl.read_text().replace("/usr/bin/ssh -nT", "mock-ssh -nT").replace(
                "deadline=$(($(date +%s) + 30))", "deadline=0")
            assert "/usr/bin/ssh -nT" not in source and "mock-ssh -nT" in source
            ctl.write_text(source)
            ssh = tmp / "bin/mock-ssh"
            ssh.write_text('#!/bin/sh\nfor arg do :; done\n[ "$arg" = true ]\n')
            ssh.chmod(0o700)
            result = run([str(ctl), "vm-start"], env=env)
            assert result.returncode == 1 and "Timed out waiting for the VM reverse tunnel" in result.stderr, result.stderr
            assert flag.exists() == (prior != "new")
            assert ("launchctl bootout" in log.read_text()) == (prior == "new")

    # Case A: vm-stop cuts tunnel strictly BEFORE limactl stop, continues vm bootout after stop fails, returns rc=1
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-stopA-") as td:
        state_dir, call_log, lc_state, iso_env = setup_sandbox(
            Path(td),
            lima_mode="running_stop_fail",
            loaded_agents=("local.test-iso.proxy-tunnel", "local.test-iso.vm"),
        )
        flag = state_dir / ".tunnel-enabled"
        flag.touch(mode=0o600)
        r = run([str(state_dir / "ctl.sh"), "vm-stop"], env=iso_env)
        assert r.returncode == 1 and "simulated lima stop error" in r.stderr
        assert not flag.exists()
        calls = call_log.read_text(encoding="utf-8").splitlines()
        idx_tun = next(i for i, c in enumerate(calls) if f"launchctl bootout {domain}/local.test-iso.proxy-tunnel" in c)
        idx_stop = next(i for i, c in enumerate(calls) if c.startswith("limactl stop "))
        idx_vm = next(i for i, c in enumerate(calls) if f"launchctl bootout {domain}/local.test-iso.vm" in c)
        assert idx_tun < idx_stop < idx_vm, f"unexpected stop call order: {calls}"
        assert json.loads(lc_state.read_text(encoding="utf-8"))["loaded"] == {}

    # Case B: vm-stop preserves vm_state stderr and rc=1 while still unloading tunnel & vm agents
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-stopB-") as td:
        state_dir, _, lc_state, iso_env = setup_sandbox(
            Path(td),
            lima_mode="list_fail",
            loaded_agents=("local.test-iso.proxy-tunnel", "local.test-iso.vm"),
        )
        flag = state_dir / ".tunnel-enabled"
        flag.touch(mode=0o600)
        r = run([str(state_dir / "ctl.sh"), "vm-stop"], env=iso_env)
        assert r.returncode == 1 and "simulated lima list failure" in r.stderr
        assert not flag.exists()
        assert json.loads(lc_state.read_text(encoding="utf-8"))["loaded"] == {}

    # Case C: tunnel_stop MUST propagate rm failure (never masked by subsequent launchctl print)
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-stopC-") as td:
        state_dir, _, _, iso_env = setup_sandbox(Path(td), lima_mode="stopped", loaded_agents=())
        flag = state_dir / ".tunnel-enabled"
        flag.touch(mode=0o600)
        state_dir.chmod(0o500)
        try:
            r_ts = run([str(state_dir / "ctl.sh"), "tunnel-stop"], env=iso_env)
            r_vs = run([str(state_dir / "ctl.sh"), "vm-stop"], env=iso_env)
        finally:
            state_dir.chmod(0o700)
        assert r_ts.returncode != 0, "tunnel-stop must fail when .tunnel-enabled cannot be removed"
        assert r_vs.returncode != 0, "vm-stop must fail when tunnel_stop cannot remove .tunnel-enabled"

    # Case D: vm-stop continues remaining cleanup and returns rc=1 when bootout fails; removed subcommands exit 64
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-stopD-") as td:
        state_dir, _, lc_state, iso_env = setup_sandbox(
            Path(td),
            lima_mode="stopped",
            loaded_agents=("local.test-iso.proxy-tunnel", "local.test-iso.vm"),
            fail_bootout=("local.test-iso.proxy-tunnel",),
        )
        flag = state_dir / ".tunnel-enabled"
        flag.touch(mode=0o600)
        r = run([str(state_dir / "ctl.sh"), "vm-stop"], env=iso_env)
        assert r.returncode == 1 and not flag.exists(), "vm-stop must propagate tunnel bootout error and still clear flag"
        remaining = json.loads(lc_state.read_text(encoding="utf-8"))["loaded"]
        assert f"{domain}/local.test-iso.vm" not in remaining, "vm-stop must still bootout VM after tunnel bootout error"
        for removed_cmd in ("schedule-gate", "schedule-status", "schedule-reconcile", "override"):
            r_old = run([str(state_dir / "ctl.sh"), removed_cmd], env=iso_env)
            assert r_old.returncode == 64 and "Usage:" in r_old.stderr, f"removed subcommand {removed_cmd} expected rc=64"

    # Case E: hung limactl stop is bounded by timeout, still boots out VM agent, and releases lifecycle lock
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-stopE-") as td:
        state_dir, call_log, lc_state, iso_env = setup_sandbox(
            Path(td),
            lima_mode="stopped",
            loaded_agents=("local.test-iso.proxy-tunnel", "local.test-iso.vm"),
        )
        slow_lima = Path(td) / "bin/fake-limactl"
        slow_lima.write_text(
            f"""#!/usr/bin/env python3
from pathlib import Path
import sys, time
log_path = Path({str(call_log)!r})
args = sys.argv[1:]
with log_path.open("a", encoding="utf-8") as fh:
    fh.write("limactl " + " ".join(args) + "\\n")
if args[:1] == ["list"]:
    print("Running")
    sys.exit(0)
if args[:1] == ["stop"]:
    time.sleep(10)
    sys.exit(0)
sys.exit(1)
""",
            encoding="utf-8",
        )
        slow_lima.chmod(0o700)
        flag = state_dir / ".tunnel-enabled"
        flag.touch(mode=0o600)
        t0 = time.monotonic()
        r = run(
            [str(state_dir / "ctl.sh"), "vm-stop"],
            env={**iso_env, "SANDBOX_LIMA_STOP_TIMEOUT": "0.3"},
        )
        elapsed = time.monotonic() - t0
        assert r.returncode == 1 and "Timed out waiting" in r.stderr and elapsed < 4.5, (
            f"bounded limactl stop failed: rc={r.returncode} elapsed={elapsed:.2f}s err={r.stderr}"
        )
        assert not flag.exists()
        assert json.loads(lc_state.read_text(encoding="utf-8"))["loaded"] == {}, (
            "vm-stop must still bootout VM LaunchAgent after bounded limactl stop timeout"
        )

    print("[PASS] stop failure semantics (tunnel-first ordering, vm_state/bootout/rm/timeout propagation, removed subcommands)")


def test_env_yaml_guest_consistency():
    checked_envs = 0
    for env_sh in sorted(REPO.glob("envs/*/env.sh")):
        cfg = parse_env_sh(env_sh)
        yaml_path = env_sh.parent / f"{cfg['LIMA_INSTANCE']}.yaml"
        assert yaml_path.is_file(), f"missing Lima YAML for {env_sh}: {yaml_path}"
        lima_yaml = yaml_path.read_text(encoding="utf-8")
        assert f"timezone: {cfg['EGRESS_TZ']}" in lima_yaml
        assert f"localPort: {cfg['SSH_LOCAL_PORT']}" in lima_yaml
        if "ORCA_PORT" in cfg:  # Existing local profiles retain their original loopback forward.
            assert f"guestPort: {cfg['ORCA_PORT']}" in lima_yaml
            assert f"hostPort: {cfg['ORCA_PORT']}" in lima_yaml
        elif env_sh.parent.name == "example":
            assert "guestPort:" not in lima_yaml
        assert f"tcp dport {cfg['VM_TUNNEL_PORT']}" in lima_yaml

        guest_dir = REPO / "templates/guest" / cfg["ENV_NAME"]
        if guest_dir.is_dir():
            browser_sh = (guest_dir / "claude-browser-session.sh").read_text(encoding="utf-8")
            assert f"127.0.0.1:{cfg['BROWSER_VNC_PORT']}" in browser_sh
            assert f"TZ={cfg['EGRESS_TZ']}" in browser_sh
            mount_sh = (guest_dir / "mount-agentspeed-claude-projects.sh").read_text(encoding="utf-8")
            assert f"u:{cfg['GUEST_UID']}:" in mount_sh
        checked_envs += 1
    assert checked_envs >= 1, "expected at least one env profile to validate"

    # Validate reference guest template security invariants unconditionally (even without local private envs)
    ref_guest = REPO / "templates/guest/claude-review"
    assert "ExecStart" not in (ref_guest / "orca-serve.service").read_text(encoding="utf-8")
    assert "AllowTcpForwarding no" in (ref_guest / "90-agentspeed.conf").read_text(encoding="utf-8")
    assert "setpriv --no-new-privs" in (ref_guest / "agentspeed-nnp-exec").read_text(encoding="utf-8")
    assert "ro,nosuid,nodev,noexec" in (ref_guest / "mount-agentspeed-claude-projects.sh").read_text(encoding="utf-8")
    print(f"[PASS] env.sh <-> Lima YAML <-> guest assets consistency ({checked_envs} env(s))")


def isolated_controller(source, sock):
    default = 'f"/var/run/clash-verge-service/users/{os.getuid()}/verge-mihomo.sock"'
    assert source.count(default) == 1, "Could not isolate the default controller"
    return source.replace(default, repr(str(sock)))


def test_clash_first_hop_offline():
    """Offline mock Unix-socket tests for clash_first_hop_status() embedded in host/ctl.sh (isolated HOME)."""
    ctl_text = (REPO / "host/ctl.sh").read_text(encoding="utf-8")
    m = re.search(
        r"clash_first_hop_status\(\)\s*\{\s*/usr/bin/python3 -I - \"\$vds_ip\" \"\$status_format\" <<'PY'\n(.*?)\nPY\n\}",
        ctl_text,
        re.S,
    )
    assert m, "Could not locate clash_first_hop_status() Python block in host/ctl.sh"
    script_src = m.group(1)

    class UnixServer(socketserver.UnixStreamServer):
        allow_reuse_address = True

    def run_case(responses, expect_rc, label, expected_checks):
        with tempfile.TemporaryDirectory(prefix="clash-mock-") as td:
            sock_path = os.path.join(td, "mock.sock")
            patched_src = isolated_controller(script_src, sock_path)
            seen_auth = []

            class Handler(BaseHTTPRequestHandler):
                def do_GET(self):
                    if self.headers.get("Authorization"):
                        seen_auth.append(self.headers.get("Authorization"))
                    body = json.dumps(responses[self.path]).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def log_message(self, *_args):
                    pass

            srv = UnixServer(sock_path, Handler)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                iso_env = make_isolated_env(td)
                r = run([sys.executable, "-I", "-", "203.0.113.10"], input=patched_src, env=iso_env)
                assert not seen_auth, "Isolated Clash mock unexpectedly read host Clash secret!"
                assert r.returncode == expect_rc, (
                    f"Clash mock {label}: expected rc={expect_rc}, got {r.returncode}\nout={r.stdout}\nerr={r.stderr}"
                )
                records = run([sys.executable, "-I", "-", "203.0.113.10", "records"], input=patched_src, env=iso_env)
                assert records.returncode == expect_rc and records.stdout.startswith("clash\t"), records.stderr
                data = json.loads(records.stdout.split("\t", 1)[1])
                assert (data["clash_rules"]["status"], data["clash_connections"]["status"]) == expected_checks, data
            finally:
                srv.shutdown()
                srv.server_close()

    good_proxies = {
        "EntryGroup": {"type": "Fallback", "now": "US-Node-1"},
        "US-Node-1": {"type": "Shadowsocks"},
        "DIRECT": {"type": "Direct"},
    }
    good_rules = {
        "rules": [
            {"type": "DOMAIN", "payload": "example.com", "proxy": "DIRECT"},
            {"type": "IP-CIDR", "payload": "203.0.113.10/32,no-resolve", "proxy": "EntryGroup"},
            {"type": "MATCH", "payload": "", "proxy": "DIRECT"},
        ]
    }
    good_conns = {
        "connections": [
            {"metadata": {"destinationIP": "203.0.113.10"}, "chains": ["US-Node-1", "EntryGroup"]}
        ]
    }

    run_case({"/configs": {"mode": "rule"}, "/rules": good_rules, "/proxies": {"proxies": good_proxies}, "/connections": good_conns}, 0, "healthy rule + active proxy chain", ("pass", "pass"))
    run_case({"/configs": {"mode": "rule"}, "/rules": good_rules, "/proxies": {"proxies": good_proxies}, "/connections": {"connections": []}}, 0, "healthy rule + idle", ("pass", "not_run"))
    run_case({"/configs": {"mode": "direct"}, "/rules": good_rules, "/proxies": {"proxies": good_proxies}, "/connections": good_conns}, 1, "mode=direct fails", ("fail", "pass"))
    run_case({"/configs": {"mode": "rule"}, "/rules": {"rules": [{"type": "MATCH", "payload": "", "proxy": "EntryGroup"}]}, "/proxies": {"proxies": good_proxies}, "/connections": good_conns}, 1, "MATCH preemption fails", ("fail", "pass"))
    run_case({"/configs": {"mode": "rule"}, "/rules": good_rules, "/proxies": {"proxies": good_proxies}, "/connections": {"connections": [{"metadata": {"destinationIP": "203.0.113.10"}, "chains": ["DIRECT"]}]}}, 1, "active DIRECT connection fails", ("pass", "fail"))
    run_case({"/configs": {"mode": "rule"}, "/rules": good_rules, "/proxies": {"proxies": {**good_proxies, "US-Node-1": {"type": None}}}, "/connections": good_conns}, 1, "null proxy.type fails", ("fail", "unknown"))
    print("[PASS] clash_first_hop_status() isolated offline mock suite (6 cases + zero host secret leak)")


def guest_cli_fixture(source, content):
    guard = source.split("claude_guard='", 1)[1].split("'\n\nvm_services_status", 1)[0]
    digest = "50c305fcb8912851ce774429131d94ed6f84edbe3d8d0ed7a59dade5d893acc0"
    assert digest in guard
    return source.replace("""'"$claude_guard"'""", guard.replace(digest, sha256(content).hexdigest()))


def test_environment_readiness():
    """Exercise the deployed command with isolated host probes, SSH, and public egress."""
    with tempfile.TemporaryDirectory(prefix="asvm-ready-") as td:
        root = Path(td)
        state_dir = root / "deployed state"
        home = root / "home"
        mock_bin = root / "bin"
        instance = root / "lima" / "fixture"
        runtime_bin = home / "service PATH"
        for path in (state_dir, mock_bin, instance, runtime_bin):
            path.mkdir(parents=True, mode=0o700)
        (instance / "lima.yaml").write_text("mounts: []\n")
        calls = root / "calls"
        mode = root / "mode.json"
        lock = state_dir / ".vm-lifecycle.lock"
        history = state_dir / ".dashboard-egress-last.json"
        history.write_text("unchanged")
        history_before = history.stat()
        ip = "203.0.113.10"
        timezone = "UTC"
        user = "fixture-guest"
        node = "FixturePrivateNode"
        raw_error = "RAW_FIXTURE_STDERR"
        config = {
            "ENV_NAME": "fixture", "LIMA_BIN": mock_bin / "limactl", "LIMA_HOME": instance.parent,
            "LIMA_INSTANCE": instance.name, "SSH_HOST": "lima-fixture",
            "GUEST_USER": user, "GUEST_UID": "1000", "HOST_PROXY_PORT": "17997",
            "VM_TUNNEL_PORT": "17998", "EGRESS_IP": ip, "EGRESS_TZ": timezone,
            "DASHBOARD_IP_REPUTATION_SOURCE": "fuckclaude",
        }
        env_file = state_dir / "env.sh"
        profile = "".join(f"{name}={shlex.quote(str(value))}\n" for name, value in config.items())
        env = make_isolated_env(home, mock_bin, extra={"EGRESS_TZ": timezone})

        answers = {
            "/configs": {"mode": "rule"},
            "/rules": {"rules": [{"type": "IP-CIDR", "payload": f"{ip}/32,no-resolve", "proxy": node}]},
            "/proxies": {"proxies": {node: {"type": "Shadowsocks"}, "DIRECT": {"type": "Direct"}}},
            "/connections": {"connections": [{"metadata": {"destinationIP": ip}, "chains": [node]}]},
        }
        sock = root / "mock.sock"

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps(answers[self.path]).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        server = socketserver.UnixStreamServer(str(sock), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        ctl_source = (REPO / "host/ctl.sh").read_text()
        reviewer = root / "reviewer.py"
        executable = runtime_bin / "real-binary"
        executable.write_text(f"#!/bin/sh\necho forbidden-execution >> {shlex.quote(str(calls))}\n")
        executable.chmod(0o700)
        reviewer_source = guest_cli_fixture(ctl_source, executable.read_bytes()).split('REVIEWER_PY = r"""\n', 1)[1].split('\n"""', 1)[0]
        # Record forbidden filesystem attempts even if a collector catches the error.
        guard = f'''
import builtins
import os
from pathlib import Path
def guarded(operation):
    def call(path, *args, **kwargs):
        if not isinstance(path, int) and any(part in (".claude", ".credentials.json", ".claude.json")
                                              for part in Path(path).parts):
            with open({str(calls)!r}, "a") as handle:
                handle.write("forbidden-filesystem-access\\n")
            raise AssertionError("forbidden path")
        return operation(path, *args, **kwargs)
    return call
for name in ("stat", "lstat", "readlink", "access", "open"):
    setattr(os, name, guarded(getattr(os, name)))
builtins.open = guarded(builtins.open)
'''
        reviewer.write_text(guard + reviewer_source.replace('f"/usr/local/bin:/home/{guest_user}/.local/bin"', repr(str(runtime_bin))))
        ctl_source = isolated_controller(ctl_source, sock)
        ctl_source = ctl_source.replace("/usr/bin/nc", shlex.quote(str(mock_bin / "nc")))
        ctl_source = ctl_source.replace("/usr/bin/ssh", shlex.quote(str(mock_bin / "ssh")))
        browser_source = (REPO / "host/open-claude-browser.sh").read_text().replace(
            "'/usr/bin/ssh'", repr(str(mock_bin / "ssh")),
        )
        panel_source = (REPO / "host/status-panel.py").read_text()
        ctl = state_dir / "ctl.sh"
        for name, source in (("ctl.sh", ctl_source), ("open-claude-browser.sh", browser_source),
                             ("status-panel.py", panel_source)):
            (state_dir / name).write_text(source)
            (state_dir / name).chmod(0o700)
        asvm = mock_bin / "asvm"
        asvm.write_text((REPO / "templates/asvm.sh.tmpl").read_text().replace("__ASVM_CTL__", shlex.quote(str(ctl))))
        asvm.chmod(0o700)

        mock = root / "mock"
        mock.write_text(f"""#!{sys.executable}
import json, os, shlex, subprocess, sys, time
from pathlib import Path

mode = json.loads(Path({str(mode)!r}).read_text())
calls = Path({str(calls)!r})
tool = Path(sys.argv[0]).name
print({raw_error!r}, file=sys.stderr)
if tool == "limactl":
    print(mode.get("vm", "Running"))
elif tool == "launchctl":
    print("\\tstate = running")
elif tool == "nc":
    sys.exit(int(mode.get("proxy_down", False)))
elif tool == "systemctl":
    assert "--user" in sys.argv and "show-environment" in sys.argv, sys.argv
elif tool == "ss":
    assert sys.argv[1:] == ["-H", "-ltn", "src 127.0.0.1 and sport = :17998"], sys.argv
    if mode.get("listener", True):
        print("LISTEN")
elif tool == "ssh":
    command = sys.argv[-1]
    if "-t" in sys.argv:
        assert "ForwardAgent=no" in sys.argv and "ClearAllForwardings=yes" in sys.argv
        assert "sudo -n -H -u reviewer -- /usr/bin/env -i" in command
        assert "os.execve(cli[1]" in command and 'cli = verified_cli("reviewer")' in command
        assert "DISABLE_UPDATES=1 DISABLE_AUTOUPDATER=1" in command and "LANG=en_US.UTF-8" in command
        payload = shlex.split(command)[-1]
        compile(payload, "<guest launcher>", "exec")
        if mode.get("replaced"):
            payload = payload.replace('f"/usr/local/bin:/home/{{guest_user}}/.local/bin"', repr({str(runtime_bin)!r}))
            payload = payload.replace('os.chdir("/home/reviewer")', 'pass')
            os.execve = lambda *_: sys.exit(90)
            exec(payload)
        with calls.open("a") as handle:
            handle.write("interactive\\n")
    elif command == "egress":
        assert sys.argv[-2].endswith("/.local/bin/claude-browser-session.sh"), sys.argv
        with calls.open("a") as handle:
            handle.write("egress\\n")
        if mode.get("egress") == "timeout":
            sys.exit(28)
        if mode.get("egress") == "stall":
            time.sleep(30)
        if mode.get("epoch_at") == "egress":
            Path({str(lock)!r}).write_text("2\\n")
        print(json.dumps({{"ip": mode.get("actual_ip", {ip!r}), "timezone": mode.get("actual_tz", {timezone!r})}}))
    else:
        assert "stage='guest'" in command and 'ss -H -ltn' in command, command
        assert not any(domain in command for domain in ("1.1.1.1", "https://", "--status-record")), command
        with calls.open("a") as handle:
            handle.write("guest\\n")
        if mode.get("stall_guest"):
            time.sleep(30)
        tunnel_script = command.split("\\n    service_state()", 1)[0] + '\\nexit "$rc"'
        tunnel = subprocess.run(["/bin/sh", "-c", tunnel_script], capture_output=True, text=True)
        print(tunnel.stdout, end="")
        for name in ("nftables.service", "systemd-networkd.service", "mihomo.service",
                     "firewall"):
            print(f"check\\t{{name}}\\tpass\\t{raw_error}\\t")
        for name in ("guest_tz", "guest_locale", "dns_isolation", "ipv6_isolation",
                     "systemd_hardening", "claude_env_hygiene"):
            if name != mode.get("missing_check"):
                print(f'extra\\t{{name}}\\t{{{{"status":"pass"}}}}')
        print('extra\\tguest_mounts\\t{{"readable":true,"mounts":[]}}')
        reviewer = subprocess.check_output([sys.executable, "-I", {str(reviewer)!r}, "0", {user!r}, "guest"], text=True)
        binary = json.loads(reviewer.split("REVIEWER_JSON:", 1)[1])["claude_binary"]
        print("extra\\tclaude_binary\\t" + json.dumps({{"status": binary}}))
        if mode.get("epoch_at") == "guest":
            Path({str(lock)!r}).write_text("2\\n")
        sys.exit(mode.get("ssh_rc", tunnel.returncode))
else:
    raise AssertionError(sys.argv)
""")
        mock.chmod(0o700)
        for name in ("limactl", "launchctl", "nc", "ss", "ssh", "systemctl"):
            (mock_bin / name).symlink_to(mock)
        binary = runtime_bin / "claude"
        case_count = 0

        def check(blocker=None, *, expected_calls=(), argv=None, text=False, egress_status="skipped", **settings):
            nonlocal case_count
            case_count += 1
            calls.write_text("")
            mode.write_text(json.dumps(settings))
            if argv is None:
                argv = [str(ctl), "ready"] + ([] if text else ["--json"])
            result = run(argv, env=env, timeout=10)
            assert result.returncode == int(blocker is not None), (argv, settings, result)
            assert calls.read_text().splitlines() == list(expected_calls), (settings, calls.read_text())
            assert result.stderr == "", result
            for value in (ip, "203.0.113.11", timezone, "Europe/Paris", user, config["SSH_HOST"],
                          str(state_dir), str(home), node, raw_error):
                assert value not in result.stdout, result
            if text:
                assert "ready: " + ("yes" if blocker is None else "no") in result.stdout, result
                assert "egress: " + egress_status in result.stdout, result
                if blocker:
                    assert blocker in result.stdout, result
                return
            data = json.loads(result.stdout)
            assert set(data) == {"ready", "blockers", "checked_at", "schema_version", "egress", "checks", "unverified"}
            assert data["schema_version"] == 1 and data["checked_at"].endswith("+00:00"), data
            assert data["ready"] is (blocker is None), data
            assert data["blockers"] == ([blocker] if blocker else []), data
            assert len(data["checks"]) == 19 and not {"browser", "guest_fonts"} & data["checks"].keys(), data
            assert set(data["checks"].values()) <= {"pass", "fail", "unknown", "stopped", "not_run", "skipped"}, data
            assert data["unverified"] == ["claude_auth", "claude_quota_or_rate_limit", "firewall_fault_drill"]
            egress = data["egress"]
            assert set(egress) == {"checked", "expected_matched", "status", "reason"}, egress
            assert egress["status"] == egress_status, egress
            assert egress["checked"] is ("egress" in expected_calls), egress
            assert egress["expected_matched"] is (None if egress_status == "skipped" else egress_status == "pass")
            return data

        guest_only = ("guest",)
        both = ("guest", "egress")
        try:
            check("config_missing")
            env_file.write_text(profile.replace(f"EGRESS_TZ={timezone}\n", ""))
            check("config_invalid")
            env_file.write_text(f"printf '%s\\n' {raw_error} >&2\n" + profile)
            for argv in ([ctl, "ready", "--unexpected"], [asvm, "--ready", "--unexpected"],
                         [asvm, "--ready", "--json", "extra"], [asvm, "--status", "--json"],
                         [asvm, "--unexpected"]):
                invalid = run(argv, env=env, timeout=10)
                case_count += 1
                assert invalid.returncode == 64 and not invalid.stdout and "Usage:" in invalid.stderr, invalid

            check("vm_stopped", vm="Stopped")
            with lock.open("w") as handle:
                handle.write("1\n")
                handle.flush()
                fcntl.flock(handle, fcntl.LOCK_EX)
                check("lifecycle_busy")
            lock.write_text("invalid\n")
            check("lifecycle_unavailable")
            lock.write_text("1\n")
            check("host_proxy_fail", proxy_down=True, text=True)
            answers["/configs"]["mode"] = "direct"
            check("clash_rules_fail")
            answers["/configs"]["mode"] = "rule"
            answers["/connections"]["connections"][0]["chains"] = ["DIRECT"]
            check("clash_connections_fail")
            answers["/connections"]["connections"][0]["chains"] = [node]
            answers["/connections"]["connections"].append(None)
            check("clash_connections_unknown")
            answers["/connections"]["connections"].pop()

            check("claude_binary_missing", expected_calls=guest_only)
            binary.mkdir()
            check("claude_binary_missing", expected_calls=guest_only)
            binary.rmdir()
            binary.symlink_to("absent")
            check("claude_binary_missing", expected_calls=guest_only)
            binary.unlink()
            binary.symlink_to(home / ".claude" / ".credentials.json")
            check("claude_binary_unknown", expected_calls=guest_only)
            binary.unlink()
            shutil.copyfile(executable, binary)
            binary.chmod(0o600)
            check("claude_binary_missing", expected_calls=guest_only)
            binary.chmod(0o700)
            binary.write_text("2.1.341")
            check("claude_binary_missing", expected_calls=guest_only)
            shutil.copyfile(executable, binary)
            success = check(expected_calls=both, egress_status="pass")
            assert set(success["checks"].values()) == {"pass"}, success
            pinned_profile = profile + f'FIRST_HOP_SHA256={sha256(node.encode("utf-8")).hexdigest()}\n'
            env_file.write_text(pinned_profile)
            env["FIRST_HOP_SHA256"] = "0" * 64
            check(expected_calls=both, egress_status="pass")
            other_node = "FixtureOtherNode"
            answers["/proxies"]["proxies"][other_node] = {"type": "Shadowsocks"}
            answers["/rules"]["rules"][0]["proxy"] = other_node
            answers["/connections"]["connections"][0]["chains"] = [other_node]
            check("clash_rules_fail")
            env_file.write_text(profile)
            check(expected_calls=both, egress_status="pass")
            env_file.write_text(pinned_profile)
            answers["/rules"]["rules"][0]["proxy"] = node
            answers["/connections"]["connections"][0]["chains"] = [node]
            check(expected_calls=both, egress_status="pass")
            env_file.write_text(profile)
            del env["FIRST_HOP_SHA256"]
            binary.unlink()
            binary.symlink_to("real-binary")
            check(expected_calls=both, egress_status="pass", argv=[str(asvm), "--ready", "--json"])
            check(expected_calls=both, egress_status="pass", argv=[str(asvm), "--ready"], text=True)
            env_file.write_text(profile.replace("GUEST_USER=" + user, "GUEST_USER=reviewer"))
            for settings, expected in (({"vm": "Stopped"}, []), ({"actual_tz": "Europe/Paris"}, list(both)),
                                       ({"replaced": True}, list(both)), ({}, [*both, "interactive"])):
                calls.write_text("")
                mode.write_text(json.dumps(settings))
                result = run([str(ctl), "claude"], env=env, timeout=10)
                assert result.returncode == int(bool(settings)), result
                assert calls.read_text().splitlines() == expected, (settings, calls.read_text())
            env_file.write_text(profile)

            answers["/connections"]["connections"] = []
            idle = check(expected_calls=both, egress_status="pass")
            assert idle["checks"]["clash_connections"] == "not_run", idle
            check("guest_tz_unknown", expected_calls=guest_only, missing_check="guest_tz")
            check("tunnel_listener_fail", expected_calls=guest_only, listener=False)
            check("collector_failed", expected_calls=guest_only, ssh_rc=255)
            check("lifecycle_stale", expected_calls=guest_only, epoch_at="guest")
            lock.write_text("1\n")
            check("lifecycle_stale", expected_calls=both, egress_status="pass", epoch_at="egress")
            check("egress_mismatch", expected_calls=both, egress_status="fail", actual_ip="203.0.113.11")
            check("egress_mismatch", expected_calls=both, egress_status="fail", actual_tz="Europe/Paris")
            check("egress_failed", expected_calls=both, egress_status="unknown", egress="timeout")
            (state_dir / "status-panel.py").write_text(
                panel_source.replace('("guest", READY_GUEST_CHECKS, 45)', '("guest", READY_GUEST_CHECKS, 2)')
                .replace("timeout=22, env=env", "timeout=2, env=env")
            )
            check("collector_timeout", expected_calls=guest_only, stall_guest=True)
            check("egress_failed", expected_calls=both, egress_status="unknown", egress="stall")
            after = history.stat()
            assert (after.st_atime_ns, after.st_mtime_ns) == (history_before.st_atime_ns, history_before.st_mtime_ns)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
    print(f"[PASS] Environment readiness ({case_count} isolated CLI cases, real Clash parser and PATH resolution)")


def test_shared_console_artifact():
    """Both launchers serve the shipped app without Node or a frontend dev server."""
    template = (REPO / "host/status-panel.html").read_bytes()
    with tempfile.TemporaryDirectory(prefix="sandbox-console-") as td:
        home = Path(td).resolve()
        env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
        deployed = home / "standalone"
        deployed.mkdir(mode=0o700)
        (deployed / "env.sh").touch(mode=0o600)
        for name in ("status-panel.py", "status-panel.html"):
            shutil.copy2(REPO / "host" / name, deployed / name)
        for mode, command in (
            ("console", [REPO / "setup", "web", "--no-open"]),
            ("control", [sys.executable, "-I", deployed / "status-panel.py", "--no-open", deployed]),
            ("readonly", [sys.executable, "-I", REPO / "host/status-panel.py", "--no-open", deployed]),
        ):
            proc = subprocess.Popen(command, cwd=home, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                address = urlsplit(proc.stdout.readline().decode().strip())
                assert address.hostname == "127.0.0.1" and address.port, mode
                conn = HTTPConnection(address.hostname, address.port, timeout=5)
                try:
                    conn.request("GET", "/")
                    response = conn.getresponse()
                    page = response.read()
                    assert response.status == 200, mode
                    script = re.search(rb'<script nonce="([\w-]+)">', page)
                    assert script, f"{mode} did not serve the inline app with a nonce"
                    nonce = script[1]
                    policy = response.getheader("Content-Security-Policy")
                    for directive in ("script-src", "style-src"):
                        assert f"{directive} 'nonce-{nonce.decode()}'" in policy, mode
                    expected = template.replace(b"__PANEL_MODE__", mode.encode()).replace(b"__PANEL_NONCE__", nonce)
                    assert page == expected, mode
                    if mode == "console":
                        assert address.fragment.startswith("write=") and address.fragment[6:].encode() not in page
                    else:
                        assert not address.fragment, mode
                finally:
                    conn.close()
            finally:
                proc.terminate()
                proc.communicate(timeout=6)
    print("[PASS] shared HTML and nonce policy for setup, deployed control, and read-only preview")


def test_dashboard_local_request_boundary():
    packed = run([sys.executable, "-I", str(REPO / "host/status-panel.py"), "--pack", "stopped-test"],
                 input="check\tvm\tstopped\tStopped\t\ncheck\ttunnel_agent\tfail\tnot running\t\n")
    assert packed.returncode == 0, packed.stderr
    checks = json.loads(packed.stdout)["checks"]
    assert checks["tunnel_agent"]["status"] == "info" and checks["firewall"]["status"] == "not_run", checks

    with tempfile.TemporaryDirectory(prefix="sandbox-panel-") as td:
        tmp = Path(td)
        for name in ("status-panel.py", "status-panel.html"):
            shutil.copy2(REPO / "host" / name, tmp / name)
        (tmp / "env.sh").touch()
        for name, result in (
            ("ctl.sh", '{"environment":"test","checks":{"vm":{"status":"pass","value":"Running"}}}'),
            ("open-claude-browser.sh", '{"status":"pass","actual":{"ip":"203.0.113.1"}}'),
        ):
            fixture = tmp / name
            fixture.write_text(f"#!/bin/sh\nprintf '%s\\n' '{result}'\n")
            fixture.chmod(0o700)

        server = subprocess.Popen(
            [sys.executable, str(tmp / "status-panel.py"), "--no-open", "--write-token-file", str(tmp / "key"), str(tmp)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            origin = server.stdout.readline().strip()
            assert origin.startswith("http://127.0.0.1:"), "Panel did not bind to loopback"

            def request(method, path, headers=None):
                conn = HTTPConnection(urlsplit(origin).netloc, timeout=4)
                try:
                    conn.request(method, path, headers=headers or {})
                    response = conn.getresponse()
                    return response.status, response.read().decode()
                finally:
                    conn.close()

            status, page = request("GET", "/")
            assert status == 200 and "状态面板" in page
            assert request("GET", "/api/egress")[0] == 404
            assert request("POST", "/api/egress", {"Origin": "https://example.com"})[0] == 403
            assert request("POST", "/api/egress", {"Origin": origin})[0] == 403
            assert request("GET", "/", {"Host": "example.com"})[0] == 403
            nonce = re.search(r'<script nonce="([\w-]+)">', page).group(1)
            headers = {"Origin": origin, "X-Panel-Nonce": nonce}
            snapshot = json.loads(request("POST", "/api/status", headers)[1])
            assert snapshot["environment"] == "test" and snapshot["panel"]["auto_egress"]
            assert "last_egress" not in snapshot
            assert request("POST", "/api/egress/auto/off", headers)[0] == 403
            assert json.loads(request("POST", "/api/egress", headers)[1])["status"] == "pass"
            assert not (tmp / ".dashboard-egress-last.json").exists()
            control = {**headers, "X-Panel-Write-Token": (tmp / "key").read_text().strip()}
            assert request("POST", "/api/egress/auto/off", control)[0] == 200
            sample = json.loads(request("POST", "/api/egress", control)[1])
            snapshot = json.loads(request("POST", "/api/status", headers)[1])
            assert not snapshot["panel"]["auto_egress"] and snapshot["last_egress"] == sample
            assert request("POST", "/api/egress/auto/on", control)[0] == 200
            (tmp / ".dashboard-egress-last.json").write_text("broken")
            assert "last_egress" not in json.loads(request("POST", "/api/status", headers)[1])
        finally:
            server.terminate()
            server.communicate(timeout=5)

    print("[PASS] dashboard loopback, origin, and explicit probe boundaries")


def test_no_secrets_in_repo():
    # 1. Scan the repo tree FIRST before ANY repo file is opened by any test (including sync-guest.sh below)
    hit, checked = scan_tree_for_secrets(REPO)
    assert hit is None, f"Secret scan violation: {hit}"

    # 2. Self-check scanner against synthetic filenames/paths, JSON/YAML block secrets (incl. inline comments & hyphenated keys),
    # symlinks, unreadable forbidden dirs, and unreadable ordinary dirs (os.walk onerror).
    assert scan_path_for_secrets("etc/sing-box/config.json") is not None
    assert scan_path_for_secrets("etc/mihomo/config.yaml") is not None
    assert scan_path_for_secrets("keys/custom_ed25519") is not None
    assert scan_path_for_secrets("keys/custom_ed25519.pub") is None
    sample_json_secret = '{"' + "pass" + 'word": "synthetic' + 'value123"}'
    sample_yaml_blk = "private_" + "key: | # inline comment\n  syntheticblockbody\n"
    sample_hyphen = "private-" + "key: syntheticvalue123\n"
    assert scan_path_for_secrets("foo.json", sample_json_secret) is not None
    assert scan_path_for_secrets("foo.yaml", sample_yaml_blk) is not None
    assert scan_path_for_secrets("foo.yaml", sample_hyphen) is not None
    assert scan_path_for_secrets("foo.sh", 'print(f"One-time VNC password: {password}")') is None

    # 3. Verify production sync-guest.sh staged secret scanner also catches commented YAML block scalar & hyphenated keys
    sync_text = (REPO / "bin/sync-guest.sh").read_text(encoding="utf-8")
    m_sync = re.search(r"/usr/bin/python3 -I - \"\$tmpdir\" <<'PY'\n(.*?)\nPY", sync_text, re.S)
    assert m_sync, "Could not locate staged scanner in bin/sync-guest.sh"
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-syncscan-") as td:
        (Path(td) / "probe.yaml").write_text(sample_yaml_blk, encoding="utf-8")
        r = run([sys.executable, "-I", "-", td], input=m_sync.group(1))
        assert r.returncode != 0, "sync-guest.sh scanner must reject commented YAML block-scalar secret"

    # 4. Verify scan_tree_for_secrets rejects unreadable dirs, forbidden dirs/paths, and symlinks BEFORE reading
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-scan-") as td:
        root = Path(td)
        # Unreadable forbidden dir (chmod 0000 etc/sing-box)
        bad_dir = root / "etc/sing-box"
        bad_dir.mkdir(parents=True)
        (bad_dir / "config.json").write_text("{}", encoding="utf-8")
        bad_dir.chmod(0o000)
        try:
            hit, _ = scan_tree_for_secrets(root)
            assert hit is not None and "sing-box" in hit, f"unreadable forbidden dir must be rejected: {hit}"
        finally:
            bad_dir.chmod(0o700)
            shutil.rmtree(root / "etc")

        # Unreadable ordinary dir (must trigger walk error, never return clean)
        locked_dir = root / "locked"
        locked_dir.mkdir()
        (locked_dir / "a.txt").write_text("hi", encoding="utf-8")
        locked_dir.chmod(0o000)
        try:
            hit, _ = scan_tree_for_secrets(root)
            assert hit is not None and "walk error" in hit, f"unreadable dir must fail closed: {hit}"
        finally:
            locked_dir.chmod(0o700)
            shutil.rmtree(locked_dir)

        # Dangling symlink rejected without following
        sym = root / "dangling-link"
        sym.symlink_to("/nonexistent/outside/secret")
        hit, _ = scan_tree_for_secrets(root)
        assert hit is not None and "symlink" in hit, f"symlink must be rejected without following: {hit}"

    # 5. Confirm .gitignore covers sing-box, mihomo, .schedule-plist.sha256, and local private envs/ledgers (while keeping envs/example/)
    for sample in (
        "etc/sing-box/config.json",
        "etc/mihomo/config.yaml",
        ".schedule-plist.sha256",
        ".vm-lifecycle.lock",
        "envs/claude-review/env.sh",
        "docs/claude-review-verification.md",
    ):
        r = run(["git", "-C", str(REPO), "check-ignore", "-q", "--no-index", sample])
        assert r.returncode == 0, f".gitignore does not ignore {sample}"
    for kept in ("envs/example/env.sh", "envs/example/example-sandbox.yaml"):
        r = run(["git", "-C", str(REPO), "check-ignore", "-q", "--no-index", kept])
        assert r.returncode != 0, f".gitignore unexpectedly ignores {kept}"

    print(f"[PASS] secret-leak scan & .gitignore guard ({checked} files clean, no symlinks)")


def test_python_syntax():
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-pyc-") as td:
        for idx, py_file in enumerate(sorted((REPO / "host").glob("*.py"))):
            py_compile.compile(str(py_file), cfile=os.path.join(td, f"{idx}.pyc"), doraise=True)
    assert not list(REPO.rglob("__pycache__")), "Python compile check must never leave __pycache__ in repo"
    print("[PASS] host python syntax (py_compile, zero __pycache__)")


def test_dashboard_build():
    node = resolve_node()
    env = {**os.environ, "PATH": str(Path(node).parent) + os.pathsep + os.environ.get("PATH", os.defpath)}
    result = run([node, "dashboard/build.mjs", "--check"], cwd=REPO, env=env, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    print("[PASS] dashboard HTML matches React sources (build.mjs --check)")


def test_dashboard_control_and_concurrency():
    """Verify read-only preview vs write-token control, async ops, cross-process flock, SIGINT cleanup, and error codes."""
    def http_req(origin, method, path, headers=None):
        conn = HTTPConnection(urlsplit(origin).netloc, timeout=4)
        try:
            conn.request(method, path, headers=headers or {})
            resp = conn.getresponse()
            return resp.status, resp.read().decode("utf-8", errors="replace")
        finally:
            conn.close()

    with tempfile.TemporaryDirectory(prefix="sandbox-ctrl-") as td:
        tmp = Path(td)
        src_dir = tmp / "src_host"
        state_dir = tmp / "state_dir"
        src_dir.mkdir(mode=0o700)
        state_dir.mkdir(mode=0o700)

        stub_html = (
            '<!doctype html><html><body>'
            '<script nonce="__PANEL_NONCE__">const mode="__PANEL_MODE__";</script>'
            '</body></html>'
        )
        (src_dir / "status-panel.html").write_text(stub_html, encoding="utf-8")
        (state_dir / "status-panel.html").write_text(stub_html, encoding="utf-8")
        shutil.copy2(REPO / "host/status-panel.py", src_dir / "status-panel.py")
        shutil.copy2(REPO / "host/status-panel.py", state_dir / "status-panel.py")

        # 1. Read-only preview mode (HOST_FILES != state_dir)
        preview_ctl = src_dir / "ctl.sh"
        preview_ctl.write_text('#!/bin/sh\nprintf \'{"environment":"preview","checks":{"vm":{"status":"pass","value":"Running"}}}\\n\'\n', encoding="utf-8")
        preview_ctl.chmod(0o700)
        (state_dir / "env.sh").touch()
        preview_tok_file = tmp / "preview_tok"

        srv_ro = subprocess.Popen(
            [sys.executable, "-I", str(src_dir / "status-panel.py"), "--no-open", "--write-token-file", str(preview_tok_file), str(state_dir)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            ro_origin = srv_ro.stdout.readline().strip()
            assert ro_origin.startswith("http://127.0.0.1:")
            assert not preview_tok_file.exists(), "read-only preview must NOT emit a write token file"
            st, page = http_req(ro_origin, "GET", "/")
            assert st == 200 and 'const mode="readonly";' in page
            nonce = re.search(r'<script nonce="([\w-]+)">', page).group(1)
            hdrs = {"Origin": ro_origin, "X-Panel-Nonce": nonce}
            st_code, st_body = http_req(ro_origin, "POST", "/api/status", hdrs)
            assert st_code == 200 and json.loads(st_body)["panel"]["writable"] is False
            for ep in ("/api/vm/start", "/api/vm/stop"):
                rc_code, rc_body = http_req(ro_origin, "POST", ep, hdrs)
                assert rc_code == 403 and json.loads(rc_body)["error"] == "read_only"
        finally:
            srv_ro.terminate()
            srv_ro.communicate(timeout=5)

        # 2. Control mode (HOST_FILES == state_dir): write token boundaries, async lifecycle, concurrency, cross-process lock
        fake_home = tmp / "home"
        fake_home.mkdir(mode=0o700)
        fake_bin = tmp / "bin"
        fake_bin.mkdir(mode=0o700)
        lc_state = tmp / "lc.json"
        call_log = tmp / "calls.log"
        write_mock_launchctl(fake_bin, lc_state, call_log)
        fake_lima = write_mock_limactl(fake_bin, call_log, mode="stopped")

        # Separate real-ctl state dir to verify CLI ctl.sh exits 75 on lock contention
        cli_state = tmp / "cli_state"
        cli_state.mkdir(mode=0o700)
        shutil.copy2(REPO / "host/ctl.sh", cli_state / "ctl.sh")
        (cli_state / "ctl.sh").chmod(0o700)
        env_text = (REPO / "envs/example/env.sh").read_text(encoding="utf-8")
        env_text = re.sub(r'ENV_NAME="[^"]*"', 'ENV_NAME="ctrl-iso"', env_text)
        env_text = re.sub(r'LIMA_BIN="[^"]*"', f'LIMA_BIN="{fake_lima}"', env_text)
        env_text = re.sub(r'LIMA_INSTANCE="[^"]*"', 'LIMA_INSTANCE="ctrl-iso"', env_text)
        (cli_state / "env.sh").write_text(env_text, encoding="utf-8")
        (state_dir / "env.sh").write_text(env_text, encoding="utf-8")

        mode_file = state_dir / "mock_mode"
        mode_file.write_text("slow_ok", encoding="utf-8")
        stop_marker = state_dir / "stop_cleaned.marker"
        ctrl_ctl = state_dir / "ctl.sh"
        ctrl_ctl.write_text(
            f'''#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path

mode = Path({str(mode_file)!r}).read_text(encoding="utf-8").strip()
cmd = sys.argv[1] if len(sys.argv) > 1 else ""
if cmd == "status" and sys.argv[2:3] == ["--json"]:
    required = ("vm", "vm_agent", "host_proxy", "tunnel_agent", "tunnel_listener", "firewall",
                "nftables.service", "systemd-networkd.service", "mihomo.service", "clash_rules",
                "dns_isolation", "ipv6_isolation", "guest_tz", "clash_connections")
    checks = dict.fromkeys(required, dict(status="pass"))
    checks["vm"] = dict(status="pass", value="Running")
    print(json.dumps(dict(environment="ctrl-test", checks=checks)))
    sys.exit(0)
if cmd == "tunnel-stop":
    print("tunnel cut")
    sys.exit(0)
if cmd == "vm-start":
    assert os.environ.get("_SANDBOX_LOCK_SUPERVISED") == "1"
    assert "SANDBOX_LIFECYCLE_LOCK_FD" not in os.environ
    if mode == "slow_ok":
        time.sleep(0.8)
        sys.exit(0)
    if mode == "ssh_timeout":
        print("Timed out waiting for ctrl-iso VM SSH to become ready.", file=sys.stderr)
        sys.exit(1)
    if mode == "tunnel_timeout":
        print("Timed out waiting for the VM reverse tunnel on 127.0.0.1:17898.", file=sys.stderr)
        sys.exit(1)
    if mode == "start_fail":
        print("boom", file=sys.stderr)
        sys.exit(1)
if cmd == "vm-stop":
    if mode == "slow_stop":
        time.sleep(0.6)
        Path({str(stop_marker)!r}).write_text("done", encoding="utf-8")
        sys.exit(0)
    if mode == "stop_fail":
        print("stop failed", file=sys.stderr)
        sys.exit(1)
sys.exit(1)
''',
            encoding="utf-8",
        )
        ctrl_ctl.chmod(0o700)
        egress = state_dir / "open-claude-browser.sh"
        egress.write_text("""#!/bin/sh
echo '{"status":"pass","actual":{"ip":"203.0.113.1","timezone":"America/Los_Angeles"}}'
""", encoding="utf-8")
        egress.chmod(0o700)
        (state_dir / "guest-firefox-audit.py").write_text(
            'import json, sys\nprint(json.dumps({"can_start": "--start-if-needed" in sys.argv}))\n'
        )

        tok_file = tmp / "write_tok"
        srv = subprocess.Popen(
            [sys.executable, "-I", str(state_dir / "status-panel.py"), "--no-open", "--write-token-file", str(tok_file), str(state_dir)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        srv2 = None
        try:
            origin = srv.stdout.readline().strip()
            assert tok_file.is_file() and (tok_file.stat().st_mode & 0o777) == 0o600
            write_token = tok_file.read_text(encoding="utf-8").strip()
            assert write_token and write_token not in origin, "write token must NEVER appear on stdout"

            st, page = http_req(origin, "GET", "/")
            assert st == 200 and 'const mode="control";' in page and write_token not in page, (
                "write token must NEVER appear in HTML"
            )
            nonce = re.search(r'<script nonce="([\w-]+)">', page).group(1)
            base_hdrs = {"Origin": origin, "X-Panel-Nonce": nonce}
            ctrl_hdrs = {**base_hdrs, "X-Panel-Write-Token": write_token}

            for endpoint in ("/api/firefox-audit", "/api/firefox-audit-stun"):
                for headers, allowed in ((base_hdrs, False), (ctrl_hdrs, True)):
                    code, body = http_req(origin, "POST", endpoint, headers)
                    assert code == 200 and json.loads(body)["can_start"] is allowed

            # Missing or wrong write token rejected with 403 write_forbidden
            for bad_h in (base_hdrs, {**base_hdrs, "X-Panel-Write-Token": "wrong-token"}):
                c_bad, b_bad = http_req(origin, "POST", "/api/vm/start", bad_h)
                assert c_bad == 403 and json.loads(b_bad)["error"] == "write_forbidden"

            # Valid start returns 202 immediately
            t_start = time.monotonic()
            c_202, b_202 = http_req(origin, "POST", "/api/vm/start", ctrl_hdrs)
            assert c_202 == 202 and (time.monotonic() - t_start) < 0.4, f"start blocked: {c_202} {b_202}"
            d_202 = json.loads(b_202)
            assert d_202["operation"]["state"] == "running" and d_202["operation"]["action"] == "vm_start"

            # /api/operation reports running; duplicate/opposite/egress/audit return 409; /api/status succeeds immediately
            c_op, b_op = http_req(origin, "POST", "/api/operation", base_hdrs)
            assert c_op == 200 and json.loads(b_op)["operation"]["state"] == "running" and json.loads(b_op)["external_lock"] is False
            for blocked_ep, h_use in (
                ("/api/vm/start", ctrl_hdrs),
                ("/api/vm/stop", ctrl_hdrs),
                ("/api/egress", base_hdrs),
                ("/api/firefox-audit", base_hdrs),
                ("/api/firefox-audit-stun", base_hdrs),
            ):
                c_409, b_409 = http_req(origin, "POST", blocked_ep, h_use)
                assert c_409 == 409 and json.loads(b_409)["error"] == "operation_in_progress", (blocked_ep, c_409, b_409)
            c_st, b_st = http_req(origin, "POST", "/api/status", base_hdrs)
            assert c_st == 200 and json.loads(b_st)["panel"]["writable"] is True

            # Second panel instance sees external_lock and rejects start with 409
            tok2 = tmp / "tok2"
            srv2 = subprocess.Popen(
                [sys.executable, "-I", str(state_dir / "status-panel.py"), "--no-open", "--write-token-file", str(tok2), str(state_dir)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            origin2 = srv2.stdout.readline().strip()
            _, page2 = http_req(origin2, "GET", "/")
            nonce2 = re.search(r'<script nonce="([\w-]+)">', page2).group(1)
            wt2 = tok2.read_text(encoding="utf-8").strip()
            c_op2, b_op2 = http_req(origin2, "POST", "/api/operation", {"Origin": origin2, "X-Panel-Nonce": nonce2})
            assert c_op2 == 200 and json.loads(b_op2)["external_lock"] is True
            c_dup2, b_dup2 = http_req(
                origin2, "POST", "/api/vm/start",
                {"Origin": origin2, "X-Panel-Nonce": nonce2, "X-Panel-Write-Token": wt2},
            )
            assert c_dup2 == 409 and json.loads(b_dup2)["external_lock"] is True
            srv2.terminate()
            srv2.communicate(timeout=5)
            srv2 = None

            # Real CLI ctl.sh vm-start & vm-stop collide with active .vm-lifecycle.lock -> exit 75; status & tunnel-stop do NOT block
            shutil.copy2(state_dir / ".vm-lifecycle.lock", cli_state / ".vm-lifecycle.lock")
            lock_fd = os.open(cli_state / ".vm-lifecycle.lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                iso_env = make_isolated_env(fake_home, fake_bin)
                for cli_cmd in ("vm-start", "vm-stop"):
                    r_cli = run([str(cli_state / "ctl.sh"), cli_cmd], env=iso_env)
                    assert r_cli.returncode == 75, f"expected exit 75 for locked {cli_cmd}: rc={r_cli.returncode} err={r_cli.stderr}"
                r_ts = run([str(cli_state / "ctl.sh"), "tunnel-stop"], env=iso_env)
                assert r_ts.returncode == 0, f"tunnel-stop must NOT take lifecycle lock: {r_ts.stderr}"
            finally:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
                os.close(lock_fd)

            # Wait for async slow_ok vm-start to finish
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                _, body = http_req(origin, "POST", "/api/operation", base_hdrs)
                op_res = json.loads(body)["operation"]
                if op_res["state"] != "running":
                    break
                time.sleep(0.05)
            assert op_res["state"] == "succeeded" and op_res["exit_code"] == 0 and op_res["error"] is None

            # Error mappings: start_timeout, tunnel_timeout, start_failed, stop_failed
            for m_name, ep, want_err in (
                ("ssh_timeout", "/api/vm/start", "start_timeout"),
                ("tunnel_timeout", "/api/vm/start", "tunnel_timeout"),
                ("start_fail", "/api/vm/start", "start_failed"),
                ("stop_fail", "/api/vm/stop", "stop_failed"),
            ):
                mode_file.write_text(m_name, encoding="utf-8")
                c_e, _ = http_req(origin, "POST", ep, ctrl_hdrs)
                assert c_e == 202
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    _, body = http_req(origin, "POST", "/api/operation", base_hdrs)
                    op_res = json.loads(body)["operation"]
                    if op_res["state"] != "running":
                        break
                    time.sleep(0.03)
                assert op_res["state"] == "failed" and op_res["error"] == want_err, (m_name, op_res)

            # Graceful shutdown on SIGINT waits for in-flight vm-stop cleanup
            mode_file.write_text("slow_stop", encoding="utf-8")
            assert not stop_marker.exists()
            c_stop, _ = http_req(origin, "POST", "/api/vm/stop", ctrl_hdrs)
            assert c_stop == 202
            time.sleep(0.1)
            srv.send_signal(signal.SIGINT)
            srv.communicate(timeout=5)
            assert stop_marker.is_file(), "status-panel.py exited on SIGINT before in-flight vm-stop completed"
        finally:
            if srv2 is not None and srv2.poll() is None:
                srv2.terminate()
                srv2.communicate(timeout=5)
            if srv.poll() is None:
                srv.terminate()
                srv.communicate(timeout=5)

    print("[PASS] dashboard control plane, write-token boundary, cross-process flock, SIGINT cleanup, and error codes")


def test_extended_checks_and_egress_compat():
    """Verify extended guest checks, mount_boundary YAML parser, firewall note, browser invocation_id, and egress_gate compat."""
    # 1. Stopped VM defaults guest checks to not_run and attaches firewall note
    packed_stop = run(
        [sys.executable, "-I", str(REPO / "host/status-panel.py"), "--pack", "stop-ext"],
        input="check\tvm\tstopped\tStopped\t\n",
    )
    assert packed_stop.returncode == 0, packed_stop.stderr
    c_stop = json.loads(packed_stop.stdout)["checks"]
    for key in (
        "guest_tz", "guest_locale", "dns_isolation", "ipv6_isolation",
        "systemd_hardening", "claude_env_hygiene", "mount_boundary", "guest_fonts", "claude_binary",
    ):
        assert c_stop[key]["status"] == "not_run", (key, c_stop[key])
    assert c_stop["firewall"]["note"] == "rules_only_no_fault_drill"

    # 2. Running VM with legacy guest records, browser invocation_id, and mount_boundary against lima.yaml
    with tempfile.TemporaryDirectory(prefix="sandbox-pack-") as td:
        lima_yaml = Path(td) / "lima.yaml"
        lima_yaml.write_text(
            "mounts:\n"
            "  - location: /Users/demo/Projects/ro-repo\n"
            "    mountPoint: /Users/demo/Projects/ro-repo\n"
            "    writable: false\n"
            "  - location: /Users/demo/Projects/rw-repo\n"
            "    writable: true\n",
            encoding="utf-8",
        )
        records_base = (
            "check\tvm\tpass\tRunning\t\n"
            "check\tbrowser\tinfo\tactive\tinv_abc_123\n"
            "check\tfirewall\tpass\tverified\t\n"
            'extra\tguest_tz\t{"status":"pass","value":"matched","expected_tz":"America/Los_Angeles"}\n'
            'extra\tguest_locale\t{"status":"pass","value":"en_US.UTF-8"}\n'
            'extra\tdns_isolation\t{"status":"pass","value":"confined"}\n'
            'extra\tipv6_isolation\t{"status":"pass","value":"disabled"}\n'
            'extra\tsystemd_hardening\t{"status":"pass","value":"hardened"}\n'
            'extra\tclaude_env_hygiene\t{"status":"fail","value":"anthropic_base_url_set","anthropic_base_url_present":true,"proxy_vars_present":["HTTP_PROXY"]}\n'
            'extra\tguest_fonts\t{"status":"info","value":"none","sc_hits":[],"tc_hits":[],"vendor_hits":[]}\n'
        )
        # Clean matching mounts -> pass / verified
        gm_ok = json.dumps({
            "readable": True,
            "mounts": [
                {"mountpoint": "/Users/demo/Projects/ro-repo", "rw": False},
                {"mountpoint": "/Users/demo/Projects/rw-repo", "rw": True},
            ],
        })
        r_ok = run(
            [sys.executable, "-I", str(REPO / "host/status-panel.py"), "--pack", "run-ok"],
            input=records_base + f"extra\tguest_mounts\t{gm_ok}\n",
            env={**os.environ, "SANDBOX_LIMA_YAML": str(lima_yaml)},
        )
        assert r_ok.returncode == 0, r_ok.stderr
        c_ok = json.loads(r_ok.stdout)["checks"]
        assert c_ok["claude_binary"] == {"status": "unknown"}
        assert c_ok["browser"]["invocation_id"] == "inv_abc_123"
        assert c_ok["mount_boundary"]["status"] == "pass" and c_ok["mount_boundary"]["value"] == "matched"
        assert "SECRET" not in json.dumps(c_ok["claude_env_hygiene"])

        # Unexpected rw + extra + missing mounts detected
        gm_bad = json.dumps({
            "readable": True,
            "mounts": [
                {"mountpoint": "/Users/demo/Projects/ro-repo", "rw": True},
                {"mountpoint": "/Users/demo/extra", "rw": False},
            ],
        })
        r_bad = run(
            [sys.executable, "-I", str(REPO / "host/status-panel.py"), "--pack", "run-bad"],
            input=records_base + f"extra\tguest_mounts\t{gm_bad}\n",
            env={**os.environ, "SANDBOX_LIMA_YAML": str(lima_yaml)},
        )
        mb = json.loads(r_bad.stdout)["checks"]["mount_boundary"]
        assert mb["status"] == "fail" and mb["value"] == "unexpected_rw"
        assert "/Users/demo/Projects/ro-repo" in mb["unexpected_rw"]
        assert "/Users/demo/Projects/rw-repo" in mb["missing"]
        assert "/Users/demo/extra" in mb["extra"]

        # mounts: [] with 0 guest mounts -> pass / no_mounts
        lima_yaml.write_text("mounts: []\n", encoding="utf-8")
        gm_empty = json.dumps({"readable": True, "mounts": []})
        r_empty = run(
            [sys.executable, "-I", str(REPO / "host/status-panel.py"), "--pack", "run-empty"],
            input=records_base + f"extra\tguest_mounts\t{gm_empty}\n",
            env={**os.environ, "SANDBOX_LIMA_YAML": str(lima_yaml)},
        )
        mb_empty = json.loads(r_empty.stdout)["checks"]["mount_boundary"]
        assert mb_empty["status"] == "pass" and mb_empty["value"] == "no_mounts"

        # Missing lima.yaml -> unknown
        lima_yaml.unlink()
        r_unk = run(
            [sys.executable, "-I", str(REPO / "host/status-panel.py"), "--pack", "run-unk"],
            input=records_base + f"extra\tguest_mounts\t{gm_empty}\n",
            env={**os.environ, "SANDBOX_LIMA_YAML": str(lima_yaml)},
        )
        assert json.loads(r_unk.stdout)["checks"]["mount_boundary"]["status"] == "unknown"

        # Blocker 6: unquoted/quoted `#` in mount paths preserved, trailing `# comment` stripped, unsupported YAML fails closed
        lima_yaml.write_text(
            "mounts:\n"
            "  - location: /tmp/project#2 # trailing comment\n"
            "    mountPoint: /tmp/project#2\t# tab comment\n"
            "    writable: false\n"
            '  - location: "/tmp/quoted#dir"\n'
            "    writable: false\n",
            encoding="utf-8",
        )
        gm_hash = json.dumps({
            "readable": True,
            "mounts": [
                {"mountpoint": "/tmp/project#2", "rw": False},
                {"mountpoint": "/tmp/quoted#dir", "rw": False},
            ],
        })
        r_hash = run(
            [sys.executable, "-I", str(REPO / "host/status-panel.py"), "--pack", "run-hash"],
            input=records_base + f"extra\tguest_mounts\t{gm_hash}\n",
            env={**os.environ, "SANDBOX_LIMA_YAML": str(lima_yaml)},
        )
        mb_hash = json.loads(r_hash.stdout)["checks"]["mount_boundary"]
        assert mb_hash["status"] == "pass" and mb_hash["value"] == "matched", mb_hash

        for bad_yaml in (
            "mounts:\n  - location: &anc /tmp/a\n    writable: false\n",
            "mounts:\n  - location: *alias\n",
            "mounts:\n  - location: !tag /tmp/a\n",
            "mounts:\n  - location: |\n      /tmp/a\n",
            "mounts:\n  - <<: *base\n",
            "mounts: [{location: /tmp/a}, location: /tmp/b]\n",
            "mounts: [{location: /tmp/a}, *alias]\n",
            "mounts: [{location: /tmp/a}, ]\n",
            "mounts: [, {location: /tmp/a}]\n",
            "mounts: [{location: /tmp/a} extra]\n",
            "mounts: [{location: /tmp/a, nested: {x: 1}}]\n",
            "mounts:\n  - {location: /tmp/a, extra: &anc /x}\n",
            "mounts:\n  - location: /tmp/a\n    extra: *anc\n",
        ):
            lima_yaml.write_text(bad_yaml, encoding="utf-8")
            r_bad_y = run(
                [sys.executable, "-I", str(REPO / "host/status-panel.py"), "--pack", "run-bad-yaml"],
                input=records_base + f"extra\tguest_mounts\t{gm_empty}\n",
                env={**os.environ, "SANDBOX_LIMA_YAML": str(lima_yaml)},
            )
            assert json.loads(r_bad_y.stdout)["checks"]["mount_boundary"]["status"] == "unknown", bad_yaml

        # Valid homogeneous flow list still parses and matches
        lima_yaml.write_text("mounts: [{location: /tmp/a}, {location: /tmp/b, writable: true}]\n", encoding="utf-8")
        gm_flow = json.dumps({
            "readable": True,
            "mounts": [
                {"mountpoint": "/tmp/a", "rw": False},
                {"mountpoint": "/tmp/b", "rw": True},
            ],
        })
        r_flow = run(
            [sys.executable, "-I", str(REPO / "host/status-panel.py"), "--pack", "run-flow"],
            input=records_base + f"extra\tguest_mounts\t{gm_flow}\n",
            env={**os.environ, "SANDBOX_LIMA_YAML": str(lima_yaml)},
        )
        mb_flow = json.loads(r_flow.stdout)["checks"]["mount_boundary"]
        assert mb_flow["status"] == "pass" and mb_flow["value"] == "matched", mb_flow

        # Validate `/tmp/project#2` mount copy with real limactl validate if present
        ex_cfg = parse_env_sh(REPO / "envs/example/env.sh")
        ex_lima = Path(ex_cfg["LIMA_BIN"])
        if ex_lima.is_file():
            val_yaml = Path(td) / "example-hash.yaml"
            src_txt = (REPO / "envs/example/example-sandbox.yaml").read_text(encoding="utf-8")
            src_txt = src_txt.replace(
                "mounts: []",
                "mounts:\n  - location: /tmp/project#2\n    mountPoint: /tmp/project#2\n    writable: false",
            )
            val_yaml.write_text(src_txt, encoding="utf-8")
            r_lv = run([str(ex_lima), "validate", str(val_yaml)], env=make_isolated_env(td, extra={"LIMA_HOME": td}))
            assert r_lv.returncode == 0, f"limactl validate failed on /tmp/project#2: {r_lv.stdout} {r_lv.stderr}"

    # 3. open-claude-browser.sh egress_sample() & egress_gate() compatibility + meta sanitization
    browser_sh = (REPO / "host/open-claude-browser.sh").read_text(encoding="utf-8")
    m_py = re.search(r"exec /usr/bin/python3 -I - \"\$@\" <<'PYTHON'\n(.*?)\nPYTHON", browser_sh, re.S)
    assert m_py, "Could not locate Python block in host/open-claude-browser.sh"
    ns_env = {
        **os.environ,
        "SANDBOX_STATE_DIR": "/tmp",
        "SANDBOX_LIMA_HOME": "/tmp",
        "SANDBOX_LIMA_BIN": "/bin/false",
        "SANDBOX_LIMA_INSTANCE": "demo",
        "SANDBOX_SSH_HOST": "lima-demo",
        "SANDBOX_GUEST_USER": "reviewer",
        "SANDBOX_BROWSER_VNC_PORT": "16081",
        "SANDBOX_EGRESS_IP": "203.0.113.10",
        "SANDBOX_EGRESS_TZ": "America/Los_Angeles",
        "SANDBOX_IP_REPUTATION_SOURCE": "",
    }
    prefix, sep, _ = m_py.group(1).partition("\ntry:\n    sys.exit(main())")
    assert sep, "Could not locate main() entrypoint in host/open-claude-browser.sh"
    probe_code = prefix + """
class _Resp:
    returncode = 0
    stdout = json.dumps({
        "ip": "203.0.113.10",
        "timezone": "America/Los_Angeles",
        "country": "US",
        "region": "California\\n\\x00",
        "city": "Los Angeles",
        "loc": "34.05,-118.25",
        "org": "AS15169 " + ("X" * 200),
    })
def guest(action, **kwargs):
    return _Resp()
sample = egress_sample()
assert sample["status"] == "pass"
assert sample["actual"] == {"ip": "203.0.113.10", "timezone": "America/Los_Angeles"}
assert sample["meta"]["country"] == "US"
assert sample["meta"]["loc"] == "34.05,-118.25"
assert sample["meta"]["region"] == "California"
assert len(sample["meta"]["org"]) == 120
assert sample["purity"] == {"status": "not_evaluated", "reason": "reputation_unconfigured"}
egress_gate()
from unittest.mock import patch
for primary, backup, expected in (
    (28, 28, "unreachable"), (6, 7, "unreachable"), (28, 0, "reachable"),
    (22, 28, "reachable"), (28, 255, "unknown"), (60, 28, "unknown"),
):
    with patch("__main__.guest", return_value=subprocess.CompletedProcess([], primary, "")), \
         patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], backup)) as runner:
        sample = dashboard_egress()
        assert sample["reachability"] == expected and sample["status"] != "pass", sample
        args = runner.call_args.args[0]
        assert args[:-2] == ssh and args[-2] == ssh_host
        assert "sudo -n -u reviewer" in args[-1] and "https://1.1.1.1/" in args[-1]
with patch("__main__.guest", return_value=subprocess.CompletedProcess([], 255, "")), \
     patch.object(subprocess, "run") as runner:
    assert dashboard_egress()["reachability"] == "unknown" and not runner.called
for ip, status in (("203.0.113.10", "pass"), ("203.0.113.11", "fail")):
    result = subprocess.CompletedProcess([], 0, json.dumps({"ip": ip, "timezone": "America/Los_Angeles"}))
    with patch("__main__.guest", return_value=result), patch.object(subprocess, "run") as runner:
        sample = dashboard_egress()
        assert sample["status"] == status and sample["reachability"] == "reachable" and not runner.called
        assert "loc" not in sample["meta"]
for invalid_loc in ("90.01,0", "0,-180.1", "abc,12", [0, 1]):
    data = {"ip": "203.0.113.10", "timezone": "America/Los_Angeles", "loc": invalid_loc}
    with patch("__main__.guest", return_value=subprocess.CompletedProcess([], 0, json.dumps(data))):
        sample = egress_sample()
        assert sample["status"] == "pass" and "loc" not in sample["meta"]

ip = json.loads(_Resp.stdout)["ip"]
upstream = {"ip": ip, "purity": 0, "band": "low", "notice": None,
            "sources": {"proxycheck": {"status": "ok"}, "abuseipdb": {"status": "ok"},
                        "ipwho": {"status": "error", "detail": "discard this detail"}}}
def reply(body, code=200):
    return subprocess.CompletedProcess([], 0, json.dumps(body).encode() + b"\\n" + str(code).encode())
with patch.dict(os.environ, {"SANDBOX_IP_REPUTATION_SOURCE": "fuckclaude"}):
    with patch.object(subprocess, "run", return_value=reply(upstream)) as runner:
        egress_gate()
        runner.assert_not_called()
        assert dashboard_egress()["purity"] == {
            "status": "scored", "source": "fuckclaude", "score": 0, "band": "low", "partial": False,
            "sources": {"proxycheck": "ok", "abuseipdb": "ok", "ipwho": "error"}}
        runner.assert_called_once()
        command = runner.call_args.args[0]
        assert command[:-2] == ssh and command[-2] == ssh_host
        assert "sudo -n -u reviewer" in command[-1] and "https://fuck-claude.vercel.app/api/ip?format=json" in command[-1]
    incomplete = {"proxycheck": {"status": "ok"}, "abuseipdb": {"status": "unconfigured"}}
    with patch.object(subprocess, "run", return_value=reply(dict(upstream, purity=92, band="medium", sources=incomplete))):
        assert dashboard_egress()["purity"] == {
            "status": "scored", "source": "fuckclaude", "score": 92, "band": "medium", "partial": True,
            "sources": {"proxycheck": "ok", "abuseipdb": "unconfigured", "ipwho": "unknown"}}
    no_score = dict(upstream, purity=None, sources={
        "proxycheck": {"status": "unavailable"}, "abuseipdb": {"status": "unexpected"},
        "ipwho": {"status": "ok"}, "another": {"status": "ok"}})
    with patch.object(subprocess, "run", return_value=reply(no_score)):
        purity = dashboard_egress()["purity"]
        assert purity["status"] == "unavailable" and "score" not in purity
        assert purity["sources"] == {"proxycheck": "unavailable", "abuseipdb": "unknown", "ipwho": "ok"}
    with patch("__main__.guest", return_value=subprocess.CompletedProcess([], 255, "")), patch.object(subprocess, "run") as runner:
        assert dashboard_egress()["purity"]["reason"] == "missing_egress_ip"
        runner.assert_not_called()
    for response, reason in (
        (reply(dict(upstream, ip="203.0.113.11")), "reputation_ip_mismatch"),
        (reply(dict(upstream, purity=None)), "reputation_no_score"),
        (reply(dict(upstream, purity=None, notice={"code": "unconfigured"})), "upstream_unconfigured"),
        (reply(dict(upstream, purity=None, notice={"code": "degraded"})), "reputation_degraded"),
        (reply(dict(upstream, purity=True)), "invalid_response"),
        (reply(dict(upstream, purity=101)), "invalid_response"),
        (reply({}, 429), "reputation_rate_limited"),
        (reply({}, 503), "http_error"),
        (subprocess.CompletedProcess([], 0, b"<html>\\n200"), "invalid_response"),
        (subprocess.CompletedProcess([], 28, b""), "timeout"),
    ):
        with patch.object(subprocess, "run", return_value=response):
            sample = dashboard_egress()
            assert sample["status"] == "pass" and sample["actual"]["ip"] == ip, sample
            assert sample["purity"]["reason"] == reason and "score" not in sample["purity"], sample
            if reason in ("reputation_ip_mismatch", "reputation_rate_limited", "http_error", "timeout"):
                assert "sources" not in sample["purity"], sample
"""
    r_eg = run([sys.executable, "-I", "-"], input=probe_code, env=ns_env)
    assert r_eg.returncode == 0, f"egress_sample compat test failed: {r_eg.stderr}"

    with tempfile.TemporaryDirectory() as td:
        launch_probe = prefix + """
vm_running = lambda: True
egress_gate = lambda: None
view = print
sys.exit(main())
"""
        env = {**ns_env, "SANDBOX_STATE_DIR": td}
        for args, expected in [([], "about:home"), (["https://example.org"], "https://example.org")]:
            result = run([sys.executable, "-I", "-", *args], input=launch_probe, env=env)
            assert result.returncode == 0 and result.stdout.strip() == expected, result
        result = run([sys.executable, "-I", "-", "about:config"], input=launch_probe, env=env)
        assert result.returncode == 2, result

    # 4. End-to-end ctl.sh status --json pipeline (100% isolated from proxy port 7897, and host Clash socket)
    with tempfile.TemporaryDirectory(prefix="sandbox-ctl-json-") as td:
        tmp = Path(td)
        fake_home = tmp / "home"
        fake_home.mkdir(mode=0o700)
        fake_bin = tmp / "bin"
        fake_bin.mkdir(mode=0o700)
        lc_state = tmp / "lc.json"
        call_log = tmp / "calls.log"
        write_mock_launchctl(fake_bin, lc_state, call_log)
        fake_lima = write_mock_limactl(fake_bin, call_log, mode="running_ok")

        import socket as _socket
        proxy_srv = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
        proxy_srv.bind(("127.0.0.1", 0))
        proxy_srv.listen(16)
        ephemeral_proxy_port = proxy_srv.getsockname()[1]

        class _UnixSrv(socketserver.UnixStreamServer):
            allow_reuse_address = True

        mock_clash_sock = str(tmp / "mock-clash.sock")
        clash_responses = {
            "/configs": {"mode": "rule"},
            "/rules": {"rules": [{"type": "IP-CIDR", "payload": "203.0.113.10/32,no-resolve", "proxy": "EntryGroup"}]},
            "/proxies": {"proxies": {"EntryGroup": {"type": "Fallback", "now": "US-1"}, "US-1": {"type": "Shadowsocks"}}},
            "/connections": {"connections": [{"metadata": {"destinationIP": "203.0.113.10"}, "chains": ["US-1", "EntryGroup"]}]},
        }

        class _ClashHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps(clash_responses[self.path]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        clash_srv = _UnixSrv(mock_clash_sock, _ClashHandler)
        clash_thr = threading.Thread(target=clash_srv.serve_forever, daemon=True)
        clash_thr.start()

        try:
            fake_ssh = fake_bin / "fake-ssh"
            fake_ssh.write_text(
                """#!/bin/sh
cmd="$*"
case "$cmd" in
  *"nftables.service"*)
    printf 'check\\tnftables.service\\tpass\\tactive\\t\\n'
    printf 'check\\tsystemd-networkd.service\\tpass\\tactive\\t\\n'
    printf 'check\\tmihomo.service\\tpass\\tactive\\t\\n'
    printf 'check\\tfirewall\\tpass\\tverified\\t\\n'
    printf 'extra\\tguest_tz\\t{"status":"pass","value":"matched","expected_tz":"America/Los_Angeles"}\\n'
    printf 'extra\\tguest_locale\\t{"status":"pass","value":"en_US.UTF-8"}\\n'
    printf 'extra\\tdns_isolation\\t{"status":"pass","value":"confined"}\\n'
    printf 'extra\\tipv6_isolation\\t{"status":"pass","value":"disabled"}\\n'
    printf 'extra\\tsystemd_hardening\\t{"status":"pass","value":"hardened"}\\n'
    printf 'extra\\tclaude_env_hygiene\\t{"status":"pass","value":"clean","anthropic_base_url_present":false,"proxy_vars_present":[]}\\n'
    printf 'extra\\tclaude_binary\\t{"status":"fail"}\\n'
    printf 'extra\\tguest_mounts\\t{"readable":true,"mounts":[]}\\n'
    printf 'extra\\tguest_fonts\\t{"status":"info","value":"none","sc_hits":[],"tc_hits":[],"vendor_hits":[]}\\n'
    ;;
  *"ss -H -ltn"*) exit 0 ;;
  *"claude-browser-session.sh egress")
    printf '{"ip":"203.0.113.10","timezone":"America/Los_Angeles"}\n'
    ;;
  *"claude-browser-session.sh status") printf 'active\n' ;;
  *"claude-browser-session.sh"*)
    printf 'active\\ninv_e2e_99\\n'
    ;;
esac
""",
                encoding="utf-8",
            )
            fake_ssh.chmod(0o700)
            st_dir = tmp / "state"
            st_dir.mkdir(mode=0o700)
            ctl_src = (REPO / "host/ctl.sh").read_text(encoding="utf-8").replace("/usr/bin/ssh", str(fake_ssh))
            ctl_src = isolated_controller(ctl_src, mock_clash_sock)
            (st_dir / "ctl.sh").write_text(ctl_src, encoding="utf-8")
            (st_dir / "ctl.sh").chmod(0o700)
            br_src = (REPO / "host/open-claude-browser.sh").read_text(encoding="utf-8").replace("/usr/bin/ssh", str(fake_ssh))
            (st_dir / "open-claude-browser.sh").write_text(br_src, encoding="utf-8")
            (st_dir / "open-claude-browser.sh").chmod(0o700)
            shutil.copy2(REPO / "host/status-panel.py", st_dir / "status-panel.py")
            (st_dir / "status-panel.py").chmod(0o600)
            env_text = (REPO / "envs/example/env.sh").read_text(encoding="utf-8")
            env_text = re.sub(r'LIMA_BIN="[^"]*"', f'LIMA_BIN="{fake_lima}"', env_text)
            env_text = re.sub(r'HOST_PROXY_PORT="[^"]*"', f'HOST_PROXY_PORT="{ephemeral_proxy_port}"', env_text)
            (st_dir / "env.sh").write_text(env_text, encoding="utf-8")
            live_lima_yaml = fake_home / ".lima/example-sandbox/lima.yaml"
            live_lima_yaml.parent.mkdir(parents=True)
            live_lima_yaml.write_text("mounts: []\n", encoding="utf-8")
            r_e2e = run([str(st_dir / "ctl.sh"), "status", "--json"], env=make_isolated_env(fake_home, fake_bin))
            assert r_e2e.returncode == 0, f"ctl.sh status --json failed: {r_e2e.stderr}"
            e2e_checks = json.loads(r_e2e.stdout)["checks"]
            assert e2e_checks["claude_binary"] == {"status": "fail"}
            assert not any("orca" in name for name in e2e_checks)
            assert e2e_checks["host_proxy"]["status"] == "pass", e2e_checks["host_proxy"]
            assert e2e_checks["clash_rules"]["status"] == "pass", e2e_checks["clash_rules"]
            assert e2e_checks["clash_connections"]["status"] == "pass", e2e_checks["clash_connections"]
            assert e2e_checks["browser"]["invocation_id"] == "inv_e2e_99", e2e_checks["browser"]
            assert e2e_checks["mount_boundary"]["status"] == "pass" and e2e_checks["mount_boundary"]["value"] == "no_mounts"
            assert e2e_checks["firewall"]["note"] == "rules_only_no_fault_drill"
            assert e2e_checks["guest_tz"]["status"] == "pass" and e2e_checks["guest_fonts"]["status"] == "info"

            env_text += f'FIRST_HOP_SHA256={sha256(b"US-1").hexdigest()}\n'
            (st_dir / "env.sh").write_text(env_text)
            domain = f"gui/{os.getuid()}"
            env_name = parse_env_sh(st_dir / "env.sh")["ENV_NAME"]
            lc_state.write_text(json.dumps({"loaded": {f"{domain}/local.{env_name}.{label}": {"state": "running"}
                                                      for label in ("vm", "proxy-tunnel")}}))
            controls = str(st_dir / "ctl.sh")
            env = make_isolated_env(fake_home, fake_bin, extra={"FIRST_HOP_SHA256": "0" * 64})
            healthy = run([controls, "status", "--egress"], env=env)
            assert healthy.returncode == 0, healthy
            group = clash_responses["/proxies"]["proxies"]
            group["US-2"] = {"type": "Shadowsocks"}
            group["EntryGroup"]["now"] = "US-2"
            clash_responses["/connections"]["connections"][0]["chains"] = ["US-2", "EntryGroup"]
            shifted = run([controls, "status", "--egress"], env=env)
            assert shifted.returncode == 1 and "differs from the bound node" in shifted.stdout, shifted
            shifted_json = run([controls, "status", "--json"], env=env)
            checks = json.loads(shifted_json.stdout)["checks"]
            assert checks["clash_rules"]["status"] == checks["clash_connections"]["status"] == "fail", checks
            group["EntryGroup"]["now"] = "US-1"
            clash_responses["/connections"]["connections"][0]["chains"] = ["US-1", "EntryGroup"]
            recovered = run([controls, "status", "--egress"], env=env)
            assert recovered.returncode == 0, recovered
        finally:
            clash_srv.shutdown()
            clash_srv.server_close()
            proxy_srv.close()

    print("[PASS] extended guest checks, mount_boundary parser, firewall note, and egress_gate compat")


def test_guest_firefox_audit():
    """Verify guest-firefox-audit.py stopped fast-fail, collector loopback security, and FuckClaude CN scoring vectors."""
    audit_py = REPO / "host/guest-firefox-audit.py"

    # 1. Stopped VM fast-fail (no SSH, no Firefox start)
    with tempfile.TemporaryDirectory(prefix="sandbox-audit-vm-") as td:
        tmp = Path(td)
        fake_bin = tmp / "bin"
        fake_bin.mkdir()
        fake_lima = write_mock_limactl(fake_bin, tmp / "calls.log", mode="stopped")
        state_dir = tmp / "state"
        state_dir.mkdir()
        env_text = (REPO / "envs/example/env.sh").read_text(encoding="utf-8")
        env_text = re.sub(r'LIMA_BIN="[^"]*"', f'LIMA_BIN="{fake_lima}"', env_text)
        (state_dir / "env.sh").write_text(env_text, encoding="utf-8")
        r_stopped = run([sys.executable, "-I", str(audit_py), "--mode", "local", str(state_dir)])
        assert r_stopped.returncode == 0, r_stopped.stderr
        d_stopped = json.loads(r_stopped.stdout)
        assert d_stopped["status"] == "not_run" and d_stopped["reason"] == "vm_not_running"

    # 2. Direct collector tests (inactive fast-fail, valid callback + replay/size/json rejections, timeout, session change)
    ns = {}
    exec(compile(audit_py.read_text(encoding="utf-8"), str(audit_py), "exec"), ns)
    collector_src = ns["GUEST_COLLECTOR_SOURCE"]

    def run_collector_case(session_sh_body, systemctl_body, extra_env=None, start_if_needed=False, monitor=False):
        with tempfile.TemporaryDirectory(prefix="sandbox-collector-") as td:
            c_home = Path(td) / "home"
            (c_home / ".local/bin").mkdir(parents=True)
            sess_sh = c_home / ".local/bin/claude-browser-session.sh"
            sess_sh.write_text(session_sh_body, encoding="utf-8")
            sess_sh.chmod(0o700)
            c_bin = Path(td) / "bin"
            c_bin.mkdir()
            sys_ctl = c_bin / "systemctl"
            sys_ctl.write_text(systemctl_body, encoding="utf-8")
            sys_ctl.chmod(0o700)
            env_c = make_isolated_env(c_home, c_bin, extra=extra_env)
            args = ["start-if-needed"] if start_if_needed else []
            if monitor:
                sudo = c_bin / "sudo"
                sudo.write_text('#!/bin/sh\n[ "$1 $2 $3 $4 $5" = "-n -u fixture -H --" ] || exit 9\nshift 5\nexec "$@"\n')
                sudo.chmod(0o700)
                source = "collector = " + repr(collector_src) + "\n" + ns["GUEST_MONITOR_SOURCE"]
                source = source.replace("user, port, *args =", """
def snapshot(port):
    age = time.monotonic() - started if "started" in globals() else -1
    n = 2 * sum(age >= t for t in (0.03, 0.13, 0.33, 0.73, 1.53, 3.13))
    large = int(age >= 0.5) + int(age >= 2.7)
    return "verified", "1", n + large, 48*n + 1280*large
user, port, *args =""")
                if isinstance(monitor, str):
                    source = source.replace("user, port, *args =", monitor + "\nuser, port, *args =")
                return run([sys.executable, "-I", "-", "fixture", "17898", *args], input=source, env=env_c, timeout=25)
            return run([sys.executable, "-I", "-", "local", *args], input=collector_src, env=env_c)

    # 2a. Inactive browser -> fast not_run without calling open
    t0 = time.monotonic()
    r_inact = run_collector_case(
        '#!/bin/sh\n[ "$1" = audit-open ] && [ "$3" = existing-only ] || exit 9\necho inactive\n',
        '#!/bin/sh\necho ""\n',
    )
    assert r_inact.returncode == 0 and (time.monotonic() - t0) < 2.0
    assert json.loads(r_inact.stdout) == {"status": "not_run", "reason": "browser_not_running"}

    # 2b. Valid callback + rejects oversized (>16KB -> 413), malformed JSON (400), replay (410)
    with tempfile.TemporaryDirectory(prefix="sandbox-cb-") as td:
        probe_res_path = Path(td) / "probe_res.json"
        open_client_py = f"""#!/usr/bin/env python3
import http.client, json, subprocess, sys, time
from pathlib import Path
from urllib.parse import urlsplit

cmd = sys.argv[1]
if cmd == "audit-open":
    kind = "temporary" if sys.argv[3] == "start-if-needed" else "existing"
    print(kind, subprocess.check_output(["systemctl"], text=True).strip(), flush=True)
    url = sys.argv[2]
    parsed = urlsplit(url)
    host = parsed.netloc
    path = parsed.path
    assert path.startswith("/check/")
    report_path = "/report/" + path.split("/check/", 1)[1]
    res = {{}}

    conn = http.client.HTTPConnection(host, timeout=3)
    started = time.monotonic()
    conn.request("GET", path, headers={{"Host": host}})
    g = conn.getresponse()
    res["page_wait"] = time.monotonic() - started
    res["get_status"] = g.status
    res["cache_ctrl"] = g.getheader("Cache-Control")
    res["csp"] = g.getheader("Content-Security-Policy")
    g.read()
    conn.close()

    # Oversized 413
    conn = http.client.HTTPConnection(host, timeout=3)
    big = b"{{}}" + (b" " * 17000)
    conn.request("POST", report_path, body=big, headers={{"Host": host, "Origin": f"http://{{host}}", "Content-Length": str(len(big))}})
    res["big_status"] = conn.getresponse().status
    conn.close()

    # Malformed JSON 400
    conn = http.client.HTTPConnection(host, timeout=3)
    bad = b"{{not-json"
    conn.request("POST", report_path, body=bad, headers={{"Host": host, "Origin": f"http://{{host}}", "Content-Length": str(len(bad))}})
    res["bad_status"] = conn.getresponse().status
    conn.close()

    # Valid POST 200 (after testing strict Origin enforcement without consuming token)
    conn = http.client.HTTPConnection(host, timeout=3)
    payload = {{
        "timezone": "America/Los_Angeles",
        "language": "en-US",
        "arbitrary_extra_key": "should_be_stripped",
        "webrtc": {{"state": "ok", "has_mdns": True, "has_host_ip": False, "has_srflx_ip": False, "ip_count": 0, "labels": ["mdns", "192.168.1.50", "bad_label"], "gathering_state": "complete", "timed_out": False, "error": None}},
    }}
    payload["webrtc"].update({{}})  # first sample
    good = json.dumps(payload).encode()
    conn.request("POST", report_path, body=good, headers={{"Host": host, "Content-Length": str(len(good))}})
    res["missing_origin_status"] = conn.getresponse().status
    conn.close()

    conn = http.client.HTTPConnection(host, timeout=3)
    conn.request("POST", report_path, body=good, headers={{"Host": host, "Origin": "https://evil.example", "Content-Length": str(len(good))}})
    res["bad_origin_status"] = conn.getresponse().status
    conn.close()

    conn = http.client.HTTPConnection(host, timeout=3)
    conn.request("POST", report_path, body=good, headers={{"Host": host, "Origin": f"http://{{host}}", "Content-Length": str(len(good))}})
    response = conn.getresponse()
    res["ok_status"] = response.status
    retry = json.loads(response.read()).get("retry")
    conn.close()

    # Replay 410
    conn = http.client.HTTPConnection(host, timeout=3)
    conn.request("POST", report_path, body=good, headers={{"Host": host, "Origin": f"http://{{host}}", "Content-Length": str(len(good))}})
    res["replay_status"] = conn.getresponse().status
    conn.close()

    if retry:
        assert retry not in report_path and res["replay_status"] == 410
        payload["webrtc"].update({{}})  # second sample
        conn = http.client.HTTPConnection(host, timeout=3)
        conn.request("POST", "/report/" + retry, body=json.dumps(payload).encode(), headers={{"Origin": f"http://{{host}}"}})
        response = conn.getresponse()
        assert response.status == 200 and json.loads(response.read()) == {{"ok": True}}
        conn.close()
        res["retried"] = True

    Path({str(probe_res_path)!r}).write_text(json.dumps(res), encoding="utf-8")
    if kind == "temporary":
        sys.stdin.read()
        Path({str(probe_res_path.with_suffix(".closed"))!r}).touch()
    sys.exit(0)
"""
        r_cb = run_collector_case(
            open_client_py,
            '#!/bin/sh\necho "inv_steady_1"\n',
        )
        assert r_cb.returncode == 0, r_cb.stderr
        cb_out = json.loads(r_cb.stdout)
        assert cb_out["status"] == "ok" and cb_out["invocation_id"] == "inv_steady_1"
        assert cb_out["temporary_session"] is False
        assert cb_out["observed"]["timezone"] == "America/Los_Angeles"
        assert "arbitrary_extra_key" not in cb_out["observed"], cb_out["observed"]
        assert cb_out["observed"]["webrtc"]["labels"] == ["mdns"], cb_out["observed"]["webrtc"]
        assert cb_out["observed"]["webrtc"]["state"] == "error"
        probe_res = json.loads(probe_res_path.read_text(encoding="utf-8"))
        assert probe_res["get_status"] == 200 and probe_res["cache_ctrl"] == "no-store"
        assert "script-src 'nonce-" in probe_res["csp"]
        assert probe_res["big_status"] == 413
        assert probe_res["bad_status"] == 400
        assert probe_res["missing_origin_status"] == 403
        assert probe_res["bad_origin_status"] == 403
        assert probe_res["ok_status"] == 200
        assert probe_res["replay_status"] == 410

        r_cold = run_collector_case(open_client_py, '#!/bin/sh\necho inv_temp\n', start_if_needed=True)
        assert json.loads(r_cold.stdout)["temporary_session"] is True
        assert probe_res_path.with_suffix(".closed").exists()
        assert json.loads(probe_res_path.read_text())["page_wait"] < 1.6
        probe_res_path.with_suffix(".closed").unlink()

        # Exercise the real SSH-side pipe protocol, keeping sudo, nft and Firefox synthetic.
        delayed = open_client_py.replace("g.read()", "g.read(); time.sleep(6)")
        delayed = delayed.replace('["mdns", "192.168.1.50", "bad_label"]', '["mdns"]')
        delayed = delayed.replace('"complete", "timed_out": False', '"gathering", "timed_out": True')
        monitored = run_collector_case(delayed, '#!/bin/sh\necho inv_temp\n', start_if_needed=True, monitor=True)
        assert monitored.returncode == 0, monitored.stderr
        assert 1.9 <= json.loads(probe_res_path.read_text())["page_wait"] < 3
        assert probe_res_path.with_suffix(".closed").exists()
        measured = json.loads(monitored.stdout)
        assert measured["udp_evidence"] == "stun_retry_pattern" and measured["temporary_session"]
        assert ns["score_observation"](measured["observed"], "stun",
                                       udp_evidence=measured["udp_evidence"])["webrtc_state"] == "isolated"

        # Same collector, one-use report IDs and fresh control windows. Co-locate a large drop
        # with the last pair, leaving the first round short of the existing proof threshold.
        mixed = """
def snapshot(port):
    if attempt and len(samples) <= 4:
        return samples[0][1]
    age = time.monotonic() - started if "started" in globals() else -1
    n = 2 * sum(age >= t for t in (0.03, 0.13, 0.33, 0.73, 1.53, 3.13))
    large = int(not attempt and age >= 3.13)
    return "verified", "1", 13*attempt + n + large, 1856*attempt + 48*n + 1280*large
"""
        probe_res_path.with_suffix(".closed").unlink()
        two_rounds = delayed.replace("if retry:", "if retry:\n        time.sleep(6)")
        repeated = run_collector_case(two_rounds, '#!/bin/sh\necho inv_temp\n', start_if_needed=True, monitor=mixed)
        assert repeated.returncode == 0, repeated.stderr
        measured = json.loads(repeated.stdout)
        assert measured["udp_details"] == ["mixed_retries", "stun_retry_pattern"], measured
        assert measured["temporary_session"] and probe_res_path.with_suffix(".closed").exists()
        assert json.loads(probe_res_path.read_text())["retried"]

        # Advance only the monitor clock. The guest callback, pipes and browser lifetime are real.
        fast = """
from types import SimpleNamespace
clock = 0.0
def advance(dt):
    global clock
    clock += dt
time = SimpleNamespace(monotonic=lambda: clock, sleep=advance)
select.select = lambda r,w,x,dt: (advance(dt + 0.001), [], [])
""" + mixed
        existing = delayed.replace("time.sleep(6)", "pass")
        def exercise(client=existing, script=fast):
            r = run_collector_case(client, '#!/bin/sh\necho inv_steady\n', monitor=script)
            assert r.returncode == 0, r.stderr
            sample = json.loads(r.stdout)
            assert sample["temporary_session"] is False
            return sample, ns["score_observation"](sample["observed"], "stun", udp_evidence=sample["udp_evidence"])

        for fault in ("drift", "unavailable", "interface"):
            # The browser gets no script, even on a failure before the first pair of samples.
            client = existing.replace("g.read(); pass", """page = g.read()
    assert g.status == 409 and b'stun:' not in page and b'<script' not in page
    Path(""" + repr(str(probe_res_path)) + """).write_text("blocked")
    sys.exit(0)""")
            script = fast + "\ndef snapshot(port): return " + (repr(fault) if fault != "interface" else
                "('verified',len(samples),0,0)")
            probe_res_path.unlink(missing_ok=True)
            blocked = run_collector_case(client, '#!/bin/sh\necho inv_steady\n', monitor=script)
            assert blocked.returncode == 0, blocked.stderr
            assert json.loads(blocked.stdout)["reason"] == "isolation_unverified"
            assert probe_res_path.read_text() == "blocked"

        sample, scored = exercise()
        assert sample["udp_details"] == ["mixed_retries", "stun_retry_pattern"]
        assert scored["webrtc_state"] == "isolated" and not scored["coverage"]["complete"]
        sample, scored = exercise(script=fast.replace("not attempt and age", "age"))
        assert sample["udp_details"] == ["mixed_retries"] * 2
        assert scored["webrtc_state"] == "stun_timeout_no_ip" and scored["score"] is None
        for change, expected in ((dict(error="701"), "probe_error"), (dict(has_host_ip=True), "ip_exposed_incomplete"),
                                 (dict(labels=["public_ip"]), "ip_exposed_incomplete"), (dict(ip_count=1), "ip_exposed_incomplete"),
                                 (dict(has_mdns=False), "invalid_sample"), (dict(gathering_state="new"), "setup_failed")):
            for index, at in enumerate(("first", "second"), 1):
                client = existing.replace("update({})  # " + at, f"update({change!r})  # " + at)
                sample, scored = exercise(client)
                assert len(sample["udp_details"]) == index
                assert scored["webrtc_state"] == expected, (change, scored["webrtc_state"])
        for fault, reason in (('"unavailable"', "unavailable"), ('("verified","2",13,1856)', "drift")):
            sample, scored = exercise(script=fast.replace("return samples[0][1]", "return " + fault))
            assert sample["udp_details"] == [reason] and scored["webrtc_state"] != "isolated"
            assert not json.loads(probe_res_path.read_text()).get("retried")

        # 2c. Session InvocationID changed between open and post -> session_changed
        cnt_file = Path(td) / "inv_cnt"
        cnt_file.write_text("0", encoding="utf-8")
        sys_changing = f"""#!/usr/bin/env python3
from pathlib import Path
p = Path({str(cnt_file)!r})
n = int(p.read_text()) + 1
p.write_text(str(n))
print("inv_1" if n == 1 else "inv_2")
"""
        r_chg = run_collector_case(open_client_py, sys_changing)
        assert json.loads(r_chg.stdout) == {"status": "error", "reason": "session_changed"}

    # 2d. Timeout when browser never posts back
    with tempfile.TemporaryDirectory() as td:
        marker = Path(td) / "closed"
        r_to = run_collector_case(
            f'#!/bin/sh\necho "temporary inv_1"\ncat >/dev/null\ntouch "{marker}"\n',
            '#!/bin/sh\necho "inv_1"\n',
            extra_env={"SANDBOX_AUDIT_WAIT_TIMEOUT": "0.3"}, start_if_needed=True,
        )
        assert json.loads(r_to.stdout) == {"status": "error", "reason": "timeout"} and marker.exists()

    # Compare the managed template with live and persisted rules, not an aggregate UDP count.
    from types import SimpleNamespace
    from unittest.mock import patch
    import runpy
    panel = runpy.run_path(str(REPO / "host/status-panel.py"))
    def host_report(report):
        config = dict(LIMA_BIN="fixture", LIMA_HOME="/fixture", LIMA_INSTANCE="demo", GUEST_USER="fixture",
                      VM_TUNNEL_PORT="17898", SSH_HOST="fixture", EGRESS_TZ="UTC")
        replies = [SimpleNamespace(returncode=0, stdout="Running"),
                   SimpleNamespace(stdout='{"status":"not_run","reason":"browser_not_running"}'),
                   SimpleNamespace(), SimpleNamespace(stdout=json.dumps(report))]
        with patch.dict(ns, load_env=lambda _: config), patch("subprocess.run", side_effect=replies) as calls:
            audit = ns["run_audit"](REPO, "stun", start_if_needed=True)
        assert [call.kwargs["timeout"] for call in calls.call_args_list] == [10, 55, 35, 95]
        return audit

    report = host_report(measured)
    assert report["webrtc_attempts"] == [
        dict(webrtc_state="stun_timeout_no_ip", udp_evidence="inconclusive", udp_detail="mixed_retries"),
        dict(webrtc_state="isolated", udp_evidence="stun_retry_pattern", udp_detail="stun_retry_pattern"),
    ]
    view = panel["firefox_webrtc"](report, True)
    assert view["state"] == "pass" and "补测一次" in view["detail"]
    invalid = panel["firefox_webrtc"](dict(report, webrtc_state="invalid_sample"), True)
    assert invalid["state"] == "unknown" and invalid["detail"].count("补测一次") == 1
    assert "webrtc_attempts" not in host_report(dict(measured, udp_details=["private fixture text"]))
    monitor = {}
    exec(ns["GUEST_MONITOR_SOURCE"].split("user, port, *args =")[0], monitor)
    firewall = (REPO / "templates/guest/managed/firewall.nft.tmpl").read_text()
    disk = firewall.replace("$phy", "enp0s1").replace("$mihomo_uid", "998").replace("__VM_TUNNEL_PORT__", "17898")
    live = disk.replace("counter", "counter packets 10 bytes 480")
    def read(path):
        return {"/etc/nftables.conf": disk, "/etc/resolv.conf": "nameserver 127.0.0.1"}.get(str(path), "1")
    with patch.object(Path, "read_text", read), patch("pwd.getpwnam", return_value=SimpleNamespace(pw_uid=998)), \
            patch("subprocess.run", return_value=SimpleNamespace(stdout=live)) as nft:
        sample = monitor["snapshot"]("17898")
        assert sample[2:] == (10, 480), sample
        assert nft.call_args.args[0] == ["sudo", "-n", "nft", "list", "table", "inet", "claude_egress"]
        assert monitor["snapshot"]("17999") == "drift"
        for bad in (live.replace("tun0", "tun1"), live.replace("meta l4proto udp", "udp dport 53"),
                    live.replace("policy drop;", "policy drop;\n accept"), live.replace("udp counter", "udp accept\n counter")):
            nft.return_value.stdout = bad
            assert monitor["snapshot"]("17898") == "drift"
        nft.side_effect = OSError
        assert monitor["snapshot"]("17898") == "unavailable"

    # Replay actual counter deltas. Missing timestamps are quiet polling windows.
    def replay(events, control=(1,1280), detail=False):
        samples = [(-0.11, sample)]
        count, size = sample[2:]
        for stamp, n, total in [(0, *control), *events, (6.01,0,0)]:
            if stamp - samples[-1][0] > 0.20:
                samples.append((stamp - 0.11, (*sample[:2], count, size)))
            count += n
            size += total
            samples.append((stamp, (*sample[:2], count, size)))
        reason = monitor["udp_detail"](samples, 0)
        return reason if detail else monitor["evidence"](reason)

    first = [(0.23,1,1280),(1.01,3,144),(1.13,2,1328),(1.25,3,1376),(1.48,2,2560),
             (1.72,2,96),(2.43,2,96),(3.81,1,1280),(4.05,2,96),(4.17,2,2560),
             (4.29,1,1280),(4.40,2,2560),(4.64,2,2560)]
    second = [(0.22,1,1280),(1.02,2,96),(1.13,2,96),(1.26,3,2608),(1.37,1,48),
              (1.50,1,1280),(1.61,1,1280),(1.73,2,96),(2.54,2,96),(3.83,1,1280),
              (4.07,2,96),(4.19,1,1280)]
    warm = [(t,2,96) for t in (0.10,0.21,0.41,0.80,1.59,3.19)]
    preheated = [(t,2,96) for t in (0.32,0.43,0.65,1.09,1.89)] + [(2.1,1,1280),(2.46,1,1280),(3.48,2,96)]
    background = [(1.2,1,1280),(2.4,1,48),(2.5,1,48),(3.0,2,96),(5.4,2,96)]
    pattern = "stun_retry_pattern"
    for trace in (first, second, warm, preheated, [(t + 0.52,n,size) for t,n,size in warm],
                  [warm[0], *warm[3:]],
                  warm[:3] + [(0.80,3,1376)] + warm[4:], warm[:-1] + [(3.12,1,48),(3.23,1,48)]):
        assert replay(trace) == pattern, trace
        assert replay(trace, (1,48)) == "inconclusive"
    for trace in ([], [(0.12,12,576)], warm[:3], warm[-2:], warm[:-1], warm + [(4.1,1,48)],
                  background, [(t - 0.8,n,size) for t,n,size in background], first[:8] + [(4.014,3,1376)],
                  [(1.7,2,96),(2.3,1,48),(2.9,2,96),(4.6,2,96)], [(0.10,1,48), *warm[3:]],
                  [(t,1,48) for t,_,_ in warm], [(t,2,2560) for t,_,_ in warm],
                  [(t,3,1376) for t,_,_ in warm], [(t,2,112) for t,_,_ in warm],
                  [(1.54,2,96),(3.08,2,96),(4.51,1,48),(4.62,1,48)],
                  [(t,2,96) for t in (0.1,1.1,2.1,3.1)], [(i/10,1,48) for i in range(1,60)],
                  warm[:3] + [(0.80,3,1376),(1.59,3,1376)] + warm[-1:]):
        assert replay(trace, (0,0)) == "inconclusive", trace
    assert replay(warm + [(4.1,-1,-48)]) == "drift"
    assert replay(warm + [(4.1,-1,-48)], (1,48)) == "drift"
    assert replay(warm + [(4.1,0,48)]) == "drift"
    assert monitor["udp_detail"]([(0,sample), (0.1,("changed", *sample[1:]))], 0) == "drift"
    assert monitor["udp_detail"]([(0,sample), (0.1,"unavailable")], 0) == "unavailable"
    assert replay([], (0,0), True) == "no_drops"
    assert replay(warm[:-1] + [(3.19,3,1376)], detail=True) == "mixed_retries"
    for trace in (background, [(1.2,2,2560), *background[1:]], warm[:-1],
                  [(t,3,1376) for t,_,_ in warm], [(t,2,2560) for t,_,_ in warm]):
        assert replay(trace, detail=True) == "insufficient_pattern"

    # 3. Exact FuckClaude CN scoring vectors via --score-stdin
    def score_vec(payload, mode="local", expected_tz="America/Los_Angeles"):
        r = run(
            [sys.executable, "-I", str(audit_py), "--score-stdin", "--mode", mode, "--expected-tz", expected_tz],
            input=json.dumps(payload),
        )
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)

    clean_base = {
        "timezone": "America/Los_Angeles",
        "timezoneOffset": 480,
        "language": "en-US",
        "languages": ["en-US", "en"],
        "intlLocale": "en-US",
        "canvasAvailable": True,
        "scFonts": [],
        "tcFonts": [],
        "vendorFonts": [],
        "webrtc": {
            "state": "ok", "has_mdns": True, "has_host_ip": False, "has_srflx_ip": False,
            "ip_count": 0, "labels": ["mdns"], "gathering_state": "complete", "timed_out": False, "error": None,
        },
        "userAgent": "Mozilla/5.0 (X11; Linux aarch64; rv:128.0) Gecko/20100101 Firefox/128.0",
        "platform": "Linux aarch64",
        "brands": [],
        "env_probe": {
            "webdriver": False,
            "userAgent": "Mozilla/5.0 (X11; Linux aarch64; rv:128.0) Gecko/20100101 Firefox/128.0",
            "brands": [],
            "blink": False,
            "mobile": False,
            "hasChromeObject": False,
            "notificationPermission": "default",
            "permissionsState": None,
        },
        "device": {"platform": "Linux aarch64", "screen": {"width": 1440, "height": 900, "dpr": 1}, "webgl_renderer": "llvmpipe"},
    }

    # 3a. Clean US Linux profile: local vs stun complete
    v_local = score_vec(clean_base, mode="local")
    assert v_local["score"] is None and v_local["band"] is None
    assert v_local["coverage"] == {"measured": 9, "total": 10, "complete": False, "note": "webrtc_local_only"}
    assert v_local["tz_matches_expected"] is True
    sigs_local = {s["id"]: s for s in v_local["signals"]}
    assert sigs_local["emoji"]["contribution"] == 2
    assert sigs_local["webrtcLeak"]["status"] == "local_only"
    env_map = {e["id"]: e for e in v_local["env_checks"]}
    assert env_map["chrome-object"]["status"] == "na" and env_map["notification-permission"]["status"] == "na"
    assert v_local["device"]["renderer_class"] == "software" and v_local["device"]["screen"] == "1440x900" and v_local["device"]["dpr"] == 1
    assert sigs_local["emoji"]["status"] == "hit" and sigs_local["timezone"]["status"] == "clear"

    v_stun = score_vec(clean_base, mode="stun")
    assert v_stun["score"] == 2 and v_stun["band"] == "low" and v_stun["coverage"]["complete"] is True

    # 3b. High-risk CN profile (exact half-up rounding: 24+18+13+8+5+8+4+4+2+1 = 87)
    cn_vec = {
        **clean_base,
        "timezone": "Asia/Shanghai",
        "timezoneOffset": -480,
        "language": "zh-CN",
        "languages": ["zh-CN", "zh"],
        "intlLocale": "zh-CN",
        "scFonts": ["Microsoft YaHei", "Noto Sans CJK SC"],
        "vendorFonts": ["MiSans"],
        "webrtc": {
            "state": "ok", "has_mdns": False, "has_host_ip": False, "has_srflx_ip": True,
            "ip_count": 1, "labels": ["public_ip"], "gathering_state": "complete", "timed_out": False, "error": None,
        },
        "userAgent": "Mozilla/5.0 (Linux; Android 14; Xiaomi 14) MicroMessenger/8.0",
        "platform": "Linux armv8l",
    }
    v_cn = score_vec(cn_vec, mode="stun")
    assert v_cn["score"] == 87 and v_cn["band"] == "high" and v_cn["tz_matches_expected"] is False
    sigs_cn = {s["id"]: s for s in v_cn["signals"]}
    assert sigs_cn["fonts"]["contribution"] == 13 and sigs_cn["deviceVendor"]["contribution"] == 4 and sigs_cn["emoji"]["contribution"] == 1

    # 3c. TW exclusion (Asia/Taipei & ["zh-TW", "zh", "en"] = 0)
    tw_vec = {
        **clean_base,
        "timezone": "Asia/Taipei",
        "timezoneOffset": -480,
        "language": "zh-TW",
        "languages": ["zh-TW", "zh", "en-US"],
        "intlLocale": "zh-TW",
    }
    v_tw = score_vec(tw_vec, mode="stun")
    sigs_tw = {s["id"]: s for s in v_tw["signals"]}
    assert sigs_tw["timezone"]["contribution"] == 0
    assert sigs_tw["language"]["contribution"] == 0
    assert sigs_tw["intlLocale"]["contribution"] == 0

    # 3d. HK partial score (0.6*24=14, 0.5*18=9, 0.5*4=2)
    hk_vec = {**clean_base, "timezone": "Asia/Hong_Kong", "languages": ["zh-HK"], "intlLocale": "zh-HK"}
    sigs_hk = {s["id"]: s for s in score_vec(hk_vec, mode="stun")["signals"]}
    assert sigs_hk["timezone"]["contribution"] == 14
    assert sigs_hk["language"]["contribution"] == 9
    assert sigs_hk["intlLocale"]["contribution"] == 2

    # 3e. Neither timeout nor error 701 establishes a UDP block.
    to_vec = {
        **clean_base,
        "webrtc": {
            "state": "ok", "has_mdns": False, "has_host_ip": False, "has_srflx_ip": False,
            "ip_count": 0, "labels": [], "gathering_state": "gathering", "timed_out": True, "error": None,
        },
    }
    v_to = score_vec(to_vec, mode="stun")
    assert v_to["score"] is None and v_to["coverage"]["measured"] == 9
    assert v_to["webrtc_state"] == "stun_timeout_no_ip"
    assert v_to["signals"][4]["status"] == "unknown"

    err701_vec = {
        **clean_base,
        "webrtc": {
            "state": "ok", "has_mdns": True, "has_host_ip": False, "has_srflx_ip": False,
            "ip_count": 0, "labels": ["mdns"], "gathering_state": "complete", "timed_out": False, "error": "701",
        },
    }
    v_701 = score_vec(err701_vec, mode="stun")
    assert v_701["score"] is None and v_701["coverage"]["measured"] == 9
    assert v_701["webrtc_state"] == "probe_error"
    assert v_701["signals"][4]["status"] == "unknown"

    to_local_ip_vec = {
        **clean_base,
        "webrtc": {
            "state": "ok", "has_mdns": False, "has_host_ip": True, "has_srflx_ip": False,
            "ip_count": 1, "labels": ["private_ip", "192.168.1.10", "bogus"], "gathering_state": "gathering", "timed_out": True, "error": None,
        },
    }
    v_to_ip = score_vec(to_local_ip_vec, mode="stun")
    assert v_to_ip["score"] is None and v_to_ip["band"] is None and v_to_ip["coverage"]["complete"] is False
    assert v_to_ip["webrtc_state"] == "ip_exposed_incomplete" and v_to_ip["webrtc_scope"] == "private_ip"
    w_sig = {s["id"]: s for s in v_to_ip["signals"]}["webrtcLeak"]
    assert w_sig["status"] == "unknown" and "192.168.1.10" not in w_sig["raw"] and "bogus" not in w_sig["raw"]

    for payload, expected in ((to_vec,"isolated"), (err701_vec,"probe_error"), (to_local_ip_vec,"ip_exposed_incomplete"),
                              (clean_base,"complete_mdns_only"), (cn_vec,"ip_exposed")):
        result = ns["score_observation"](payload, "stun", udp_evidence="stun_retry_pattern")
        assert result["webrtc_state"] == expected
        if expected == "isolated":
            assert result["score"] is None and result["coverage"]["measured"] == 9
    assert ns["score_observation"](to_vec,"stun",udp_evidence="repeated_drop")["webrtc_state"] != "isolated"
    assert ns["score_observation"](clean_base,"stun",udp_evidence="drift")["webrtc_state"] == "isolation_changed"
    assert ns["score_observation"](to_vec,"local",udp_evidence="stun_retry_pattern")["webrtc_state"] == "local_only_no_ip"
    assert score_vec(dict(to_vec, udp_evidence="stun_retry_pattern"), "stun")["webrtc_state"] == "stun_timeout_no_ip"
    for change in (dict(has_mdns="false"), dict(ip_count=-1), dict(ip_count=True), dict(timed_out=1),
                   dict(error=False), dict(labels=["invalid"]), dict(labels=["mdns"]), dict(gathering_state="complete")):
        report = dict(to_vec, webrtc=dict(to_vec["webrtc"], **change))
        result = ns["score_observation"](report, "stun", udp_evidence="stun_retry_pattern")
        assert result["score"] is None and result["webrtc_state"] not in ("isolated","complete_no_ip","complete_mdns_only")
    for change in (dict(labels=["public_ip"]),dict(has_srflx_ip=True),dict(ip_count=1),dict(has_host_ip=True)):
        report = dict(to_vec, webrtc=dict(to_vec["webrtc"], error="701", **change))
        result = ns["score_observation"](report, "stun", udp_evidence="stun_retry_pattern")
        assert result["webrtc_state"] == "ip_exposed_incomplete"

    api_unavail_vec = {
        **clean_base,
        "webrtc": {"state": "api_unavailable", "has_mdns": False, "has_host_ip": False, "has_srflx_ip": False, "ip_count": 0, "labels": []},
    }
    v_unavail = score_vec(api_unavail_vec, mode="stun")
    assert v_unavail["score"] is None and v_unavail["band"] is None and v_unavail["coverage"]["complete"] is False
    assert {s["id"]: s for s in v_unavail["signals"]}["webrtcLeak"]["status"] == "unknown"

    # 3f. Missing/error signal -> status unknown & score is None
    err_vec = {**clean_base, "timezone": "", "canvasAvailable": False}
    v_err = score_vec(err_vec, mode="stun")
    sigs_err = {s["id"]: s for s in v_err["signals"]}
    assert sigs_err["timezone"]["status"] == "unknown"
    assert sigs_err["fonts"]["status"] == "unknown"
    assert v_err["score"] is None and v_err["coverage"]["complete"] is False

    # 3g. Defensive host scorer rejects ungathered / non-timed-out webrtc payloads in stun mode
    for bogus_gstate in ("new", "gathering", "unknown"):
        v_def = score_vec(
            {
                **clean_base,
                "webrtc": {
                    "state": "ok", "has_mdns": False, "has_host_ip": False, "has_srflx_ip": False,
                    "ip_count": 0, "labels": [], "gathering_state": bogus_gstate, "timed_out": False, "error": None,
                },
            },
            mode="stun",
        )
        assert v_def["score"] is None and v_def["band"] is None and v_def["coverage"]["complete"] is False, bogus_gstate
        assert {s["id"]: s for s in v_def["signals"]}["webrtcLeak"]["status"] == "unknown", bogus_gstate
        assert v_def["webrtc_state"] == "setup_failed", v_def

    # 3h. Execute rendered guest JS probeWebrtc() in Node for createOffer() and setLocalDescription() rejections
    node_bin = resolve_node()
    audit_src = (REPO / "host/guest-firefox-audit.py").read_text(encoding="utf-8")
    js_m = re.search(r'<script nonce="__CSP_NONCE__">\n(.*?)\n</script>', audit_src, re.S)
    assert js_m, "Could not locate guest JS inside host/guest-firefox-audit.py"
    rendered_js = (
        js_m.group(1)
        .replace("__PATH_ID_JSON__", '"tok_test"')
        .replace("__MODE_JSON__", '"stun"')
        .replace("__FONTS_SC__", "[]")
        .replace("__FONTS_TC__", "[]")
        .replace("__FONTS_CN_VENDOR__", "[]")
    )
    node_runner = """
const vm = require("vm");
const [failMode, guestJsB64] = process.argv.slice(1);
const guestJs = Buffer.from(guestJsB64, "base64").toString("utf8");
let posted = null;
let opened = 0, closed = 0;
let settledResolve;
const settled = new Promise(r => { settledResolve = r; });

class FakePC {
  constructor({iceServers}) {
    opened++;
    const hosts = iceServers.map(s => s.urls).join(",");
    if (hosts !== (failMode === "local" ? "" : "stun:stun.l.google.com:19302,stun:stun1.l.google.com:19302"))
      throw Error("unexpected servers");
    this.iceGatheringState = "new";
  }
  createDataChannel() {}
  close() { closed++; }
  createOffer() {
    if (failMode === "createOffer") return Promise.reject(new Error("offer rejected"));
    return Promise.resolve({ type: "offer", sdp: "v=0" });
  }
  setLocalDescription() {
    if (failMode === "setLocalDescription") return Promise.reject(new Error("setLocal rejected"));
    this.iceGatheringState = "gathering";
    if (failMode === "timeout" || (failMode === "retry" && opened === 1)) return Promise.resolve();
    const send = addr => this.onicecandidate({candidate:{candidate:"candidate:1 1 UDP 1 "+addr+" 5000 typ host"}});
    if (failMode === "mdns") send("masked.local");
    if (failMode === "invalid") send("garbage");
    if (failMode === "private" || failMode === "retry") send("fd00::1");
    if (failMode === "noCode" || failMode === "mixed") this.onicecandidateerror({});
    if (failMode === "mixed") { send("192.168.1.5"); send("203.0.113.8"); }
    setTimeout(() => {
      if (failMode === "late") send("203.0.113.8");
      this.iceGatheringState = "complete";
      this.onicegatheringstatechange();
    }, failMode === "late" ? 1250 : 0);
    return Promise.resolve();
  }
}

const ctx = {
  Object, Promise, Set, Array, Number, String, Boolean, Math, Date, Intl, JSON, Error,
  URL, clearTimeout,
  setTimeout: (fn, ms) => {
    if (ms !== (failMode === "local" ? 1000 : 6000)) throw Error("unexpected deadline");
    return setTimeout(fn, ["timeout","retry"].includes(failMode) ? 10 : ms);
  },
  devicePixelRatio: 1,
  screen: { width: 1440, height: 900 },
  navigator: {
    language: "en-US",
    languages: ["en-US"],
    userAgent: "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
    platform: "Linux x86_64",
    webdriver: false,
  },
  document: {
    getElementById: () => ({ textContent: "" }),
    createElement: () => ({ getContext: () => ({ font: "", measureText: () => ({ width: 100 }) }) }),
  },
  RTCPeerConnection: FakePC,
  fetch: (_url, opts) => {
    posted = JSON.parse(opts.body);
    if (opened !== closed || _url !== "/report/" + (opened === 1 ? "tok_test" : "second"))
      throw Error("probe must close before the one-use callback");
    if (failMode === "retry" && opened === 1 && posted.webrtc.timed_out)
      return Promise.resolve({ok:true, json:async () => ({retry:"second"})});
    settledResolve(posted);
    return Promise.resolve({ ok: true, status: 200, json:async () => ({ok:true}) });
  },
};
ctx.window = ctx;
vm.runInNewContext(guestJs, ctx);
settled.then(out => {
  process.stdout.write(JSON.stringify(out));
});
"""
    import base64
    js_b64 = base64.b64encode(rendered_js.encode("utf-8")).decode("ascii")
    for fail_mode in ("createOffer", "setLocalDescription"):
        r_js = run([node_bin, "-e", node_runner, fail_mode, js_b64], timeout=5)
        assert r_js.returncode == 0, (fail_mode, r_js.stderr)
        js_obs = json.loads(r_js.stdout)
        assert js_obs["webrtc"]["state"] == "error", (fail_mode, js_obs)
        assert js_obs["webrtc"]["error"] == "webrtc_setup_failed", (fail_mode, js_obs)
        v_js = score_vec(js_obs, mode="stun")
        assert {s["id"]: s for s in v_js["signals"]}["webrtcLeak"]["status"] == "unknown", (fail_mode, v_js)
        assert v_js["score"] is None and v_js["band"] is None and v_js["coverage"]["complete"] is False, (fail_mode, v_js)

    for case, expected in (("mdns", "complete_mdns_only"), ("empty", "complete_no_ip"), ("invalid", "probe_error"),
                           ("noCode", "probe_error"), ("mixed", "ip_exposed_incomplete"), ("local", "local_only_no_ip"),
                           ("timeout", "stun_timeout_no_ip"), ("private", "ip_exposed"), ("late", "ip_exposed"),
                           ("retry", "ip_exposed")):
        source = rendered_js.replace('const mode = "stun"', 'const mode = "local"') if case == "local" else rendered_js
        js_b64 = base64.b64encode(source.encode()).decode()
        r_js = run([node_bin, "-e", node_runner, case, js_b64], timeout=5)
        assert r_js.returncode == 0, (case, r_js.stderr)
        obs = json.loads(r_js.stdout)
        result = ns["score_observation"](obs, "local" if case == "local" else "stun")
        assert result["webrtc_state"] == expected, (case, obs["webrtc"])
        if case in ("mixed","private","late","retry"):
            assert result["webrtc_scope"] == {"mixed":"both","private":"private_ip","late":"public_ip","retry":"private_ip"}[case]
            assert not any(ip in r_js.stdout for ip in ("203.0.113.8","192.168.1.5","fd00::1"))

    print("[PASS] guest-firefox-audit.py fast-fail, callback boundaries, and FuckClaude CN scoring vectors")


def test_guest_isolation_decision_branches():
    """Execute ctl.sh ISOLATION_PY & REVIEWER_PY decision branches in a completely isolated mock guest filesystem."""
    ctl_text = (REPO / "host/ctl.sh").read_text(encoding="utf-8")
    ctl_text = guest_cli_fixture(ctl_text, b'#!/bin/sh\ntouch "$0.called"\n')
    m = re.search(r"<<'\\''ISOLATION_PY'\\'' \|\| rc=1\n(.*?)\nISOLATION_PY\n", ctl_text, re.S)
    assert m, "Could not extract ISOLATION_PY from host/ctl.sh"
    iso_src_template = m.group(1)

    def run_iso_case(
        egress_tz="America/Los_Angeles",
        system_tz="America/Los_Angeles",
        reviewer_tz="America/Los_Angeles",
        browser_script_tz="America/Los_Angeles",
        browser_script_present=True,
        lang="en_US.UTF-8",
        lc_all="en_US.UTF-8",
        locale_a_out="C\nC.utf8\nen_US.utf8\nPOSIX\n",
        force_not_loadable=False,
        extra_env=None,
        systemd_env="",
        ready=False,
        has_binary=False,
    ):
        with tempfile.TemporaryDirectory(prefix="sandbox-iso-py-") as td:
            root = Path(td)
            etc = root / "etc"
            (etc / "systemd/system/nftables.service.d").mkdir(parents=True)
            (etc / "systemd/system/systemd-networkd.service.d").mkdir(parents=True)
            (root / "proc/sys/net/ipv6/conf/all").mkdir(parents=True)
            (root / "proc/sys/net/ipv6/conf/default").mkdir(parents=True)
            (root / "proc/sys/net/ipv6/conf/lo").mkdir(parents=True)
            home_rev = root / "home/reviewer"
            (home_rev / ".local/bin").mkdir(parents=True)
            binary = home_rev / ".local/bin/claude"
            if has_binary:
                binary.write_text('#!/bin/sh\ntouch "$0.called"\n')
                binary.chmod(0o700)

            zone_src = Path("/usr/share/zoneinfo") / system_tz
            if zone_src.exists():
                (etc / "localtime").symlink_to(zone_src)
            (etc / "timezone").write_text(system_tz + "\n", encoding="utf-8")
            (etc / "resolv.conf").write_text("nameserver 127.0.0.1\n", encoding="utf-8")
            (etc / "systemd/system/nftables.service.d/persist.conf").write_text("[Service]\nExecStop=\n", encoding="utf-8")
            (etc / "systemd/system/systemd-networkd.service.d/require-nftables.conf").write_text(
                "[Unit]\nRequires=nftables.service\nAfter=nftables.service\n", encoding="utf-8",
            )
            for iface in ("all", "default", "lo"):
                (root / f"proc/sys/net/ipv6/conf/{iface}/disable_ipv6").write_text("1\n", encoding="utf-8")
            (root / "proc/mounts").write_text("none / ext4 rw 0 0\n", encoding="utf-8")

            if browser_script_present:
                line_tz = f"export LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 TZ={browser_script_tz}\n" if browser_script_tz else "export LANG=en_US.UTF-8\n"
                (home_rev / ".local/bin/claude-browser-session.sh").write_text("#!/bin/bash\n" + line_tz, encoding="utf-8")

            mbin = root / "bin"
            mbin.mkdir()
            (mbin / "locale").write_text(f"#!/usr/bin/env python3\nimport sys\nsys.stdout.write({locale_a_out!r})\n", encoding="utf-8")
            (mbin / "locale").chmod(0o700)
            (mbin / "ip").write_text("#!/bin/sh\necho '[]'\n", encoding="utf-8")
            (mbin / "ip").chmod(0o700)
            fonts_marker = root / "fc-list.called"
            (mbin / "fc-list").write_text(
                f"#!/bin/sh\ntouch {shlex.quote(str(fonts_marker))}\necho 'DejaVu Sans'\n",
                encoding="utf-8",
            )
            (mbin / "fc-list").chmod(0o700)
            (mbin / "systemctl").write_text(
                f"""#!/usr/bin/env python3
import sys
args = sys.argv[1:]
if "--user" in args and "show-environment" in args:
    sys.stdout.write({systemd_env!r})
elif "systemd-resolved.service" in args:
    print("LoadState=masked")
    print("ActiveState=inactive")
elif "nftables.service" in args:
    print("")
elif "systemd-networkd.service" in args:
    print("Requires=nftables.service")
    print("After=nftables.service")
""",
                encoding="utf-8",
            )
            (mbin / "systemctl").chmod(0o700)
            rev_env = {"PATH": f"{mbin}:/usr/bin:/bin", "TZ": reviewer_tz, "LANG": lang, "LC_ALL": lc_all}
            if extra_env:
                rev_env.update(extra_env)
            (mbin / "sudo").write_text(
                f"""#!/usr/bin/env python3
import os, subprocess, sys
idx = sys.argv.index("--")
cmd_args = sys.argv[idx + 1:]
env = {{**os.environ, **{rev_env!r}}}
for k in ("TZ", "LANG", "LC_ALL"):
    if env.get(k) == "":
        env.pop(k, None)
if {ready!r}:
    assert cmd_args[:3] == ["/usr/bin/python3", "-I", "-"] and cmd_args[-1] == "guest"
else:
    assert cmd_args[:2] == ["/bin/bash", "-lc"]
    cmd_args = ["/bin/sh", "-c", cmd_args[2], "_", *cmd_args[4:]]
p = subprocess.run(cmd_args, input=sys.stdin.read(), text=True, env=env)
sys.exit(p.returncode)
""",
                encoding="utf-8",
            )
            (mbin / "sudo").chmod(0o700)

            patched = iso_src_template.replace('f"/usr/local/bin:/home/{guest_user}/.local/bin"', repr(str(binary.parent)))
            for orig, repl in (
                ("/etc/localtime", str(etc / "localtime")),
                ("/etc/timezone", str(etc / "timezone")),
                ("/etc/resolv.conf", str(etc / "resolv.conf")),
                ("/etc/systemd/system/nftables.service.d/persist.conf", str(etc / "systemd/system/nftables.service.d/persist.conf")),
                ("/etc/systemd/system/systemd-networkd.service.d/require-nftables.conf", str(etc / "systemd/system/systemd-networkd.service.d/require-nftables.conf")),
                ("/proc/sys/net/ipv6/conf/{iface}/disable_ipv6", str(root / "proc/sys/net/ipv6/conf/{iface}/disable_ipv6")),
                ("/proc/mounts", str(root / "proc/mounts")),
                ('f"/home/{guest_user}/.local/bin/claude-browser-session.sh"', f'"{home_rev}/.local/bin/claude-browser-session.sh"'),
            ):
                patched = patched.replace(orig, repl)
            if force_not_loadable:
                patched = patched.replace(
                    "locale.setlocale(locale.LC_ALL, target_loc)",
                    "raise locale.Error('simulated unloadable locale')",
                )

            r = run(
                [sys.executable, "-I", "-", "reviewer", "1000", egress_tz, *(["guest"] if ready else [])],
                input=patched,
                env=make_isolated_env(home_rev, mbin),
            )
            assert r.returncode == 0, f"ISOLATION_PY failed: {r.stderr}"
            assert fonts_marker.exists() is not ready
            assert not binary.with_suffix(".called").exists()
            out = {}
            for ln in r.stdout.splitlines():
                parts = ln.split("\t", 2)
                if len(parts) == 3 and parts[0] == "extra":
                    out[parts[1]] = json.loads(parts[2])
            return out, r.stdout + r.stderr

    # Passive status shares the ready path check without executing the candidate.
    res_ok, _ = run_iso_case()
    assert res_ok["claude_binary"] == {"status": "fail"}
    installed, _ = run_iso_case(has_binary=True)
    assert installed["claude_binary"] == {"status": "pass"}
    assert res_ok["guest_tz"]["status"] == "pass" and res_ok["guest_tz"]["value"] == "matched", res_ok["guest_tz"]
    assert res_ok["guest_locale"]["status"] == "pass" and res_ok["guest_locale"]["value"] == "en_US.UTF-8", res_ok["guest_locale"]
    readiness, _ = run_iso_case(ready=True)
    assert "guest_fonts" not in readiness and readiness["claude_binary"]["status"] == "fail", readiness

    res_no_bs, _ = run_iso_case(browser_script_present=False)
    assert res_no_bs["guest_tz"]["status"] == "unknown" and res_no_bs["guest_tz"]["value"] == "browser_script_unavailable"

    res_bs_empty, _ = run_iso_case(browser_script_tz="")
    assert res_bs_empty["guest_tz"]["status"] == "unknown" and res_bs_empty["guest_tz"]["value"] == "browser_script_unavailable"

    res_tz_mis, _ = run_iso_case(browser_script_tz="America/New_York")
    assert res_tz_mis["guest_tz"]["status"] == "fail" and res_tz_mis["guest_tz"]["value"] == "mismatch"

    res_rev_mis, _ = run_iso_case(reviewer_tz="Asia/Shanghai")
    assert res_rev_mis["guest_tz"]["status"] == "fail" and res_rev_mis["guest_tz"]["value"] == "mismatch"

    # guest_locale branches
    res_fr, _ = run_iso_case(lang="fr_FR.UTF-8", lc_all="")
    assert res_fr["guest_locale"]["status"] == "fail" and res_fr["guest_locale"]["value"] == "unexpected"

    res_zh, _ = run_iso_case(lang="zh_CN.UTF-8", lc_all="")
    assert res_zh["guest_locale"]["status"] == "fail" and res_zh["guest_locale"]["value"] == "zh_locale"

    res_not_gen, _ = run_iso_case(locale_a_out="C\nC.utf8\nPOSIX\n")
    assert res_not_gen["guest_locale"]["status"] == "fail" and res_not_gen["guest_locale"]["value"] == "not_generated"

    res_not_load, _ = run_iso_case(force_not_loadable=True)
    assert res_not_load["guest_locale"]["status"] == "fail" and res_not_load["guest_locale"]["value"] == "not_loadable"

    # claude_env_hygiene never leaks secret values
    secret_sentinel = "SECRET_HYGIENE_SENTINEL_DO_NOT_LEAK_9911"
    proxy_sentinel = "http://proxy-secret-sentinel-8822:8080"
    res_hyg, raw_out = run_iso_case(
        extra_env={"ANTHROPIC_BASE_URL": f"https://example.invalid/{secret_sentinel}"},
        systemd_env=f"HTTP_PROXY={proxy_sentinel}\n",
    )
    assert res_hyg["claude_env_hygiene"]["status"] == "fail"
    assert res_hyg["claude_env_hygiene"]["value"] == "anthropic_base_url_set"
    assert res_hyg["claude_env_hygiene"]["proxy_vars_present"] == ["HTTP_PROXY"]
    assert secret_sentinel not in raw_out and proxy_sentinel not in raw_out

    print("[PASS] ctl.sh guest isolation decision branches (guest_tz, guest_locale, claude_env_hygiene)")


def http_req(origin, method, path, headers=None):
    conn = HTTPConnection(urlsplit(origin).netloc, timeout=6)
    try:
        conn.request(method, path, headers=headers or {})
        resp = conn.getresponse()
        return resp.status, resp.read().decode("utf-8", errors="replace")
    finally:
        conn.close()


def test_blocker1_blocker2_epoch_and_lock_hygiene():
    """Regressions for Blocker 1 (shared lifecycle epoch & stale rejection) and Blocker 2 (close_fds lock release)."""

    # 1. Blocker 1: overlapping delayed /api/status + vm-stop transition, and overlapping /api/egress + second-panel vm-stop
    with tempfile.TemporaryDirectory(prefix="sandbox-epoch-") as td:
        tmp = Path(td)
        state_dir = tmp / "state"
        state_dir.mkdir(mode=0o700)
        shutil.copy2(REPO / "host/status-panel.py", state_dir / "status-panel.py")
        shutil.copy2(REPO / "host/status-panel.html", state_dir / "status-panel.html")
        (state_dir / "env.sh").touch()

        vm_state_file = state_dir / "vm_state"
        vm_state_file.write_text("Running", encoding="utf-8")
        status_entered = state_dir / "status_entered"
        status_release = state_dir / "status_release"
        egress_entered = state_dir / "egress_entered"
        egress_release = state_dir / "egress_release"

        (state_dir / "ctl.sh").write_text(
            f"""#!/usr/bin/env python3
import json, sys, time
from pathlib import Path

cmd = sys.argv[1] if len(sys.argv) > 1 else ""
vm_f = Path({str(vm_state_file)!r})
st_ent = Path({str(status_entered)!r})
st_rel = Path({str(status_release)!r})
if cmd == "status" and sys.argv[2:3] == ["--json"]:
    cur = vm_f.read_text(encoding="utf-8").strip()
    if cur == "Running" and not st_ent.exists():
        st_ent.write_text("1", encoding="utf-8")
        deadline = time.monotonic() + 3.0
        while not st_rel.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
    print(json.dumps({{"environment": "epoch-test", "checks": {{"vm": {{"status": "pass" if cur == "Running" else "stopped", "value": cur}}}}}}))
    sys.exit(0)
if cmd == "vm-stop":
    time.sleep(0.05)
    vm_f.write_text("Stopped", encoding="utf-8")
    st_rel.write_text("1", encoding="utf-8")
    sys.exit(0)
sys.exit(1)
""",
            encoding="utf-8",
        )
        (state_dir / "ctl.sh").chmod(0o700)
        (state_dir / "open-claude-browser.sh").write_text(
            f"""#!/usr/bin/env python3
import json, time
from pathlib import Path
Path({str(egress_entered)!r}).write_text("1", encoding="utf-8")
deadline = time.monotonic() + 3.0
while not Path({str(egress_release)!r}).exists() and time.monotonic() < deadline:
    time.sleep(0.02)
print(json.dumps({{"status": "pass", "actual": {{"ip": "203.0.113.10", "timezone": "America/Los_Angeles"}}}}))
""",
            encoding="utf-8",
        )
        (state_dir / "open-claude-browser.sh").chmod(0o700)

        tok1 = tmp / "tok1"
        srv1 = subprocess.Popen(
            [sys.executable, "-I", str(state_dir / "status-panel.py"), "--no-open", "--write-token-file", str(tok1), str(state_dir)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        srv2 = None
        try:
            origin1 = srv1.stdout.readline().strip()
            wt1 = tok1.read_text(encoding="utf-8").strip()
            _, p1 = http_req(origin1, "GET", "/")
            n1 = re.search(r'<script nonce="([\w-]+)">', p1).group(1)
            h1 = {"Origin": origin1, "X-Panel-Nonce": n1}
            ch1 = {**h1, "X-Panel-Write-Token": wt1}

            # Overlapping /api/status during vm-stop completion must transparently re-run and return fresh Stopped state
            status_res = {}

            def run_status():
                status_res["code"], status_res["body"] = http_req(origin1, "POST", "/api/status", h1)

            t_st = threading.Thread(target=run_status)
            t_st.start()
            deadline = time.monotonic() + 3.0
            while not status_entered.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert status_entered.exists()
            c_stop, _ = http_req(origin1, "POST", "/api/vm/stop", ch1)
            assert c_stop == 202
            t_st.join(timeout=5)
            assert status_res["code"] == 200
            st_data = json.loads(status_res["body"])
            assert st_data["checks"]["vm"]["value"] == "Stopped", st_data
            assert st_data["stale"] is False and st_data["panel"]["generation"] == st_data["panel"]["current_generation"] >= 2

            # Overlapping /api/egress on Panel 1 during Panel 2 completing vm-stop must reject with 409 stale=True
            tok2 = tmp / "tok2"
            srv2 = subprocess.Popen(
                [sys.executable, "-I", str(state_dir / "status-panel.py"), "--no-open", "--write-token-file", str(tok2), str(state_dir)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            origin2 = srv2.stdout.readline().strip()
            wt2 = tok2.read_text(encoding="utf-8").strip()
            _, p2 = http_req(origin2, "GET", "/")
            n2 = re.search(r'<script nonce="([\w-]+)">', p2).group(1)
            ch2 = {"Origin": origin2, "X-Panel-Nonce": n2, "X-Panel-Write-Token": wt2}

            eg_res = {}

            def run_eg():
                eg_res["code"], eg_res["body"] = http_req(origin1, "POST", "/api/egress", h1)

            t_eg = threading.Thread(target=run_eg)
            t_eg.start()
            deadline = time.monotonic() + 3.0
            while not egress_entered.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert egress_entered.exists()
            c2, _ = http_req(origin2, "POST", "/api/vm/stop", ch2)
            assert c2 == 202
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                _, op_b = http_req(origin2, "POST", "/api/operation", {"Origin": origin2, "X-Panel-Nonce": n2})
                if json.loads(op_b)["operation"]["state"] != "running":
                    break
                time.sleep(0.02)
            egress_release.write_text("1", encoding="utf-8")
            t_eg.join(timeout=5)
            assert eg_res["code"] == 409, eg_res
            eg_data = json.loads(eg_res["body"])
            assert eg_data["error"] == "operation_in_progress" and eg_data["stale"] is True, eg_data
        finally:
            if srv2 is not None and srv2.poll() is None:
                srv2.terminate()
                srv2.communicate(timeout=5)
            if srv1.poll() is None:
                srv1.terminate()
                srv1.communicate(timeout=5)

    # 2. Blocker 2: detached background child spawned by fake limactl stop must NEVER retain .vm-lifecycle.lock
    with tempfile.TemporaryDirectory(prefix="sandbox-lock-hygiene-") as td:
        tmp = Path(td)
        fake_home = tmp / "home"
        fake_home.mkdir(mode=0o700)
        fake_bin = tmp / "bin"
        fake_bin.mkdir(mode=0o700)
        state_dir = tmp / "state"
        state_dir.mkdir(mode=0o700)
        shutil.copy2(REPO / "host/ctl.sh", state_dir / "ctl.sh")
        (state_dir / "ctl.sh").chmod(0o700)
        shutil.copy2(REPO / "host/status-panel.py", state_dir / "status-panel.py")
        shutil.copy2(REPO / "host/status-panel.html", state_dir / "status-panel.html")

        lc_state = tmp / "lc.json"
        call_log = tmp / "calls.log"
        write_mock_launchctl(fake_bin, lc_state, call_log)
        pid_file = tmp / "bg_sleep.pid"
        bg_lima = fake_bin / "fake-limactl"
        bg_lima.write_text(
            f"""#!/usr/bin/env python3
import subprocess, sys
from pathlib import Path
args = sys.argv[1:]
if args[:1] == ["list"]:
    print("Running")
    sys.exit(0)
if args[:1] == ["stop"]:
    p = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(2)"],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    Path({str(pid_file)!r}).write_text(str(p.pid), encoding="utf-8")
    sys.exit(0)
sys.exit(1)
""",
            encoding="utf-8",
        )
        bg_lima.chmod(0o700)
        env_text = (REPO / "envs/example/env.sh").read_text(encoding="utf-8")
        env_text = re.sub(r'LIMA_BIN="[^"]*"', f'LIMA_BIN="{bg_lima}"', env_text)
        (state_dir / "env.sh").write_text(env_text, encoding="utf-8")
        iso_env = make_isolated_env(fake_home, fake_bin)

        bg_pids = []
        try:
            # 2a. CLI ctl.sh vm-stop
            r_cli = run([str(state_dir / "ctl.sh"), "vm-stop"], env=iso_env)
            assert r_cli.returncode == 0, r_cli.stderr
            bg_pids.append(int(pid_file.read_text(encoding="utf-8").strip()))
            lfd = os.open(state_dir / ".vm-lifecycle.lock", os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
            try:
                fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(lfd, fcntl.LOCK_UN)
            finally:
                os.close(lfd)

            # 2b. Panel-launched vm-stop
            pid_file.unlink()
            tok_p = tmp / "tok_p"
            srv_p = subprocess.Popen(
                [sys.executable, "-I", str(state_dir / "status-panel.py"), "--no-open", "--write-token-file", str(tok_p), str(state_dir)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=iso_env,
            )
            try:
                orig_p = srv_p.stdout.readline().strip()
                wt_p = tok_p.read_text(encoding="utf-8").strip()
                _, pg_p = http_req(orig_p, "GET", "/")
                n_p = re.search(r'<script nonce="([\w-]+)">', pg_p).group(1)
                c_p, _ = http_req(orig_p, "POST", "/api/vm/stop", {"Origin": orig_p, "X-Panel-Nonce": n_p, "X-Panel-Write-Token": wt_p})
                assert c_p == 202
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    _, ob = http_req(orig_p, "POST", "/api/operation", {"Origin": orig_p, "X-Panel-Nonce": n_p})
                    if json.loads(ob)["operation"]["state"] != "running":
                        break
                    time.sleep(0.02)
                bg_pids.append(int(pid_file.read_text(encoding="utf-8").strip()))
                lfd2 = os.open(state_dir / ".vm-lifecycle.lock", os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
                try:
                    fcntl.flock(lfd2, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(lfd2, fcntl.LOCK_UN)
                finally:
                    os.close(lfd2)
            finally:
                srv_p.terminate()
                srv_p.communicate(timeout=5)
        finally:
            for pid in bg_pids:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass

    print("[PASS] Blocker 1 & 2 regressions (shared lifecycle epoch, stale rejection, and close_fds lock hygiene)")


def test_round2_supervisor_fixes():
    """Verify Fix A (vm-stop resilience on epoch/lock OSError) and Fix B (SIGTERM during vm-start reaps child before releasing lock)."""
    # 1. Fix A1: ctl.sh vm-stop and panel vm_stop still cut tunnel & bootout on unwritable (0400) existing .vm-lifecycle.lock
    with tempfile.TemporaryDirectory(prefix="sandbox-r2-fixa1-") as td:
        tmp = Path(td)
        fake_home = tmp / "home"
        fake_home.mkdir(mode=0o700)
        fake_bin = tmp / "bin"
        fake_bin.mkdir(mode=0o700)
        state_dir = tmp / "state"
        state_dir.mkdir(mode=0o700)
        for rel in ("ctl.sh", "status-panel.py", "status-panel.html"):
            shutil.copy2(REPO / "host" / rel, state_dir / rel)
        (state_dir / "ctl.sh").chmod(0o700)

        lc_state = tmp / "lc.json"
        call_log = tmp / "calls.log"
        write_mock_launchctl(fake_bin, lc_state, call_log)
        cfg = parse_env_sh(REPO / "envs/example/env.sh")
        vm_label = f"local.{cfg['ENV_NAME']}.vm"
        tunnel_label = f"local.{cfg['ENV_NAME']}.proxy-tunnel"
        fake_lima = fake_bin / "fake-limactl"
        fake_lima.write_text(
            "#!/usr/bin/env python3\nimport sys\n"
            "a = sys.argv[1:]\n"
            "if a[:1] == ['list']:\n    print('Running')\n    sys.exit(0)\n"
            "if a[:1] == ['stop']:\n    sys.exit(0)\n"
            "sys.exit(1)\n",
            encoding="utf-8",
        )
        fake_lima.chmod(0o700)
        env_text = (REPO / "envs/example/env.sh").read_text(encoding="utf-8")
        env_text = re.sub(r'LIMA_BIN="[^"]*"', f'LIMA_BIN="{fake_lima}"', env_text)
        (state_dir / "env.sh").write_text(env_text, encoding="utf-8")
        (state_dir / "vm.plist").write_text("<plist/>", encoding="utf-8")
        (state_dir / "proxy-tunnel.plist").write_text("<plist/>", encoding="utf-8")
        iso_env = make_isolated_env(fake_home, fake_bin)
        domain = f"gui/{os.getuid()}"

        def reset_running_state():
            call_log.write_text("", encoding="utf-8")
            lc_state.write_text(
                json.dumps({
                    "loaded": {
                        f"{domain}/{vm_label}": {"state": "running"},
                        f"{domain}/{tunnel_label}": {"state": "running"},
                    },
                    "fail_bootout": [],
                }),
                encoding="utf-8",
            )
            (state_dir / ".tunnel-enabled").write_text("1\n", encoding="utf-8")
            lock_f = state_dir / ".vm-lifecycle.lock"
            if lock_f.exists():
                lock_f.chmod(0o600)
            lock_f.write_text("3\n", encoding="utf-8")
            lock_f.chmod(0o400)

        # 1a. CLI ctl.sh vm-stop with 0400 lock
        reset_running_state()
        r_cli = run([str(state_dir / "ctl.sh"), "vm-stop"], env=iso_env)
        assert r_cli.returncode != 0, "Expected non-zero rc when lock cannot be opened writable"
        assert not (state_dir / ".tunnel-enabled").exists(), ".tunnel-enabled must still be removed on lock open failure"
        logs = call_log.read_text(encoding="utf-8")
        assert f"bootout {domain}/{tunnel_label}" in logs, logs
        assert f"bootout {domain}/{vm_label}" in logs, logs
        lfd = os.open(state_dir / ".vm-lifecycle.lock", os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(lfd, fcntl.LOCK_UN)
        finally:
            os.close(lfd)

        # 1b. Panel vm_stop with 0400 lock
        reset_running_state()
        tok = tmp / "tok"
        srv = subprocess.Popen(
            [sys.executable, "-I", str(state_dir / "status-panel.py"), "--no-open", "--write-token-file", str(tok), str(state_dir)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=iso_env,
        )
        try:
            orig = srv.stdout.readline().strip()
            wt = tok.read_text(encoding="utf-8").strip()
            _, pg = http_req(orig, "GET", "/")
            n = re.search(r'<script nonce="([\w-]+)">', pg).group(1)
            c, _ = http_req(orig, "POST", "/api/vm/stop", {"Origin": orig, "X-Panel-Nonce": n, "X-Panel-Write-Token": wt})
            assert c == 202
            deadline = time.monotonic() + 5.0
            op_state_val = None
            while time.monotonic() < deadline:
                _, ob = http_req(orig, "POST", "/api/operation", {"Origin": orig, "X-Panel-Nonce": n})
                op_state_val = json.loads(ob)["operation"]
                if op_state_val["state"] != "running":
                    break
                time.sleep(0.02)
            assert op_state_val["state"] == "failed" and op_state_val["exit_code"] == 1, op_state_val
            assert not (state_dir / ".tunnel-enabled").exists()
            logs2 = call_log.read_text(encoding="utf-8")
            assert f"bootout {domain}/{tunnel_label}" in logs2 and f"bootout {domain}/{vm_label}" in logs2
        finally:
            srv.terminate()
            srv.communicate(timeout=5)
        (state_dir / ".vm-lifecycle.lock").chmod(0o600)

        # 1c. Simulated ENOSPC inside ctl.sh bump_epoch while lock is RW still completes vm-stop cleanup and exits 1
        reset_running_state()
        (state_dir / ".vm-lifecycle.lock").chmod(0o600)
        ctl_enospc = state_dir / "ctl.sh"
        ctl_enospc.write_text(
            ctl_enospc.read_text(encoding="utf-8").replace(
                "def bump_epoch(lock_fd):",
                "def bump_epoch(lock_fd):\n    raise OSError(errno.ENOSPC, 'No space left on device')",
                1,
            ),
            encoding="utf-8",
        )
        ctl_enospc.chmod(0o700)
        r_enospc = run([str(ctl_enospc), "vm-stop"], env=iso_env)
        assert r_enospc.returncode == 1, (r_enospc.returncode, r_enospc.stderr)
        assert not (state_dir / ".tunnel-enabled").exists()
        logs3 = call_log.read_text(encoding="utf-8")
        assert f"bootout {domain}/{tunnel_label}" in logs3 and f"bootout {domain}/{vm_label}" in logs3
        lfd = os.open(state_dir / ".vm-lifecycle.lock", os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(lfd, fcntl.LOCK_UN)
        finally:
            os.close(lfd)

        # 1d. Simulated ENOSPC in status-panel.py bump_lifecycle_epoch still runs vm_stop cleanup and releases lock
        reset_running_state()
        (state_dir / ".vm-lifecycle.lock").chmod(0o600)
        sp_enospc = state_dir / "status-panel.py"
        sp_enospc.write_text(
            sp_enospc.read_text(encoding="utf-8").replace(
                "def bump_lifecycle_epoch(lock_fd, floor=0):",
                "def bump_lifecycle_epoch(lock_fd, floor=0):\n    raise OSError(errno.ENOSPC, 'No space left on device')",
                1,
            ),
            encoding="utf-8",
        )
        tok_e = tmp / "tok_e"
        srv_e = subprocess.Popen(
            [sys.executable, "-I", str(sp_enospc), "--no-open", "--write-token-file", str(tok_e), str(state_dir)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=iso_env,
        )
        try:
            orig_e = srv_e.stdout.readline().strip()
            wt_e = tok_e.read_text(encoding="utf-8").strip()
            _, pg_e = http_req(orig_e, "GET", "/")
            n_e = re.search(r'<script nonce="([\w-]+)">', pg_e).group(1)
            c_e, _ = http_req(orig_e, "POST", "/api/vm/stop", {"Origin": orig_e, "X-Panel-Nonce": n_e, "X-Panel-Write-Token": wt_e})
            assert c_e == 202
            deadline = time.monotonic() + 5.0
            op_e = None
            while time.monotonic() < deadline:
                _, ob_e = http_req(orig_e, "POST", "/api/operation", {"Origin": orig_e, "X-Panel-Nonce": n_e})
                op_e = json.loads(ob_e)["operation"]
                if op_e["state"] != "running":
                    break
                time.sleep(0.02)
            assert op_e["state"] == "failed" and op_e["exit_code"] == 1, op_e
            assert not (state_dir / ".tunnel-enabled").exists()
            logs4 = call_log.read_text(encoding="utf-8")
            assert f"bootout {domain}/{tunnel_label}" in logs4 and f"bootout {domain}/{vm_label}" in logs4
        finally:
            srv_e.terminate()
            srv_e.communicate(timeout=5)

        # 1e. Real OS EPIPE on stderr + 0400 lock for unmodified CLI ctl.sh vm-stop
        shutil.copy2(REPO / "host/ctl.sh", state_dir / "ctl.sh")
        (state_dir / "ctl.sh").chmod(0o700)
        reset_running_state()
        r_ep, w_ep = os.pipe()
        os.close(r_ep)
        try:
            r_epipe_cli = subprocess.run(
                [str(state_dir / "ctl.sh"), "vm-stop"],
                env=iso_env, capture_output=False, stdout=subprocess.PIPE, stderr=w_ep, text=True,
            )
        finally:
            os.close(w_ep)
        assert r_epipe_cli.returncode == 1, r_epipe_cli.returncode
        assert not (state_dir / ".tunnel-enabled").exists()
        logs5 = call_log.read_text(encoding="utf-8")
        assert f"bootout {domain}/{tunnel_label}" in logs5 and f"bootout {domain}/{vm_label}" in logs5
        lfd = os.open(state_dir / ".vm-lifecycle.lock", os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(lfd, fcntl.LOCK_UN)
        finally:
            os.close(lfd)

        # 1f. Simultaneous ENOSPC in CLI ctl.sh bump_epoch AND stderr still cleans up and exits 1
        reset_running_state()
        (state_dir / ".vm-lifecycle.lock").chmod(0o600)
        ctl_both = state_dir / "ctl.sh"
        ctl_both.write_text(
            ctl_both.read_text(encoding="utf-8").replace(
                "def bump_epoch(lock_fd):",
                "class _EnospcErr:\n    def write(self, _s): raise OSError(errno.ENOSPC, 'No space left on device')\n    def flush(self): raise OSError(errno.ENOSPC, 'No space left on device')\nsys.stderr = _EnospcErr()\ndef bump_epoch(lock_fd):\n    raise OSError(errno.ENOSPC, 'No space left on device')",
                1,
            ),
            encoding="utf-8",
        )
        ctl_both.chmod(0o700)
        r_both_cli = run([str(ctl_both), "vm-stop"], env=iso_env)
        assert r_both_cli.returncode == 1, (r_both_cli.returncode, r_both_cli.stderr)
        assert not (state_dir / ".tunnel-enabled").exists()
        logs6 = call_log.read_text(encoding="utf-8")
        assert f"bootout {domain}/{tunnel_label}" in logs6 and f"bootout {domain}/{vm_label}" in logs6
        lfd = os.open(state_dir / ".vm-lifecycle.lock", os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(lfd, fcntl.LOCK_UN)
        finally:
            os.close(lfd)

        # 1g. Real OS EPIPE on stderr + 0400 lock for unmodified status-panel.py POST /api/vm/stop
        shutil.copy2(REPO / "host/ctl.sh", state_dir / "ctl.sh")
        (state_dir / "ctl.sh").chmod(0o700)
        shutil.copy2(REPO / "host/status-panel.py", state_dir / "status-panel.py")
        reset_running_state()
        tok_g = tmp / "tok_g"
        r_p, w_p = os.pipe()
        os.close(r_p)
        srv_g = subprocess.Popen(
            [sys.executable, "-I", str(state_dir / "status-panel.py"), "--no-open", "--write-token-file", str(tok_g), str(state_dir)],
            stdout=subprocess.PIPE, stderr=w_p, text=True, env=iso_env,
        )
        os.close(w_p)
        try:
            orig_g = srv_g.stdout.readline().strip()
            wt_g = tok_g.read_text(encoding="utf-8").strip()
            _, pg_g = http_req(orig_g, "GET", "/")
            n_g = re.search(r'<script nonce="([\w-]+)">', pg_g).group(1)
            c_g, _ = http_req(orig_g, "POST", "/api/vm/stop", {"Origin": orig_g, "X-Panel-Nonce": n_g, "X-Panel-Write-Token": wt_g})
            assert c_g == 202
            deadline = time.monotonic() + 5.0
            op_g = None
            while time.monotonic() < deadline:
                _, ob_g = http_req(orig_g, "POST", "/api/operation", {"Origin": orig_g, "X-Panel-Nonce": n_g})
                op_g = json.loads(ob_g)["operation"]
                if op_g["state"] != "running":
                    break
                time.sleep(0.02)
            assert op_g["state"] == "failed" and op_g["exit_code"] == 1, op_g
            assert not (state_dir / ".tunnel-enabled").exists()
            logs7 = call_log.read_text(encoding="utf-8")
            assert f"bootout {domain}/{tunnel_label}" in logs7 and f"bootout {domain}/{vm_label}" in logs7
        finally:
            srv_g.terminate()
            srv_g.communicate(timeout=5)
        lfd = os.open(state_dir / ".vm-lifecycle.lock", os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(lfd, fcntl.LOCK_UN)
        finally:
            os.close(lfd)

        # 1h. Simultaneous ENOSPC in status-panel.py bump_lifecycle_epoch AND stderr still returns 202 & cleans up
        reset_running_state()
        (state_dir / ".vm-lifecycle.lock").chmod(0o600)
        sp_both = state_dir / "status-panel.py"
        sp_both.write_text(
            sp_both.read_text(encoding="utf-8").replace(
                "def bump_lifecycle_epoch(lock_fd, floor=0):",
                "class _EnospcErr:\n    def write(self, _s): raise OSError(errno.ENOSPC, 'No space left on device')\n    def flush(self): raise OSError(errno.ENOSPC, 'No space left on device')\nsys.stderr = _EnospcErr()\ndef bump_lifecycle_epoch(lock_fd, floor=0):\n    raise OSError(errno.ENOSPC, 'No space left on device')",
                1,
            ),
            encoding="utf-8",
        )
        tok_h = tmp / "tok_h"
        srv_h = subprocess.Popen(
            [sys.executable, "-I", str(sp_both), "--no-open", "--write-token-file", str(tok_h), str(state_dir)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=iso_env,
        )
        try:
            orig_h = srv_h.stdout.readline().strip()
            wt_h = tok_h.read_text(encoding="utf-8").strip()
            _, pg_h = http_req(orig_h, "GET", "/")
            n_h = re.search(r'<script nonce="([\w-]+)">', pg_h).group(1)
            c_h, _ = http_req(orig_h, "POST", "/api/vm/stop", {"Origin": orig_h, "X-Panel-Nonce": n_h, "X-Panel-Write-Token": wt_h})
            assert c_h == 202
            deadline = time.monotonic() + 5.0
            op_h = None
            while time.monotonic() < deadline:
                _, ob_h = http_req(orig_h, "POST", "/api/operation", {"Origin": orig_h, "X-Panel-Nonce": n_h})
                op_h = json.loads(ob_h)["operation"]
                if op_h["state"] != "running":
                    break
                time.sleep(0.02)
            assert op_h["state"] == "failed" and op_h["exit_code"] == 1, op_h
            assert not (state_dir / ".tunnel-enabled").exists()
            logs8 = call_log.read_text(encoding="utf-8")
            assert f"bootout {domain}/{tunnel_label}" in logs8 and f"bootout {domain}/{vm_label}" in logs8
        finally:
            srv_h.terminate()
            srv_h.communicate(timeout=5)
        lfd = os.open(state_dir / ".vm-lifecycle.lock", os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(lfd, fcntl.LOCK_UN)
        finally:
            os.close(lfd)

    # 2. Fix B: SIGTERM mid-vm-start (status-panel.py AND CLI ctl.sh) cancels/reaps child BEFORE releasing lock & bumps epoch
    with tempfile.TemporaryDirectory(prefix="sandbox-r2-fixb-") as td:
        tmp = Path(td)
        fake_home = tmp / "home"
        fake_home.mkdir(mode=0o700)
        fake_bin = tmp / "bin"
        fake_bin.mkdir(mode=0o700)
        state_dir = tmp / "state"
        state_dir.mkdir(mode=0o700)
        for rel in ("ctl.sh", "status-panel.py", "status-panel.html"):
            shutil.copy2(REPO / "host" / rel, state_dir / rel)
        (state_dir / "ctl.sh").chmod(0o700)

        lc_state = tmp / "lc.json"
        call_log = tmp / "calls.log"
        write_mock_launchctl(fake_bin, lc_state, call_log)
        started_marker = tmp / "started_marker"
        child_pid_file = tmp / "lima_child.pid"
        slow_lima = fake_bin / "fake-limactl"
        slow_lima.write_text(
            f"""#!/usr/bin/env python3
import os, signal, sys, time
from pathlib import Path
if sys.argv[1:2] == ["list"]:
    def on_sig(_s, _f):
        time.sleep(0.25)
        sys.exit(0)
    signal.signal(signal.SIGTERM, on_sig)
    signal.signal(signal.SIGINT, on_sig)
    Path({str(child_pid_file)!r}).write_text(str(os.getpid()), encoding="utf-8")
    Path({str(started_marker)!r}).write_text("1", encoding="utf-8")
    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        time.sleep(0.05)
    sys.exit(0)
sys.exit(1)
""",
            encoding="utf-8",
        )
        slow_lima.chmod(0o700)
        env_text = (REPO / "envs/example/env.sh").read_text(encoding="utf-8")
        env_text = re.sub(r'LIMA_BIN="[^"]*"', f'LIMA_BIN="{slow_lima}"', env_text)
        (state_dir / "env.sh").write_text(env_text, encoding="utf-8")
        (state_dir / "vm.plist").write_text("<plist/>", encoding="utf-8")
        (state_dir / "proxy-tunnel.plist").write_text("<plist/>", encoding="utf-8")
        iso_env = make_isolated_env(fake_home, fake_bin)
        lock_file = state_dir / ".vm-lifecycle.lock"

        def read_epoch():
            raw = lock_file.read_text(encoding="ascii").strip()
            return int(raw) if raw.isdecimal() else 0

        # 2a. status-panel.py SIGTERM mid-vm-start
        tok_b = tmp / "tok_b"
        srv_b = subprocess.Popen(
            [sys.executable, "-I", str(state_dir / "status-panel.py"), "--no-open", "--write-token-file", str(tok_b), str(state_dir)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=iso_env,
        )
        child_pid = None
        try:
            orig_b = srv_b.stdout.readline().strip()
            wt_b = tok_b.read_text(encoding="utf-8").strip()
            _, pg_b = http_req(orig_b, "GET", "/")
            n_b = re.search(r'<script nonce="([\w-]+)">', pg_b).group(1)
            c_b, _ = http_req(orig_b, "POST", "/api/vm/start", {"Origin": orig_b, "X-Panel-Nonce": n_b, "X-Panel-Write-Token": wt_b})
            assert c_b == 202
            deadline = time.monotonic() + 5.0
            while not started_marker.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert started_marker.exists()
            child_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
            ep_during = read_epoch()

            srv_b.terminate()
            # Poll lock immediately: it MUST remain locked until child_pid is terminated/reaped
            deadline = time.monotonic() + 5.0
            lock_acquired = False
            while time.monotonic() < deadline:
                probe_fd = os.open(lock_file, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                try:
                    fcntl.flock(probe_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    # Check child is ALREADY dead when lock becomes free
                    alive = True
                    try:
                        os.kill(child_pid, 0)
                    except ProcessLookupError:
                        alive = False
                    fcntl.flock(probe_fd, fcntl.LOCK_UN)
                    assert not alive, f"Lock released while child pid {child_pid} still alive!"
                    lock_acquired = True
                    break
                except OSError as err:
                    assert err.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES), err
                finally:
                    os.close(probe_fd)
                time.sleep(0.01)
            assert lock_acquired, "Lock was not released after panel SIGTERM"
            srv_b.communicate(timeout=5)
            assert read_epoch() >= ep_during + 1
        finally:
            if srv_b.poll() is None:
                srv_b.kill()
                srv_b.communicate(timeout=5)
            if child_pid is not None:
                try:
                    os.kill(child_pid, signal.SIGKILL)
                except OSError:
                    pass

        # 2b. CLI ctl.sh vm-start SIGTERM mid-vm-start
        started_marker.unlink()
        child_pid_file.unlink()
        ep_before_cli = read_epoch()
        p_cli = subprocess.Popen(
            [str(state_dir / "ctl.sh"), "vm-start"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=iso_env,
        )
        cli_child_pid = None
        try:
            deadline = time.monotonic() + 5.0
            while not started_marker.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert started_marker.exists()
            cli_child_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
            ep_cli_during = read_epoch()
            assert ep_cli_during >= ep_before_cli + 1

            p_cli.terminate()
            deadline = time.monotonic() + 5.0
            cli_lock_acquired = False
            while time.monotonic() < deadline:
                probe_fd = os.open(lock_file, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                try:
                    fcntl.flock(probe_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    alive = True
                    try:
                        os.kill(cli_child_pid, 0)
                    except ProcessLookupError:
                        alive = False
                    fcntl.flock(probe_fd, fcntl.LOCK_UN)
                    assert not alive, f"CLI released lock while child pid {cli_child_pid} still alive!"
                    cli_lock_acquired = True
                    break
                except OSError as err:
                    assert err.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES), err
                finally:
                    os.close(probe_fd)
                time.sleep(0.01)
            assert cli_lock_acquired
            p_cli.communicate(timeout=5)
            assert p_cli.returncode == 128 + signal.SIGTERM, p_cli.returncode
            assert read_epoch() >= ep_cli_during + 1
        finally:
            if p_cli.poll() is None:
                p_cli.kill()
                p_cli.communicate(timeout=5)
            if cli_child_pid is not None:
                try:
                    os.kill(cli_child_pid, signal.SIGKILL)
                except OSError:
                    pass

    print("[PASS] Round 2/3 supervisor regressions (Fix A ENOSPC/EPIPE stderr+lock cleanup + Fix B SIGTERM reap-before-unlock)")


if __name__ == "__main__":
    # Run repo tree secret/symlink scan FIRST before any other test reads or copies repo files
    test_no_secrets_in_repo()
    test_shell_syntax()
    test_python_syntax()
    test_shell_profile_parsing()
    test_lima_yaml_validation()
    test_deploy_isolated_lifecycle_and_plist_invariants()
    test_missing_and_incomplete_env_fail_closed()
    test_stop_failure_semantics()
    test_env_yaml_guest_consistency()
    test_clash_first_hop_offline()
    test_environment_readiness()
    test_dashboard_build()
    test_shared_console_artifact()
    test_dashboard_local_request_boundary()
    test_dashboard_control_and_concurrency()
    test_extended_checks_and_egress_compat()
    test_guest_firefox_audit()
    test_guest_isolation_decision_branches()
    test_blocker1_blocker2_epoch_and_lock_hygiene()
    test_round2_supervisor_fixes()
    print("ALL TESTS PASSED")
