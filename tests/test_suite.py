#!/usr/bin/env python3
"""Self-check test suite for agent-sandbox-vm (fully isolated from host launchd/HOME/Clash)."""

from datetime import datetime
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
from zoneinfo import ZoneInfo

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


def ep(iso_utc):
    return str(int(datetime.fromisoformat(iso_utc.replace("Z", "+00:00")).timestamp()))


def parse_env_sh(path, home=None):
    vals = {}
    home_str = str(home if home is not None else Path.home())
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.fullmatch(r'([A-Z0-9_]+)="([^"]*)"', line)
        if m:
            vals[m.group(1)] = m.group(2).replace("$HOME", home_str)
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
    if mode == "list_empty":
        sys.exit(0)
    if mode == "stopped":
        print("Stopped")
        sys.exit(0)
    if mode == "running_with_stderr_warn":
        print("WARN[0000] benign lima status warning", file=sys.stderr)
        print("Running")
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

        # 4. --init on example skips bootstrapping schedule when lima.yaml is absent
        r = run([deploy_fake, "--init", "example"], env=env)
        assert r.returncode == 0 and "skipped loading local.example-sandbox.schedule" in r.stdout, (
            f"--init should skip schedule load when live lima.yaml absent: {r.stdout}\n{r.stderr}"
        )
        st = json.loads(lc_state.read_text(encoding="utf-8")) if lc_state.exists() else {"loaded": {}}
        assert not any("local.example-sandbox.schedule" in k for k in st["loaded"]), "schedule must not be loaded during --init"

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

        # 5b. Invalid blackout hours (start==end) rejected BEFORE writing any files
        bad_hr_env = re.sub(r'BLACKOUT_START_HOUR="[^"]*"', 'BLACKOUT_START_HOUR="8"', synth_env_patched)
        synth_env_path.write_text(bad_hr_env, encoding="utf-8")
        r = run([deploy_fake, "synth"], env=env)
        assert r.returncode != 0 and not state_dir.exists(), "invalid blackout hours must fail before deploy"

        # 5c. Non-executable LIMA_BIN must fail --diff (never report Zero drift)
        bad_bin_env = re.sub(r'LIMA_BIN="[^"]*"', f'LIMA_BIN="{tmp}/no-such-limactl"', synth_env_orig)
        synth_env_path.write_text(bad_bin_env, encoding="utf-8")
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode != 0 and "limactl not executable" in r.stderr, f"missing limactl must fail diff: {r.stderr}"

        # Restore valid patched env.sh and do normal deploy
        synth_env_path.write_text(synth_env_patched, encoding="utf-8")
        r = run([deploy_fake, "synth"], env=env)
        assert r.returncode == 0 and "[load]    bootstrapped local.synth-vm.schedule" in r.stdout, (
            f"normal deploy failed: {r.stdout}\n{r.stderr}"
        )
        stamp = state_dir / ".schedule-plist.sha256"
        assert stamp.is_file() and oct(stamp.stat().st_mode & 0o777) == "0o600"
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode == 0 and "Zero drift" in r.stdout, f"expected zero drift after deploy: {r.stdout}\n{r.stderr}"

        # 6. STATE_DIR permission drift caught by --diff
        state_dir.chmod(0o755)
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode != 0 and "dir mode 755 != expected 700" in r.stdout, f"dir mode drift missed: {r.stdout}"
        state_dir.chmod(0o700)

        # 7. --no-reload stamp drift detection & convergence on next normal deploy
        sched_tmpl = fake_repo / "templates/launchd/schedule.plist.tmpl"
        sched_tmpl.write_text(
            sched_tmpl.read_text(encoding="utf-8").replace("<integer>60</integer>", "<integer>61</integer>"),
            encoding="utf-8",
        )
        r = run([deploy_fake, "--no-reload", "synth"], env=env)
        assert r.returncode == 0 and "reload deferred" in r.stdout, f"--no-reload failed: {r.stdout}\n{r.stderr}"
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode != 0 and "loaded stamp" in r.stdout, f"--diff must flag --no-reload stale stamp: {r.stdout}"
        r = run([deploy_fake, "synth"], env=env)
        assert r.returncode == 0 and "[reload]  reloaded local.synth-vm.schedule" in r.stdout, (
            f"subsequent deploy must converge deferred schedule reload: {r.stdout}\n{r.stderr}"
        )
        r = run([deploy_fake, "--diff", "synth"], env=env)
        assert r.returncode == 0 and "Zero drift" in r.stdout, f"expected zero drift after convergence: {r.stdout}"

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

        # Verify repo schedule.plist.tmpl itself keeps StartInterval=60 and RunAtLoad=true
        sched_text = (REPO / "templates/launchd/schedule.plist.tmpl").read_text(encoding="utf-8")
        for k, v in (
            ("__ENV_NAME__", cfg["ENV_NAME"]),
            ("__STATE_DIR__", cfg["STATE_DIR"]),
            ("__LIMA_BIN__", cfg["LIMA_BIN"]),
            ("__LIMA_BIN_DIR__", str(Path(cfg["LIMA_BIN"]).parent)),
            ("__LIMA_HOME__", cfg["LIMA_HOME"]),
            ("__LIMA_INSTANCE__", cfg["LIMA_INSTANCE"]),
            ("__AGENTSPEED_KEY_FILE__", cfg.get("AGENTSPEED_KEY_FILE", "")),
        ):
            sched_text = sched_text.replace(k, v)
        sched_pl = plistlib.loads(sched_text.encode("utf-8"))
        assert sched_pl["RunAtLoad"] is True
        assert sched_pl["StartInterval"] == 60
        assert sched_pl["ProgramArguments"][-1] == "schedule-reconcile"

    print("[PASS] isolated deploy lifecycle, guards, --no-reload convergence, redaction, and plist invariants")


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
        assert run([str(tmp / "ctl.sh"), "schedule-gate"], env=iso_env).returncode != 0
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


def test_schedule_dst_overrides_and_deterministic_tunnel_gate():
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-test-") as td:
        tmp = Path(td)
        fake_home = tmp / "home"
        fake_home.mkdir(mode=0o700)
        fake_bin = tmp / "bin"
        fake_bin.mkdir(mode=0o700)
        write_mock_launchctl(fake_bin, tmp / "lc.json", tmp / "calls.log")
        iso_env = make_isolated_env(fake_home, fake_bin)

        for name in ("ctl.sh", "proxy-tunnel.sh"):
            dst = tmp / name
            shutil.copy2(REPO / "host" / name, dst)
            dst.chmod(0o700)
        ny_env = re.sub(
            r'EGRESS_TZ="[^"]*"',
            'EGRESS_TZ="America/New_York"',
            (REPO / "envs/example/env.sh").read_text(encoding="utf-8"),
        )
        (tmp / "env.sh").write_text(ny_env, encoding="utf-8")

        ctl = str(tmp / "ctl.sh")
        proxy_sh = str(tmp / "proxy-tunnel.sh")
        override_file = tmp / ".schedule-override"
        tunnel_flag = tmp / ".tunnel-enabled"

        ny_cases = [
            ("2026-12-07T04:59:59Z", 0, "Winter 23:59:59 EST -> allow"),
            ("2026-12-07T05:00:00Z", 1, "Winter 00:00:00 EST -> blackout"),
            ("2026-12-07T12:59:59Z", 1, "Winter 07:59:59 EST -> blackout"),
            ("2026-12-07T13:00:00Z", 0, "Winter 08:00:00 EST -> allow"),
            ("2026-03-08T04:59:59Z", 0, "DST SpringFwd 23:59:59 EST -> allow"),
            ("2026-03-08T05:00:00Z", 1, "DST SpringFwd 00:00:00 EST -> blackout"),
            ("2026-03-08T07:30:00Z", 1, "DST SpringFwd 03:30:00 EDT -> blackout"),
            ("2026-03-08T11:59:59Z", 1, "DST SpringFwd 07:59:59 EDT -> blackout"),
            ("2026-03-08T12:00:00Z", 0, "DST SpringFwd 08:00:00 EDT -> allow"),
            ("2026-07-15T03:59:59Z", 0, "Summer 23:59:59 EDT -> allow"),
            ("2026-07-15T04:00:00Z", 1, "Summer 00:00:00 EDT -> blackout"),
            ("2026-07-15T11:59:59Z", 1, "Summer 07:59:59 EDT -> blackout"),
            ("2026-07-15T12:00:00Z", 0, "Summer 08:00:00 EDT -> allow"),
            ("2026-11-01T05:30:00Z", 1, "DST FallBack 01:30:00 EDT -> blackout"),
            ("2026-11-01T06:30:00Z", 1, "DST FallBack 01:30:00 EST -> blackout"),
            ("2026-11-01T12:59:59Z", 1, "DST FallBack 07:59:59 EST -> blackout"),
            ("2026-11-01T13:00:00Z", 0, "DST FallBack 08:00:00 EST -> allow"),
        ]
        for iso, exp_rc, label in ny_cases:
            r = run([ctl, "schedule-gate", "--now", ep(iso)], env=iso_env)
            assert r.returncode == exp_rc, f"FAIL {label}: rc={r.returncode} out={r.stdout!r} err={r.stderr!r}"

        # Corrupt override must fail-closed & prune
        override_file.write_text("{bad-json", encoding="utf-8")
        r = run([ctl, "schedule-gate", "--now", ep("2026-12-07T06:00:00Z")], env=iso_env)
        assert r.returncode == 1 and not override_file.exists()

        # Invalid durations rejected
        for bad in ("0m", "9h", "-1h", "abc", "2d"):
            r = run([ctl, "override", bad, "--no-reconcile"], env=iso_env)
            assert r.returncode != 0 and not override_file.exists(), f"bad duration accepted: {bad}"

        # Valid override & clear
        r = run([ctl, "override", "30m", "--no-reconcile"], env=iso_env)
        assert r.returncode == 0 and override_file.exists()
        assert oct(override_file.stat().st_mode & 0o777) == "0o600"
        r = run([ctl, "override-clear", "--no-reconcile"], env=iso_env)
        assert r.returncode == 0 and not override_file.exists()

        # Invalid blackout hour configurations rejected (start==end, out-of-range, non-int)
        base_env = ny_env
        for s_hr, e_hr in (("0", "0"), ("8", "8"), ("-1", "8"), ("0", "24"), ("abc", "8")):
            mod = re.sub(r'BLACKOUT_START_HOUR="[^"]*"', f'BLACKOUT_START_HOUR="{s_hr}"', base_env)
            mod = re.sub(r'BLACKOUT_END_HOUR="[^"]*"', f'BLACKOUT_END_HOUR="{e_hr}"', mod)
            (tmp / "env.sh").write_text(mod, encoding="utf-8")
            r = run([ctl, "schedule-gate", "--now", ep("2026-12-07T06:00:00Z")], env=iso_env)
            assert r.returncode == 2, f"Invalid hours ({s_hr},{e_hr}) expected rc=2, got {r.returncode}"

        # Multi-TZ check (America/Los_Angeles from envs/example/env.sh)
        shutil.copy2(REPO / "envs/example/env.sh", tmp / "env.sh")
        assert run([ctl, "schedule-gate", "--now", ep("2026-12-07T15:59:59Z")], env=iso_env).returncode == 1
        assert run([ctl, "schedule-gate", "--now", ep("2026-12-07T16:00:00Z")], env=iso_env).returncode == 0

        # Deterministic proxy-tunnel.sh stale-flag test (always inside blackout regardless of current clock)
        now_h = datetime.now(ZoneInfo("America/New_York")).hour
        end_h = (now_h + 2) % 24
        det_env = re.sub(r'BLACKOUT_START_HOUR="[^"]*"', f'BLACKOUT_START_HOUR="{now_h}"', base_env)
        det_env = re.sub(r'BLACKOUT_END_HOUR="[^"]*"', f'BLACKOUT_END_HOUR="{end_h}"', det_env)
        (tmp / "env.sh").write_text(det_env, encoding="utf-8")
        assert run([ctl, "schedule-gate", "--quiet"], env=iso_env).returncode == 1
        tunnel_flag.touch(mode=0o600)
        r = run([proxy_sh], env=iso_env)
        assert r.returncode == 0 and not tunnel_flag.exists(), (
            f"Deterministic proxy-tunnel stale-flag cleanup failed: rc={r.returncode} exists={tunnel_flag.exists()}"
        )

    print("[PASS] schedule DST/boundary/invalid-hours/override/deterministic proxy-tunnel gate")


def test_stop_and_blackout_failure_semantics():
    """Regression suite for C1 & shutdown/reconcile error propagation (100% isolated)."""
    uid = os.getuid()
    domain = f"gui/{uid}"
    now_h = datetime.now(ZoneInfo("America/New_York")).hour
    end_h = (now_h + 2) % 24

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
        env_text = re.sub(r'EGRESS_TZ="[^"]*"', 'EGRESS_TZ="America/New_York"', env_text)
        env_text = re.sub(r'BLACKOUT_START_HOUR="[^"]*"', f'BLACKOUT_START_HOUR="{now_h}"', env_text)
        env_text = re.sub(r'BLACKOUT_END_HOUR="[^"]*"', f'BLACKOUT_END_HOUR="{end_h}"', env_text)
        (state_dir / "env.sh").write_text(env_text, encoding="utf-8")
        return state_dir, call_log, lc_state, make_isolated_env(fake_home, fake_bin)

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

    # Case D: schedule-reconcile in blackout when vm_state fails MUST cut tunnel, log error, and return 1
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-stopD-") as td:
        state_dir, _, lc_state, iso_env = setup_sandbox(
            Path(td),
            lima_mode="list_fail",
            loaded_agents=("local.test-iso.proxy-tunnel",),
        )
        flag = state_dir / ".tunnel-enabled"
        flag.touch(mode=0o600)
        r = run([str(state_dir / "ctl.sh"), "schedule-reconcile"], env=iso_env)
        assert r.returncode == 1, f"blackout reconcile must return 1 on vm_state failure, got {r.returncode}"
        assert not flag.exists(), "blackout reconcile must still cut tunnel fail-closed on vm_state failure"
        assert json.loads(lc_state.read_text(encoding="utf-8"))["loaded"] == {}
        log_text = (state_dir / "schedule.log").read_text(encoding="utf-8")
        assert "vm_state query failed" in log_text and "simulated lima list failure" in log_text

    # Case E: schedule-reconcile in blackout when VM is Stopped but bootout fails MUST return 1 and log error
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-stopE-") as td:
        state_dir, _, _, iso_env = setup_sandbox(
            Path(td),
            lima_mode="stopped",
            loaded_agents=("local.test-iso.proxy-tunnel", "local.test-iso.vm"),
            fail_bootout=("local.test-iso.proxy-tunnel", "local.test-iso.vm"),
        )
        r = run([str(state_dir / "ctl.sh"), "schedule-reconcile"], env=iso_env)
        assert r.returncode == 1, f"blackout reconcile must not mask bootout failure, got {r.returncode}"
        log_text = (state_dir / "schedule.log").read_text(encoding="utf-8")
        assert "tunnel_stop failed" in log_text and "bootout local.test-iso.vm failed" in log_text

    # Case F: schedule-reconcile in blackout when limactl list emits stderr WARN + stdout Running (rc=0)
    # MUST treat state as Running (NOT misclassify as non-Running and bypass session drain / bootout VM!)
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-stopF-") as td:
        state_dir, _, lc_state, iso_env = setup_sandbox(
            Path(td),
            lima_mode="running_with_stderr_warn",
            loaded_agents=("local.test-iso.proxy-tunnel", "local.test-iso.vm"),
        )
        flag = state_dir / ".tunnel-enabled"
        flag.touch(mode=0o600)
        r = run([str(state_dir / "ctl.sh"), "schedule-reconcile"], env=iso_env)
        assert r.returncode == 1, f"expected rc=1 (Running + SSH unavailable), got {r.returncode}"
        loaded_after = json.loads(lc_state.read_text(encoding="utf-8"))["loaded"]
        assert f"{domain}/local.test-iso.vm" in loaded_after, (
            f"stderr warning caused Running VM to be misclassified and booted out! loaded={loaded_after}"
        )
        assert f"{domain}/local.test-iso.proxy-tunnel" not in loaded_after and not flag.exists(), (
            "proxy-tunnel must still be cut fail-closed when Running VM SSH probe is unavailable"
        )
        log_text = (state_dir / "schedule.log").read_text(encoding="utf-8")
        assert "VM running but SSH session probe unavailable" in log_text, f"expected Running path in log: {log_text}"

    # Case G: schedule-reconcile in blackout when TMPDIR is unusable (mktemp fails) and vm_state fails
    # MUST still cut egress tunnel fail-closed and return 1 (mktemp failure must never skip tunnel_stop!)
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-stopG-") as td:
        state_dir, _, lc_state, iso_env = setup_sandbox(
            Path(td),
            lima_mode="list_fail",
            loaded_agents=("local.test-iso.proxy-tunnel",),
        )
        flag = state_dir / ".tunnel-enabled"
        flag.touch(mode=0o600)
        bad_tmp_env = {**iso_env, "TMPDIR": str(Path(td) / "nonexistent-tmp-dir")}
        r = run([str(state_dir / "ctl.sh"), "schedule-reconcile"], env=bad_tmp_env)
        assert r.returncode == 1, f"expected rc=1 when mktemp & vm_state fail, got {r.returncode}"
        assert not flag.exists(), "mktemp failure must NOT prevent removing .tunnel-enabled"
        assert json.loads(lc_state.read_text(encoding="utf-8"))["loaded"] == {}, (
            "mktemp failure must NOT prevent booting out proxy-tunnel"
        )
        log_text = (state_dir / "schedule.log").read_text(encoding="utf-8")
        assert "vm_state query failed" in log_text

    # Case H: unwritable schedule.log (0400) MUST NEVER block blackout tunnel_stop or VM cleanup (even combined with mktemp failure)
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-stopH-") as td:
        state_dir, _, lc_state, iso_env = setup_sandbox(
            Path(td),
            lima_mode="list_fail",
            loaded_agents=("local.test-iso.proxy-tunnel",),
        )
        flag = state_dir / ".tunnel-enabled"
        flag.touch(mode=0o600)
        ro_log = state_dir / "schedule.log"
        ro_log.write_text("existing\n", encoding="utf-8")
        ro_log.chmod(0o400)
        try:
            bad_tmp_env = {**iso_env, "TMPDIR": str(Path(td) / "nonexistent-tmp-dir")}
            r = run([str(state_dir / "ctl.sh"), "schedule-reconcile"], env=bad_tmp_env)
            assert r.returncode == 1
            assert not flag.exists(), "unwritable schedule.log must NOT prevent removing .tunnel-enabled"
            assert json.loads(lc_state.read_text(encoding="utf-8"))["loaded"] == {}, (
                "unwritable schedule.log must NOT prevent booting out proxy-tunnel"
            )
            assert "schedule.log unwritable" in r.stderr
        finally:
            ro_log.chmod(0o600)

    # Case H2: unwritable schedule.log (0400) when VM is Running (SSH unavailable) still cuts tunnel fail-closed
    with tempfile.TemporaryDirectory(prefix="agent-sandbox-stopH2-") as td:
        state_dir, _, lc_state, iso_env = setup_sandbox(
            Path(td),
            lima_mode="running_with_stderr_warn",
            loaded_agents=("local.test-iso.proxy-tunnel", "local.test-iso.vm"),
        )
        flag = state_dir / ".tunnel-enabled"
        flag.touch(mode=0o600)
        ro_log = state_dir / "schedule.log"
        ro_log.write_text("existing\n", encoding="utf-8")
        ro_log.chmod(0o400)
        try:
            r = run([str(state_dir / "ctl.sh"), "schedule-reconcile"], env=iso_env)
            assert r.returncode == 1
            assert not flag.exists()
            loaded_after = json.loads(lc_state.read_text(encoding="utf-8"))["loaded"]
            assert f"{domain}/local.test-iso.proxy-tunnel" not in loaded_after
            assert f"{domain}/local.test-iso.vm" in loaded_after
            assert "schedule.log unwritable" in r.stderr
        finally:
            ro_log.chmod(0o600)

    print("[PASS] stop & blackout failure semantics (ordering, vm_state stderr/mktemp/log resilience, rm/bootout propagation)")


def test_env_yaml_guest_consistency():
    checked_envs = 0
    for env_sh in sorted(REPO.glob("envs/*/env.sh")):
        cfg = parse_env_sh(env_sh)
        yaml_path = env_sh.parent / f"{cfg['LIMA_INSTANCE']}.yaml"
        assert yaml_path.is_file(), f"missing Lima YAML for {env_sh}: {yaml_path}"
        lima_yaml = yaml_path.read_text(encoding="utf-8")
        assert f"timezone: {cfg['EGRESS_TZ']}" in lima_yaml
        assert f"localPort: {cfg['SSH_LOCAL_PORT']}" in lima_yaml
        assert f"guestPort: {cfg['ORCA_PORT']}" in lima_yaml
        assert f"hostPort: {cfg['ORCA_PORT']}" in lima_yaml
        assert f"tcp dport {cfg['VM_TUNNEL_PORT']}" in lima_yaml

        guest_dir = REPO / "templates/guest" / cfg["ENV_NAME"]
        if guest_dir.is_dir():
            orca_unit = (guest_dir / "orca-serve.service").read_text(encoding="utf-8")
            assert f"--port {cfg['ORCA_PORT']}" in orca_unit
            browser_sh = (guest_dir / "claude-browser-session.sh").read_text(encoding="utf-8")
            assert f"127.0.0.1:{cfg['BROWSER_VNC_PORT']}" in browser_sh
            assert f"TZ={cfg['EGRESS_TZ']}" in browser_sh
            mount_sh = (guest_dir / "mount-agentspeed-claude-projects.sh").read_text(encoding="utf-8")
            assert f"u:{cfg['GUEST_UID']}:" in mount_sh
        checked_envs += 1
    assert checked_envs >= 1, "expected at least one env profile to validate"

    # Validate reference guest template security invariants unconditionally (even without local private envs)
    ref_guest = REPO / "templates/guest/claude-review"
    assert "--bind 127.0.0.1" in (ref_guest / "orca-serve.service").read_text(encoding="utf-8")
    assert "AllowTcpForwarding no" in (ref_guest / "90-agentspeed.conf").read_text(encoding="utf-8")
    assert "setpriv --no-new-privs" in (ref_guest / "agentspeed-nnp-exec").read_text(encoding="utf-8")
    assert "ro,nosuid,nodev,noexec" in (ref_guest / "mount-agentspeed-claude-projects.sh").read_text(encoding="utf-8")
    print(f"[PASS] env.sh <-> Lima YAML <-> guest assets consistency ({checked_envs} env(s))")


def test_clash_first_hop_offline():
    """Offline mock Unix-socket tests for clash_first_hop_status() embedded in host/ctl.sh (isolated HOME)."""
    ctl_text = (REPO / "host/ctl.sh").read_text(encoding="utf-8")
    m = re.search(
        r"clash_first_hop_status\(\)\s*\{\s*/usr/bin/python3 -I - \"\$vds_ip\" <<'PY'\n(.*?)\nPY\n\}",
        ctl_text,
        re.S,
    )
    assert m, "Could not locate clash_first_hop_status() Python block in host/ctl.sh"
    script_src = m.group(1)

    class UnixServer(socketserver.UnixStreamServer):
        allow_reuse_address = True

    def run_case(responses, expect_rc, label):
        with tempfile.TemporaryDirectory(prefix="clash-mock-") as td:
            sock_path = os.path.join(td, "mock.sock")
            patched_src = script_src.replace(
                'candidates = [f"/var/run/clash-verge-service/users/{os.getuid()}/verge-mihomo.sock"]',
                f'candidates = [{sock_path!r}]',
            )
            assert patched_src != script_src, "Failed to patch Clash socket candidates in host/ctl.sh"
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

    run_case({"/configs": {"mode": "rule"}, "/rules": good_rules, "/proxies": {"proxies": good_proxies}, "/connections": good_conns}, 0, "healthy rule + active proxy chain")
    run_case({"/configs": {"mode": "rule"}, "/rules": good_rules, "/proxies": {"proxies": good_proxies}, "/connections": {"connections": []}}, 0, "healthy rule + idle")
    run_case({"/configs": {"mode": "direct"}, "/rules": good_rules, "/proxies": {"proxies": good_proxies}, "/connections": good_conns}, 1, "mode=direct fails")
    run_case({"/configs": {"mode": "rule"}, "/rules": {"rules": [{"type": "MATCH", "payload": "", "proxy": "EntryGroup"}]}, "/proxies": {"proxies": good_proxies}, "/connections": good_conns}, 1, "MATCH preemption fails")
    run_case({"/configs": {"mode": "rule"}, "/rules": good_rules, "/proxies": {"proxies": good_proxies}, "/connections": {"connections": [{"metadata": {"destinationIP": "203.0.113.10"}, "chains": ["DIRECT"]}]}}, 1, "active DIRECT connection fails")
    run_case({"/configs": {"mode": "rule"}, "/rules": good_rules, "/proxies": {"proxies": {**good_proxies, "US-Node-1": {"type": None}}}, "/connections": good_conns}, 1, "null proxy.type fails")
    print("[PASS] clash_first_hop_status() isolated offline mock suite (6 cases + zero host secret leak)")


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
        "envs/claude-review/env.sh",
        "docs/claude-review-verification.md",
    ):
        r = run(["git", "-C", str(REPO), "check-ignore", "-q", "--no-index", sample])
        assert r.returncode == 0, f".gitignore does not ignore {sample}"
    for kept in ("envs/example/env.sh", "envs/example/example-sandbox.yaml"):
        r = run(["git", "-C", str(REPO), "check-ignore", "-q", "--no-index", kept])
        assert r.returncode != 0, f".gitignore unexpectedly ignores {kept}"

    print(f"[PASS] secret-leak scan & .gitignore guard ({checked} files clean, no symlinks)")


if __name__ == "__main__":
    # Run repo tree secret/symlink scan FIRST before any other test reads or copies repo files
    test_no_secrets_in_repo()
    test_shell_syntax()
    test_lima_yaml_validation()
    test_deploy_isolated_lifecycle_and_plist_invariants()
    test_missing_and_incomplete_env_fail_closed()
    test_schedule_dst_overrides_and_deterministic_tunnel_gate()
    test_stop_and_blackout_failure_semantics()
    test_env_yaml_guest_consistency()
    test_clash_first_hop_offline()
    print("ALL TESTS PASSED")
