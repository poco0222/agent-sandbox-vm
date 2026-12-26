"""Discover deployed controls and installer ledgers without sourcing shell profiles."""

from collections import Counter
import os
from pathlib import Path
import re
import stat
import subprocess
from typing import NamedTuple

from . import engine


class Target(NamedTuple):
    directory: Path
    lima: Path
    lima_home: Path
    instance: str

    def vm_state(self):
        home = self.directory.parents[2]
        try:
            if self.lima == self.directory / "asvm-limactl":
                command = self.lima
            else:
                root = home / "DevTools/containers/lima"
                if not self.lima.is_relative_to(root):
                    return "unknown"
                command = self.lima.resolve(strict=True)
                if command.parent.parent.parent != root or command.parts[-2:] != ("bin", "limactl"):
                    return "unknown"
                for parent in (root.parent, root, command.parent.parent, command.parent):
                    if not trusted(parent, directory=True):
                        return "unknown"
            if not trusted(command, executable=True):
                return "unknown"
            result = subprocess.run(
                [str(command), "list", "--format", "{{.Status}}", self.instance],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env={"HOME": str(home), "PATH": "/usr/bin:/bin", "LIMA_HOME": str(self.lima_home)},
                timeout=5, check=True,
            )
            state = result.stdout.strip()
            return state.decode() if state in (b"Running", b"Stopped", b"Broken") else "unknown"
        except (OSError, RuntimeError, subprocess.SubprocessError):
            return "unknown"


def trusted(path, *, directory=False, private=False, executable=False):
    try:
        info = path.lstat()
    except OSError:
        return False
    if info.st_uid != os.getuid() or info.st_mode & (0o077 if private else 0o022):
        return False
    if directory:
        return stat.S_ISDIR(info.st_mode) and info.st_mode & 0o500 == 0o500
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and (not executable or bool(info.st_mode & stat.S_IXUSR)))


# Only literal assignments from deploy.sh and the wizard. Never run a shell to identify a VM.
HOME = r"\$(?:HOME\b|\{HOME\})"
PART = re.compile(rf"""'[^']*'|"(?:{HOME}|[^"$`\\])*"|{HOME}|[a-zA-Z0-9_.,@%+:/=-]+""")


def profile(path, home):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as handle:
        data = handle.read(65537)
    if len(data) > 65536 or b"\x00" in data or b"\r" in data:
        raise ValueError
    values = {}
    for line in data.decode().split("\n"):
        line = line.lstrip(" \t")
        if not line or line.startswith("#"):
            continue
        key, sep, literal = line.partition("=")
        if not sep or not re.fullmatch("[A-Z_][A-Z_0-9]*", key) or key in values or key in ("HOME", "PATH", "IFS"):
            raise ValueError
        end, parts = 0, []
        while (match := PART.match(literal, end)) is not None:
            part = match[0]
            if part.startswith("'"):
                parts.append(part[1:-1])
            else:
                parts.append(re.sub(HOME, lambda _: str(home), part.strip('"')))
            end = match.end()
        if literal[end:] and not re.fullmatch(r"[ \t]+(?:#.*)?", literal[end:]):
            raise ValueError
        values[key] = "".join(parts)
    return values


def deployed(directory, home):
    config = directory / "env.sh"
    if not (trusted(directory / "ctl.sh", executable=True) and trusted(config, private=True)):
        return None
    for name in ("status-panel.py", "open-claude-browser.sh", "guest-firefox-audit.py", "asvm-limactl",
                 ".vm-lifecycle.lock", ".dashboard-egress-last.json", ".dashboard-egress-manual"):
        if os.path.lexists(directory / name) and not trusted(directory / name):
            return None
    values = profile(config, home)
    env = engine._env(values["ENV_NAME"])
    target = Target(directory, Path(values["LIMA_BIN"]), Path(values["LIMA_HOME"]), values["LIMA_INSTANCE"])
    if (Path(values["STATE_DIR"]) != directory
            or any(not p.is_absolute() or ".." in p.parts for p in (target.lima, target.lima_home))
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", target.instance)):
        return None
    return env, target


def control_profiles():
    """Include stopped and duplicate controllers, even when discovery cannot offer them for control."""
    for _, values in control_profile_items():
        yield values


def control_profile_items():
    """Preserve the actual path for callers checking ownership of a reservation."""
    home = Path.home().resolve()
    root = home / "DevTools/state"
    if not all(trusted(p, directory=True) for p in (home, root.parent, root)):
        return
    for directory in root.iterdir():
        if not trusted(directory, directory=True):
            continue
        config = directory / "env.sh"
        if trusted(config, private=True):
            try:
                values = profile(config, home)
            except ValueError:
                if trusted(directory / "ctl.sh", executable=True):
                    raise
                continue
            if "ENV_NAME" in values and "LIMA_INSTANCE" in values:
                yield config, values


def discover():
    targets, tasks, machines = {}, set(), Counter()
    home = Path.home().resolve()
    root = home / "DevTools/state"
    if not all(trusted(p, directory=True) for p in (home, root.parent, root)):
        return targets, tasks
    for directory in root.iterdir():
        if not trusted(directory, directory=True, private=True):
            continue
        if directory.name == "vm-setup":
            for task in directory.iterdir():
                # Untrusted directories contribute a name only. Never inspect their contents.
                try:
                    if stat.S_ISDIR(task.lstat().st_mode) and (
                            not trusted(task, directory=True, private=True) or os.path.lexists(task / "status.json")):
                        tasks.add(engine._env(task.name))
                except (OSError, ValueError):
                    continue
            continue
        try:
            result = deployed(directory, home)
        except (OSError, KeyError, ValueError):
            continue
        if result:
            env, target = result
            machines[target.lima_home, target.instance] += 1
            targets[env] = target if env not in targets else None
    # A second controller for one guest would bypass its per-directory lifecycle lock.
    return {env: target for env, target in targets.items()
            if target and machines[target.lima_home, target.instance] == 1}, tasks
