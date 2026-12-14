"""Pinned public bootstrap artifacts and verified local substitutes."""

import fcntl
import gzip
import hashlib
import os
import platform
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time

from . import SetupError


class GuestError(SetupError):
    """A deployment error suitable for the local UI."""


RELEASES = {
    "lima": (
        "https://github.com/lima-vm/lima/releases/download/v2.3.0/lima-2.3.0-Darwin-arm64.tar.gz",
        "b7af444bd8f91d3c307477e562f2cf3bd7595d62b9429185e4fa841563578cfc",
    ),
    "image": (
        "https://cloud-images.ubuntu.com/releases/noble/release-20261017/ubuntu-24.04-server-cloudimg-arm64.img",
        "50e24e1fb79e89116e939d90aa7738f7af48c442fa1bc2510131e0b39c50348e",
    ),
    "mihomo": (
        "https://github.com/MetaCubeX/mihomo/releases/download/v1.19.34/mihomo-linux-arm64-v1.19.34.gz",
        "daaf78a6240a282cdfd75bcbf98fe321f6bd52765cc29e79f344191198f0b50f",
    ),
}
CLAUDE_VERSION = "2.1.332"
CLAUDE_SHA256 = "50c305fcb8912851ce774429131d94ed6f84edbe3d8d0ed7a59dade5d893acc0"
MOZILLA_APT_KEY = "3ecc63922b7795eb23fdc449ff9396f9114cb3cf186d6f5b53ad4cc3ebfbb11f"
SAFE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def local_assets(value, *, verify=True):
    if not isinstance(value, dict) or value.keys() - RELEASES.keys() - {"claude"}:
        raise GuestError("离线材料支持 lima、image、mihomo 和 claude。")
    result = {}
    for name, asset in value.items():
        if (not isinstance(asset, dict) or set(asset) != {"path", "sha256"}
                or not isinstance(asset["path"], str) or not Path(asset["path"]).is_absolute()
                or not isinstance(asset["sha256"], str)
                or not re.fullmatch(r"[0-9a-fA-F]{64}", asset["sha256"])):
            raise GuestError(f"{name} 离线材料须包含绝对路径和 SHA-256。")
        source = Path(asset["path"])
        expected = asset["sha256"].lower()
        if name == "claude" and expected != CLAUDE_SHA256:
            raise GuestError(f"离线包必须是官方 Claude Code {CLAUDE_VERSION} Linux ARM64 版本。")
        if verify:
            check_file(source, expected, name)
        else:
            try:
                if not source.is_file():
                    raise ValueError
                with source.open("rb") as handle:
                    handle.read(1)
            except (OSError, ValueError):
                raise GuestError(f"{name} 材料不存在或无法读取。") from None
        result[name] = (source, expected)
    return result


def check_file(path, expected, name):
    try:
        valid = path.is_file() and file_digest(path) == expected
    except (OSError, ValueError):
        valid = False
    if not valid:
        raise GuestError(f"{name} 材料不存在、无法读取或 SHA-256 校验失败。")


def run(args, message, *, timeout=30, input=None, stdin=None, env=None, allowed=(0,)):
    if env is None:
        env = {"HOME": str(Path.home()), "PATH": SAFE_PATH, "LC_ALL": "C"}
    try:
        result = subprocess.run(
            args, input=input, stdin=stdin if stdin is not None or input is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout, env=env,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise GuestError(message) from None
    if result.returncode not in allowed:
        raise GuestError(message)
    return result


def run_install(args, script, env, notify, timeout=1800):
    """Stream the guest installer's small, line-oriented progress channel only."""
    deadline = time.monotonic() + timeout
    offset = 0
    try:
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, env=env) as proc:
            try:
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise GuestError("客机应用部署超时，请检查下载进度、软件源及客机服务。")
                    try:
                        output, _ = proc.communicate(script, timeout=min(2, remaining))
                    except subprocess.TimeoutExpired as error:
                        script = None
                        output = error.output or b""
                    if len(output) > 65536:
                        raise GuestError("客机应用安装进度异常。")
                    end = output.rfind(b"\n") + 1
                    for line in output[offset:end].splitlines():
                        notify(line)
                    offset = end
                    if proc.returncode is not None:
                        return proc.returncode
            finally:
                if proc.poll() is None:
                    proc.kill()
    except GuestError:
        raise
    except (OSError, ValueError, subprocess.SubprocessError):
        raise GuestError("客机应用管理通道异常，请检查 SSH 和部署进度目录。") from None


def private_dir(path, *, create=True):
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if path.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise GuestError("部署或缓存目录需由当前用户独占，权限为 0700。")
    if not path.is_dir():
        raise GuestError("部署或缓存路径已被占用。")


def atomic_write(path, value):
    if path.is_file() and not path.is_symlink() and path.read_bytes() == value:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(value)
            f.flush()
            os.fsync(f.fileno())
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def download(target, name, url, expected, report):
    partial = target.with_suffix(".part")
    fd = os.open(partial, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "ab") as output:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise GuestError(f"{name} 续传文件不安全，请检查缓存目录。")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if info.st_size and file_digest(partial) == expected:
            partial.replace(target)
            return
        deadline = time.monotonic() + 900
        for attempt in range(1, 4):
            offset = os.fstat(fd).st_size
            def progress():
                if report:
                    report(f"正在下载 {name}，第 {attempt} 次尝试，已接收 {os.fstat(fd).st_size // 1024} KiB。")
            progress()
            if time.monotonic() >= deadline:
                break
            args = ["/usr/bin/curl", "-q", "-fLsS", "--noproxy", "*", "--proto", "=https", "--proto-redir", "=https",
                    "--connect-timeout", "15", "--max-time", "900", "--speed-limit", "1024", "--speed-time", "30",
                    "--write-out", "%{stderr}%{http_code}"]
            if offset:
                args.extend(["--continue-at", str(offset)])
            with subprocess.Popen([*args, "--", url], stdin=subprocess.DEVNULL, stdout=output,
                                  stderr=subprocess.PIPE, env={"PATH": SAFE_PATH, "LC_ALL": "C"}) as proc:
                try:
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise GuestError(f"{name} 下载超时，请继续部署或提供离线包。")
                        try:
                            _, status = proc.communicate(timeout=min(3, remaining))
                            break
                        except subprocess.TimeoutExpired:
                            progress()
                finally:
                    if proc.poll() is None:
                        proc.kill()
            if proc.returncode == 0:
                if file_digest(partial) == expected:
                    partial.replace(target)
                    return
                output.truncate(0)
                if attempt == 3:
                    raise GuestError(f"{name} 启动材料 SHA-256 校验失败。")
            elif offset and (proc.returncode in (33, 36) or status.endswith(b"416")):
                # The server rejected our Range. Never append a full response to a prefix.
                output.truncate(0)
    raise GuestError(f"无法下载 {name} 启动材料，可继续部署或提供带 SHA-256 的离线包。")


def cached_asset(cache, name, local, report=None):
    url, expected = RELEASES[name]
    source, expected = local.get(name, (None, expected))
    target = cache / f"{name}-{expected}"
    try:
        if not target.is_symlink() and target.is_file() and file_digest(target) == expected:
            return target, expected
    except OSError:
        pass
    if source is None:
        try:
            download(target, name, url, expected, report)
        except BlockingIOError:
            raise GuestError(f"{name} 材料正在下载，请稍后继续。") from None
        except (OSError, subprocess.SubprocessError):
            raise GuestError(f"无法下载 {name} 启动材料，请检查缓存目录或提供离线包。") from None
    else:
        with tempfile.TemporaryDirectory(dir=cache) as work:
            output = Path(work) / "download"
            try:
                shutil.copyfile(source, output)
            except OSError:
                raise GuestError(f"无法复制 {name} 离线材料。") from None
            check_file(output, expected, name)
            output.chmod(0o600)
            output.replace(target)
    return target, expected


def probe_core(stage, *, download_allowed=False):
    # Only execute a fresh copy of the exact pinned Darwin artifact, never a PATH or client binary.
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise GuestError("出口检测需要 Apple Silicon Mac。")
    sha = "1a7a20eca63fbbaec90137717465bfde488d0db2a3a79b8fadebf9b2545b6e4c"
    cache = Path.home().resolve() / "DevTools/state/asvm-install-assets"
    if cache.resolve() != cache:
        raise GuestError("检测工具缓存目录不安全。")
    private_dir(cache, create=download_allowed)
    archive = cache / ("darwin-" + sha)
    if not os.path.lexists(archive) and download_allowed:
        try:
            download(archive, "Mihomo", "https://github.com/MetaCubeX/mihomo/releases/download/"
                     "v1.19.34/mihomo-darwin-arm64-v1.19.34.gz", sha, None)
        except (GuestError, OSError, subprocess.SubprocessError):
            raise GuestError("无法下载或校验 Mac 检测工具。首次测量需要直连 GitHub，请检查网络和缓存权限后重试。") from None
    if archive.is_symlink() or not archive.is_file() or archive.stat().st_size > 32 * 1024 * 1024:
        raise GuestError("检测工具缓存无效，请核对下载材料。")
    payload = archive.read_bytes()
    if digest(payload) != sha:
        raise GuestError("检测工具 SHA-256 校验失败。")
    binary = stage / "probe-core"
    with binary.open("xb") as output:
        output.write(gzip.decompress(payload))
    binary.chmod(0o700)
    return binary


def lima_binary(home, cache, local, report=None):
    installed = home / "DevTools/containers/lima/current/bin/limactl"
    versioned = home / "DevTools/containers/lima/2.3.0/bin/limactl"
    candidates = [] if "lima" in local else [installed, versioned]
    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            version = run([str(path), "--version"], "无法检查本地 Lima 版本。").stdout
            if version.strip() == b"limactl version 2.3.0":
                return path.resolve()
    archive, expected = cached_asset(cache, "lima", local, report)
    destination = versioned.parents[1] if "lima" not in local else cache / f"lima-install-{expected}"
    if "lima" in local:
        private_dir(destination.parent)
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        with tempfile.TemporaryDirectory(dir=destination.parent) as work:
            unpacked = Path(work) / "lima"
            unpacked.mkdir(mode=0o700)
            run(["/usr/bin/tar", "-xzf", str(archive), "-C", str(unpacked)],
                "无法解包已校验的 Lima 安装包。")
            if not (unpacked / "bin/limactl").is_file():
                raise GuestError("离线 Lima 包缺少 bin/limactl。")
            unpacked.rename(destination)
    binary = destination / "bin/limactl"
    version = run([str(binary), "--version"], "无法运行 Lima 安装包内的程序。").stdout
    if version.strip() != b"limactl version 2.3.0":
        raise GuestError("部署需要 Apple Silicon 版 Lima 2.3.0。")
    return binary
