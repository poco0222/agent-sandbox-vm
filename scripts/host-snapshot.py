import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys

home = Path.home()
clash = home / "Library/Application Support/io.github.clash-verge-rev.clash-verge-rev"
project = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else None
roots = [clash, home / ".colima", home / "DevTools/state/colima"]
paths = {home / ".ssh/config"}
for root in roots:
    if not root.exists():
        continue
    paths.add(root)
    for path in root.rglob("*"):
        if path.is_symlink() or path.is_dir() or path.suffix in {".yaml", ".yml", ".json", ".js", ".mjs", ".toml", ".conf"}:
            if path.name in {"singleton-instance.json", "window_state.json"}:
                continue
            if any(part in {"logs", "service-logs", "diffdisk", "basedisk"} for part in path.relative_to(root).parts):
                continue
            paths.add(path)

protected = {}
for path in sorted(paths):
    if not path.exists() and not path.is_symlink():
        continue
    st = path.lstat()
    entry = [st.st_mtime_ns, stat.S_IMODE(st.st_mode)]
    if path.is_symlink():
        entry.append(str(path.readlink()))
    elif path.is_file():
        entry.append(hashlib.sha256(path.read_bytes()).hexdigest())
    protected[str(path)] = entry

result = {"protected": protected}
if project is not None:
    git_status = subprocess.check_output(
        ["git", "--no-optional-locks", "-C", str(project), "status", "--porcelain=v1", "--untracked-files=normal"],
        text=True,
    )
    result["git_status"] = git_status.splitlines()
print(json.dumps(result, ensure_ascii=False, indent=2))
