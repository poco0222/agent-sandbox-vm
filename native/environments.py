"""Read-only discovery and ownership checks for dedicated Mac launchers."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import plistlib
import re
import shlex
import subprocess
import tempfile

from . import install, runtime as rt


@dataclass(frozen=True)
class Host:
    name: str
    config: Path
    entry: Path
    launcher: Path
    state: Path
    kind: str = 'managed'

    @property
    def bundle(self):
        return {'CFBundleIdentifier': 'org.asvm.chrome.' + self.name, 'CFBundleExecutable': 'launch',
                'CFBundlePackageType': 'APPL', 'CFBundleVersion': '1',
                'CFBundleName': self.app.stem, 'CFBundleDisplayName': self.app.stem}

    @property
    def app(self):
        return rt.isolated_paths(Path.home().resolve(), self.name)[2]

    @property
    def handler(self):
        if self.kind == 'ny':
            return self.entry.parent.parent / 'Claude Code NY URL Handler.app'
        return self.state / 'Claude Link.app'

    @property
    def owner(self):
        return self.state / 'owner.json'

    def data(self):
        home = Path.home().resolve()
        return rt.isolated_config(self.config, home, self.name if self.kind == 'managed' else None)

    def ownership(self):
        info = rt.own_path(self.owner, directory=False)
        if not info:
            return None
        if info.st_mode & 0o077 or info.st_size > 512:
            raise ValueError
        data = json.loads(self.owner.read_bytes())
        if 'external' in data:
            if (not re.fullmatch('[a-f0-9]{64}', data['external']) or 'manual' in data
                    or not isinstance(data.get('egress'), str)):
                raise ValueError
            rt.proxy_settings(str(data['port']), data['egress'])
            valid = 1024 <= data['port'] <= 65535
        else:
            valid = 41000 <= data['port'] < 49000
        if (data.get('name') != self.name or type(data['port']) is not int or not valid
                or not re.fullmatch('[a-f0-9]{64}', data['choice'])):
            raise ValueError
        return data

    def external(self):
        return (self.ownership() or {}).get('external') if self.kind == 'managed' else None

    def registered(self):
        if not install.inspect_app(self.app, Path.home().resolve(), self.bundle):
            return False
        receipt, stamp = install.app_receipt(self.app, self.state)
        return bool(rt.own_path(receipt, False) and
                    install.registration_matches(self.app, receipt.read_bytes(), stamp))

    def verify_release(self):
        script = self.entry.read_bytes()
        cmd = shlex.split(script.decode().splitlines()[-1])
        release = Path(cmd[-2]).parent
        if (release.parent != self.state / 'releases' or not re.fullmatch('[a-f0-9]{64}', release.name)
                or script != install.entry_script(release, self.config)):
            raise ValueError
        install.private_dir(release / 'terminal-tools', Path.home().resolve())
        parts = []
        for filename in ('settings.json', 'runtime.py', 'links.py'):
            path = release / filename
            if not rt.own_path(path, False) or path.stat().st_mode & 0o077:
                raise ValueError
            parts.append(path.read_bytes())
        settings = json.loads(parts[0])
        if (sha256(b''.join(parts)).hexdigest() != release.name or settings.get('name') != self.name
                or settings.get('launcher') != str(self.launcher) or settings.get('config') != str(self.config)
                or settings.get('external') != self.external()):
            raise ValueError
        for tool in ('open', 'osascript'):
            helper = release / 'terminal-tools' / tool
            if (not rt.own_path(helper, False) or not os.access(helper, os.X_OK) or
                    helper.read_bytes() != install.helper_script(release, tool)):
                raise ValueError
        return parts

    def inspect(self):
        home = Path.home().resolve()
        rt.home_dir(self.entry.parent, home)
        if self.kind == 'managed':
            for directory in (self.entry.parent, self.state, self.config.parent):
                install.private_dir(directory, home)
            profile, account, app = rt.isolated_paths(home, self.name)
            for directory in (profile, account):
                install.private_dir(directory, home)
            owned = self.ownership()
            if not owned and any(rt.file_stat(p) for p in
                                 (self.entry, self.config, self.launcher, app, profile, account, self.state)):
                raise rt.SetupError('专用目录已存在，无法确认归属')
            if owned and not rt.file_stat(self.config) and any(rt.file_stat(item) for item in
                                                               (self.entry, self.launcher, app, profile, account)):
                raise rt.SetupError('独立目录已被占用，无法安全认领')
            if owned and rt.file_stat(self.config):
                data = self.data()
                if (data[3] != owned['port'] or choice_digest(data[5]) != owned['choice']
                        or 'external' in owned and str(data[4]) != owned['egress']):
                    raise ValueError
            if rt.own_path(self.entry, False):
                self.verify_release()
            if rt.own_path(self.launcher, False) and self.launcher.read_bytes() != install.launcher_script(self.entry):
                raise ValueError
            exists = install.inspect_app(app, home, self.bundle)
            if exists and (app / 'Contents/MacOS/launch').read_bytes() != install.app_script(self.entry):
                raise install.AppMismatch()
        else:
            if not rt.own_path(self.launcher, False) or not rt.own_path(self.entry, False):
                return False
            lines = self.launcher.read_text().strip().splitlines()
            if (len(lines) != 2 or lines[0] != '#!/bin/sh' or
                    shlex.split(lines[1]) != ['exec', str(self.entry), 'cc', '$@']):
                return False
            with self.entry.open('rb') as file:
                source = file.read(65536)
            if not all(tag in source for tag in (b'CLAUDE_CONFIG_DIR', b'EXPECTED_PROXY_GROUP',
                                                  b'check_listener_and_exit', b'os.execve')):
                return False
        return all(rt.own_path(item, False) and not item.stat().st_mode & 0o022 and os.access(item, os.X_OK)
                   for item in (self.entry, self.launcher))


def choice_digest(group):
    return sha256(group.encode()).hexdigest()


RESERVED_NAMES = {'env', 'ny', 'kit', 'legacy', 'custom', 'installers', 'example'}
NAME_HINT = '名称与保留入口冲突，请改用 work 或 team-1 等名称。'


def managed(home, name):
    if name in RESERVED_NAMES:
        raise rt.SetupError(NAME_HINT)
    rt.isolated_paths(home, name)
    root = Path('claude-env-kit/hosts') / name
    folder = home / 'DevTools/tools' / root / 'bin'
    return Host(name, home / '.config' / root / 'config.env', folder / 'claude-env',
                folder / ('claude-' + name), home / 'DevTools/state' / root)


def discover(home):
    tools = home / 'DevTools/tools'
    state = home / 'DevTools/state'
    ny = tools / 'claude-env-ny/bin'
    host = Host('ny', home / '.config/claude-env-ny/config.env', ny / 'claude-env-ny',
                ny / 'claude-ny', state / 'claude-env-ny', 'ny')
    try:
        rt.home_dir(host.entry.parent, home)
        rt.home_dir(host.config.parent, home)
        if rt.file_stat(host.config) or rt.file_stat(host.entry):
            yield host
    except (rt.SetupError, OSError):
        yield host
    names = set()
    for root in (tools, state, home / '.config'):
        folder = rt.home_dir(root / 'claude-env-kit/hosts', home)
        if folder.exists():
            names.update(p.name for p in folder.iterdir() if len(p.name) <= 32 and
                         re.fullmatch('[a-z][a-z0-9]*(?:-[a-z0-9]+)*', p.name))
    for name in sorted(names - RESERVED_NAMES):
        yield managed(home, name)


def publish(host, tools, port, expected, group):
    home = Path.home().resolve()
    if host != managed(home, host.name):
        raise rt.SetupError('环境入口与部署目标不一致')
    profile, account, app = rt.isolated_paths(home, host.name)
    if not rt.file_stat(host.config):
        values = dict(LOCAL_PROXY_PORT=str(port), EXPECTED_EXIT_IP=str(expected), EXPECTED_PROXY_GROUP=group,
                      CHROME_DATA_DIR=str(profile), CHROME_APP_DIR=str(app.parent), CLAUDE_CONFIG_DIR=str(account))
        host.config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        payload = ''.join(f'{key}={json.dumps(value, ensure_ascii=False)}\n' for key, value in values.items())
        install.write_file(host.config, payload.encode(), 0o600, exclusive=True)
    if host.data() != (profile, account, app, port, expected, group):
        raise ValueError
    for directory in (profile, account):
        install.private_dir(directory, home).mkdir(mode=0o700, parents=True, exist_ok=True)
    rt.webrtc(profile, seed=True)
    install.publish_entry(home, host.entry, host.state, host.config, tools, name=host.name, external=host.external())
    install.write_file(host.launcher, install.launcher_script(host.entry), 0o700)


def link_target(host):
    return str(host.handler), 'org.asvm.link.' + host.name


def handler_script(host):
    return '''on open location rawURL
    do shell script "exec " & quoted form of %s & " --handle-uri " & quoted form of rawURL
end open location''' % json.dumps(str(host.launcher), ensure_ascii=False)


def install_handler(host, tools):
    app = host.handler
    receipt = host.state / 'handler.sha256'
    if not rt.own_path(app, True):
        with tempfile.TemporaryDirectory(dir=host.state) as temporary:
            staged = Path(temporary) / app.name
            subprocess.run(['/usr/bin/osacompile', '-o', str(staged), '-e', handler_script(host)],
                           check=True, capture_output=True, timeout=25)
            info = staged / 'Contents/Info.plist'
            data = plistlib.loads(info.read_bytes())
            data.update(CFBundleIdentifier=link_target(host)[1], LSUIElement=True,
                        CFBundleURLTypes=[{'CFBundleURLSchemes': ['claude-cli'], 'CFBundleTypeRole': 'Viewer'}])
            info.write_bytes(plistlib.dumps(data))
            subprocess.run(['/usr/bin/codesign', '-s', '-', '--force', str(staged)],
                           check=True, capture_output=True, timeout=25)
            install.write_file(receipt, handler_digest(staged), 0o600)
            staged.rename(app)
    verify_handler(host)
    subprocess.run([tools['lsregister'], '-f', str(app)], check=True, capture_output=True, timeout=15)


def verify_handler(host):
    receipt = host.state / 'handler.sha256'
    info = rt.own_path(receipt, False)
    if (not info or info.st_mode & 0o077 or not rt.own_path(host.handler, True)
            or receipt.read_bytes() != handler_digest(host.handler)):
        raise ValueError


def handler_digest(path):
    digest = sha256()
    for file in sorted(path.rglob('*')):
        if file.is_symlink():
            raise ValueError
        if file.is_file():
            digest.update(str(file.relative_to(path)).encode() + b'\0' + sha256(file.read_bytes()).digest())
    return digest.hexdigest().encode()
