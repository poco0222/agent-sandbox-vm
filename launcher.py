"""Installed command. Keep the control link out of process arguments, logs and files."""
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from vmsetup import checkup, engine, hosts, instances, local, release, web

SOCKET = 'console.sock'
IDLE = 15 * 60


def status():
    print('ASVM', web.maintenance.version() or '源码工作区', '· 本机状态，未验证公网')
    try:
        environments = list(hosts.envs.discover(Path.home().resolve()))
        print('主机隔离', len(environments))
        for host in environments:
            row = hosts.inspect(host, None)
            browser = 'unknown'
            if row['ready']:
                profile, _, _, port, *_ = host.data()
                browser, _ = hosts.browser_state(profile, port)
            problem = row.get('installHint') or hosts.network_problem(row, browser)
            if 'cliSource' in row:
                print(' ', row['name'], row['cliSource'], '· 入口与工具路径', row['entryVersion'])
            print(' ', row['name'], '入口已安装' if row['ready'] else '入口未就绪',
                  problem or '本机网络启动检查通过。' + row.get('networkMessage', ''))
        progress = local.status()
        if progress['state'] != 'idle':
            print('  上次主机部署', progress['state'])
        targets, tasks = instances.discover()
        print('VM 与部署记录', len(tasks | targets.keys()))
        for name in sorted(tasks | targets.keys()):
            state = targets[name].vm_state() if name in targets else '无可用入口'
            try:
                progress = engine.status(name)['state']
            except engine.SetupError:
                progress = '部署记录无法读取，请核对 status.json 的内容和权限'
            print(' ', name, state, progress)
    except hosts.INVALID:
        sys.exit('部分状态无法读取，请在控制台检查。')


def serve():
    os.chdir(release.root())
    with release.lock('server.lock'), socket.socket(socket.AF_UNIX) as ipc, web.Server(engine) as server:
        if os.path.lexists(SOCKET):
            info = os.lstat(SOCKET)
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
                raise release.Error('控制台路径已被占用。')
            os.unlink(SOCKET)
        ipc.bind(SOCKET)
        ipc.listen()
        ipc.settimeout(0.5)
        listener = threading.Thread(target=server.serve_forever, daemon=True)
        listener.start()
        try:
            # Older updaters leave previous releases for the new console.
            if web.maintenance.version():
                try:
                    with release.lock('install.lock'):
                        release.prune(ROOT.name)
                except (release.Error, OSError):
                    pass
            while True:
                with server.lock:
                    now = time.monotonic()
                    if server.busy() or any(server.in_use.values()):
                        server.last_activity = now
                    elif server.stopping or now - server.last_activity >= IDLE:
                        server.stopping = True
                        break
                try:
                    connection, _ = ipc.accept()
                except socket.timeout:
                    continue
                with connection:
                    if not server.stopping:
                        server.last_activity = time.monotonic()
                        try:
                            connection.settimeout(2)
                            flags = connection.recv(2)
                            server.terminal_flags = flags.decode() if re.fullmatch(rb'[01]{2}', flags) else None
                            connection.sendall(server.launch_url.encode())
                        except OSError:
                            pass
        finally:
            os.unlink(SOCKET)
            server.shutdown()
            listener.join()


def connect():
    child = None
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(2)
                client.connect(SOCKET)
                client.sendall(checkup.categories(os.environ).encode())
                url = client.recv(256).decode()
                if re.fullmatch(r'http://127\.0\.0\.1:[0-9]{1,5}/#write=[\w-]{43}', url):
                    return url
        except (ConnectionResetError, BrokenPipeError, TimeoutError, socket.timeout):
            pass  # The old console may still be closing its socket after an upgrade.
        except (ConnectionRefusedError, FileNotFoundError):
            if child is None:
                child = subprocess.Popen(
                    [sys.executable, '-I', '-B', '-c',
                     'import sys; sys.path.insert(0, sys.argv[1]); import launcher; launcher.serve()', str(ROOT)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True, env={'HOME': str(Path.home().resolve()),
                                                 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin'})
        time.sleep(.08)
    raise release.Error('控制台无法启动，请检查安装目录，稍后重试。')


def main():
    if sys.argv[1:] == ['status']:
        return status()
    if len(sys.argv) != 1:
        sys.exit('用法：asvm 或 asvm status')
    os.chdir(release.directory(release.root()))
    url = connect()
    subprocess.run(['/usr/bin/osascript', '-'], input=f'open location "{url}"\n', text=True,
                   capture_output=True, check=True, timeout=12)


if __name__ == '__main__':
    try:
        main()
    except release.Error as error:
        sys.exit(str(error))
    except (OSError, ValueError, subprocess.SubprocessError):
        sys.exit('无法打开本机控制台，请检查浏览器和安装目录。')
