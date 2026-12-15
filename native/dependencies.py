"""Prepare missing macOS dependencies. Inspect installed files without launching apps."""

import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
import tempfile


CHROME = "Google Chrome"
CLASH = "Clash Verge"
CLI = "Claude Code"
APP_EXECUTABLES = {
    CHROME: "Google Chrome.app/Contents/MacOS/Google Chrome",
    CLASH: "Clash Verge.app/Contents/MacOS/verge-mihomo",
}
CLI_VERSION = "2.1.332"
CLI_LOCATION = Path("DevTools/cli/claude-code") / CLI_VERSION / "bin/claude"
DOWNLOADS = {
    CHROME: ("https://dl.google.com/chrome/mac/universal/stable/GGRO/googlechrome.dmg", None),
    CLASH: ("https://github.com/clash-verge-rev/clash-verge-rev/releases/download/v2.5.10/"
            "Clash.Verge_2.5.10_aarch64.dmg",
            "40d4a7da4543d75f573a5cfcc31543b0b4bf7e02caa122a9ca50654859585839"),
    CLI: (f"https://downloads.claude.ai/claude-code-releases/{CLI_VERSION}/darwin-arm64/claude",
          "5b8214f8f082f3187420b27b4063b9b4f4d9412cd66ea436d6d1966ad582700f"),
}


def cli_destination():
    return Path.home() / CLI_LOCATION


def cli_conflict():
    if os.environ.get("CLAUDE_BIN"):
        return f"CLAUDE_BIN 必须指向官方 Claude Code {CLI_VERSION}，请修正路径。"
    if os.path.lexists(cli_destination()):
        return f"Claude Code {CLI_VERSION} 的安装位置已被占用。请核对原文件或指定合规的 CLAUDE_BIN，不会覆盖已有文件。"
    return ""


def resolve_cli():
    override = os.environ.get("CLAUDE_BIN")
    candidates = (shutil.which(override),) if override else (
        cli_destination(), Path.home() / "DevTools/cli/claude-code/bin/claude",
        shutil.which("claude"), Path.home() / ".local/bin/claude")
    for candidate in candidates:
        if candidate and executable(Path(candidate)):
            try:
                path = Path(candidate).resolve(strict=True)
                verify_digest(path, DOWNLOADS[CLI][1])
                return str(path)
            except (ValueError, OSError, RuntimeError):
                continue
    return None


def executable(path):
    return path.is_file() and os.access(path, os.X_OK)


def installed(name):
    if name in APP_EXECUTABLES:
        roots = (Path.home() / "Applications",
                 Path(os.environ.get("ASVM_APPLICATIONS_DIR", "/Applications")))
        return any(executable(root / APP_EXECUTABLES[name]) for root in roots)
    return resolve_cli() is not None


def verify_digest(path, expected):
    digest = hashlib.sha256()
    with path.open("rb") as data:
        for block in iter(lambda: data.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != expected:
        raise ValueError("安装包 SHA-256 与发布记录不符")


def fetch(name, path):
    url, digest = DOWNLOADS[name]
    subprocess.run(["/usr/bin/curl", "-q", "--fail", "--silent", "--show-error",
                    "--location", "--proto", "=https", "--proto-redir", "=https",
                    "--connect-timeout", "20", "--max-time", "900", "--output", str(path),
                    "--", url], check=True, capture_output=True)
    if digest:
        verify_digest(path, digest)


def open_installer(name, directory):
    dmg = directory / (name + ".dmg")
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        artifact = Path(temp) / dmg.name
        fetch(name, artifact)
        artifact.chmod(0o600)
        # curl does not add Finder's quarantine flag. Keep normal macOS first-open checks.
        subprocess.run(["/usr/bin/xattr", "-w", "com.apple.quarantine",
                        "0081;00000000;ASVM;", str(artifact)], check=True, capture_output=True)
        try:
            os.link(artifact, dmg)
        except FileExistsError:
            dmg = Path(tempfile.mkdtemp(dir=directory)) / dmg.name
            os.link(artifact, dmg)
    subprocess.run(["/usr/bin/open", str(dmg)], check=True, capture_output=True)


def install(name):
    if name == CLI:
        dest = cli_destination()
        conflict = cli_conflict()
        if conflict:
            raise ValueError(conflict)
        directory = Path.home()
        for part in dest.parent.relative_to(directory).parts:
            directory /= part
            directory.mkdir(mode=0o700, exist_ok=True)
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise ValueError(f"安装路径需是当前用户管理的目录：{directory}")
        with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
            artifact = Path(temp) / "claude"
            fetch(CLI, artifact)
            artifact.chmod(0o755)
            subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(artifact)], check=True, capture_output=True)
            os.link(artifact, dest)  # Publish only a complete binary; never replace another installer’s file.
        return

    with tempfile.TemporaryDirectory() as temp:
        open_installer(name, Path(temp))
        input(f"请在安装窗口中将 {name} 拖入「应用程序」，完成后按回车继续。")


def supported():
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if not supported():
        print("本机安装目前支持 Apple Silicon macOS。", file=sys.stderr)
        return 1
    if os.geteuid() == 0:
        print("请使用当前登录用户运行安装入口。", file=sys.stderr)
        return 1
    missing = [name for name in DOWNLOADS if not installed(name)]
    for name in missing:
        where = cli_destination() if name == CLI else "应用程序（由安装窗口确认）"
        print(f"缺少 {name}。来源 {DOWNLOADS[name][0]}。安装位置 {where}")
    if args.dry_run or not missing:
        return 0
    if not sys.stdin.isatty():
        print("依赖尚未齐备。请在交互式终端运行同一命令以确认安装。", file=sys.stderr)
        return 1
    try:
        for name in missing:
            if installed(name):
                continue
            if input(f"从上述官方来源下载并准备 {name}？[y/N] ").strip().lower() != "y":
                print("已暂停。可重新运行同一命令继续。", file=sys.stderr)
                return 1
            install(name)
            if not installed(name):
                raise ValueError(f"尚未找到可用的 {name}，完成安装后重新运行")
    except (EOFError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"依赖准备未完成：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
