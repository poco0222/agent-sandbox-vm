"""Synthetic Mac with private files and fake host tools for console tests."""
import json
from pathlib import Path
import shutil
import stat
import sys
import tempfile

from native import runtime

SOURCE = Path(runtime.__file__).parent

FAKE_TOOL = '''
import json, os, pathlib, subprocess, sys
name, *args = sys.argv[1:]
name = pathlib.Path(name).name
with open(os.environ['TOOL_LOG'], 'a') as log:
    log.write(json.dumps([name, args, os.environ.get('HTTPS_PROXY'), os.environ.get('ALL_PROXY')]) + '\\n')
if name == 'ps':
    print(os.environ.get('PROCESS_ROWS', ''))
    sys.exit(0)
if name == 'nc':
    assert args[:4] == ['-z', '-w', '2', '127.0.0.1'] and len(args) == 5
    sys.exit(int(os.environ.get('NC_FAIL', '0')))
if name == 'curl':
    assert args[:5] == ['-q', '--noproxy', '', '--proxy', os.environ['PROXY_URL']]
    if args[-1] == 'https://api6.ipify.org':
        print('\\n200:000',end='')
        sys.exit(int(os.environ.get('V6_STATUS','56')))
    assert args[-1] == 'https://api.ipify.org'
    print(os.environ.get('EXIT_IP', '203.0.113.8'))
    sys.exit(0)
if name == 'lsregister':
    assert len(args) == 2 and args[0] in ('-f', '-u')
    if args[0] == '-u':
        assert pathlib.Path(args[1]).is_dir()
        sys.exit(int(os.environ.get('UNREGISTER_FAIL', '0')))
    sys.exit(int(os.environ.get('REGISTER_FAIL', '0')))
if name == 'open':
    if args[:2] == ['-n', '-g']:
        assert args[2] == '-W' and args[4:] == ['--args', '--register-only']
        if os.environ.get('ACTIVATE_FAIL'):
            sys.exit(1)
        executable = pathlib.Path(args[3]) / 'Contents/MacOS/launch'
        sys.exit(subprocess.run([executable, *args[5:]]).returncode)
    assert args[:2] == ['-n', '-a'] and args[3] == '--args'
    sys.exit(0)
if name == 'claude':
    sys.exit(int(os.environ.get('CLI_STATUS', '0')))
sys.exit('unexpected command')
'''

def snapshot(root):
    return {str(path.relative_to(root)): (stat.S_IMODE(path.stat().st_mode), path.stat().st_mtime_ns,
                                          path.read_bytes() if path.is_file() else None)
            for path in root.rglob('*')}


class MacFixture:
    def __init__(self, case):
        directory = tempfile.TemporaryDirectory(prefix="local '$ tests ")
        case.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.home, self.bin, self.repo, self.tmp = [self.root / name for name in ('home', 'bin', 'repo', 'tmp')]
        for path in (self.home, self.bin, self.repo / 'native', self.tmp):
            path.mkdir(parents=True)
        for name in ('runtime.py', 'links.py'):
            shutil.copy2(SOURCE / name, self.repo / 'native')
        self.write(self.root / 'mock.py', FAKE_TOOL)
        self.log = self.root / 'calls.jsonl'
        self.entry = self.home / 'DevTools/tools/claude-env-kit/bin/claude-env'
        self.state = self.home / 'DevTools/state/claude-env-kit'
        self.config = self.home / '.config/claude-env-kit/config.env'
        self.effective = self.home / runtime.CLASH_DIR / 'clash-verge.yaml'
        self.registry = self.effective.with_name('profiles.yaml')
        self.subscription = self.effective.parent / 'profiles/fixture.yaml'
        self.write(self.registry, 'current: fixture\nitems:\n- {uid: fixture, type: local, file: fixture.yaml}\n')
        self.chrome = self.home / 'Applications/Google Chrome.app'
        self.write(self.chrome / 'Contents/MacOS/Google Chrome', 'fixture', 0o700)
        self.write(self.home / 'Applications/Clash Verge.app/Contents/MacOS/verge-mihomo', '#!/bin/sh\nexit 0\n', 0o700)
        for name in ('ps', 'nc', 'curl', 'lsregister', 'open', 'claude', 'osascript', 'sudo', 'launchctl', 'security'):
            self.write(self.bin / name, '#!/bin/sh\nexec "$TEST_PYTHON" -I -B "$TEST_TOOL" "$0" "$@"\n', 0o700)
        self.env = {'HOME': str(self.home), 'PATH': f'{self.bin}:/usr/bin:/bin', 'TMPDIR': str(self.tmp),
                    'TEST_PYTHON': sys.executable, 'TEST_TOOL': str(self.root / 'mock.py'), 'TOOL_LOG': str(self.log),
                    'ASVM_APPLICATIONS_DIR': str(self.root / 'system apps')}

    def write(self, path, content, mode=0o600):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        path.chmod(mode)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
