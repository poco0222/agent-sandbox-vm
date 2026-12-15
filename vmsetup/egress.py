"""Measure a proposed route in a private, temporary Mihomo process before publication."""
from contextlib import contextmanager
from ipaddress import IPv4Address
import json
from pathlib import Path
import re
import secrets
import socket
import subprocess
import tempfile
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from native import network_setup as clash
from . import ActionRequired, network, guest_assets


def public(value):
    if not isinstance(value, str):
        raise ValueError
    ip = IPv4Address(value)
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        raise ValueError
    return str(ip)


@contextmanager
def probe_proxy(proxies, *, guarded=False):
    with tempfile.TemporaryDirectory(prefix="asvm-exit-") as directory:
        stage = Path(directory).resolve()
        binary = (guest_assets.probe_core(stage, download_allowed=True) if guarded
                  else clash.installed_mihomo(Path.home().resolve()))
        if not binary:
            raise ActionRequired("请先安装带 Mihomo 的 Clash Verge。")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        auth = "measure:" + secrets.token_urlsafe(32)
        config = {"port": port, "allow-lan": False, "bind-address": "127.0.0.1", "ipv6": False,
                  "mode": "rule", "log-level": "silent", "authentication": [auth],
                  "proxies": proxies, "rules": ["MATCH," + proxies[-1]["name"]]}
        with (stage / "candidate.yaml").open("x") as handle:
            json.dump(config, handle)
        clash.offline_validate(stage / "empty", stage, (), binary)
        env = clash.private_environment(stage)
        command = []
        if guarded:
            policy = ('(version 1) (allow default) (deny network-outbound (remote ip "*:*")) '
                      f'(allow network-outbound (remote ip "localhost:{proxies[0]["port"]}"))')
            command = [clash.SANDBOX, "-p", policy]
        with subprocess.Popen([*command, binary, "-d", str(stage), "-f", str(stage / "candidate.yaml")],
                              cwd=stage, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL) as proc:
            try:
                for _ in range(60):
                    if proc.poll() is not None:
                        raise OSError
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=.1):
                            break
                    except OSError:
                        time.sleep(.05)
                else:
                    raise OSError
                yield port, auth
                if proc.poll() is not None:
                    raise OSError
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()


def fetch(proxies, url, *, guarded=False):
    with probe_proxy(proxies, guarded=guarded) as (port, auth):
        result = subprocess.run(["/usr/bin/curl", "-q", "--config", "-", "-fsS", "-4", "--noproxy", "",
                                 "--proxy", f"http://127.0.0.1:{port}", "--proto", "=https", "--max-time", "18",
                                 "--max-filesize", "32768", url], timeout=20, check=True, capture_output=True,
                                input=f'proxy-user = "{auth}"\n'.encode(), env={"PATH": "/usr/bin:/bin"})
        return json.loads(result.stdout)


def resolve(node, first=None):
    host = node["server"]
    if re.fullmatch(r"[0-9.]+", host):
        return dict(node, server=public(host))
    # Only bootstrap the first endpoint locally. Landing DNS always goes over that hop.
    if first is None:
        answers = [public(row[4][0]) for row in socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)]
    else:
        data = fetch([first], "https://dns.google/resolve?type=A&name=" + host)
        answers = [public(row["data"]) for row in data.get("Answer", []) if row["type"] == 1]
        if data.get("Status") != 0 or not answers:
            raise ActionRequired("首跳无法解析 VPS 域名的公网 IPv4 地址。")
    pinned = dict(node, server=min(answers))
    if node.get("tls") or node["type"] in ("trojan", "hysteria2", "anytls"):
        field = "servername" if node["type"] in ("vless", "vmess") else "sni"
        if not pinned.get(field):
            pinned[field] = host
    return pinned


def manual_guidance(original, measured):
    # Only pinned DNS results and fixed protocol literals may leave the private route.
    hints = []
    for key, label in (("first_hop", "首跳"), ("landing", "落地")):
        if key not in original:
            hints.append("首跳沿用所选订阅节点的全部参数，只修改名称。")
            continue
        source, node = original[key], measured[key]
        parts = ["server 填原 IPv4" if source["server"] == node["server"]
                 else "server: " + public(node["server"])]
        for option in ("tls", "udp"):
            if type(node.get(option)) is bool:
                parts.append(option + (": true" if node[option] else ": false"))
        for option in ("sni", "servername"):
            if option in node:
                parts.append(option + (" 填原值" if source.get(option) else " 填原域名（小写）"))
        for option, value in (("alterId", 0), ("cipher", "auto"), ("client-fingerprint", "chrome"),
                              ("flow", "xtls-rprx-vision"), ("network", "ws"), ("network", "grpc")):
            if type(node.get(option)) is type(value) and node[option] == value:
                parts.append(f"{option}: {value}")
        reality = node.get("reality-opts")
        if isinstance(reality, dict):
            parts.append("reality-opts 中 public-key 填原公钥")
            if "short-id" in reality:
                parts.append('short-id: ""' if reality["short-id"] == "" else "short-id 填原值")
        if "ws-opts" in node:
            parts.append("ws-opts 保留 path（默认 /）及原有 headers.Host")
        if "grpc-opts" in node:
            parts.append('grpc-opts 保留 grpc-service-name（默认 ""）')
        if "alpn" in node:
            parts.append("alpn 按原顺序填列表")
        hints.append(label + " · " + "，".join(parts))
    return hints


def location(report):
    meta = {}
    country = report.get("country")
    if isinstance(country, str) and re.fullmatch("[A-Z]{2}", country):
        meta["country"] = country
    city = report.get("city")
    if isinstance(city, str) and 0 < len(city) <= 96 and city.isprintable():
        meta["city"] = city.strip()
    loc = report.get("loc")
    if isinstance(loc, str) and re.fullmatch(r"-?\d{1,2}(?:\.\d{1,12})?,-?\d{1,3}(?:\.\d{1,12})?", loc):
        lat, lon = map(float, loc.split(","))
        if abs(lat) <= 90 and abs(lon) <= 180:
            meta["loc"] = loc
    return meta


def observation(report):
    ip = public(report["ip"])
    zone = report["timezone"]
    if not isinstance(zone, str) or not re.fullmatch(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)+", zone):
        raise ValueError
    ZoneInfo(zone)
    return {"egress_ip": ip, "timezone": zone, "meta": location(report)}


def measure_client(request):
    route = network.client_route(request, measure=True)
    landing = request["landing"]
    binding = (route.key, route.ip, route.target, route.binding, route.listener)
    try:
        with network.panel.landing_relay(binding) as relay:
            first = {"name": "asvm-source", "type": "http", "server": "127.0.0.1", "port": relay.server_address[1]}
            outbound = dict(landing, name="asvm-exit", **{"dialer-proxy": first["name"], "ip-version": "ipv4",
                                                        "udp": False})
            exit_info = observation(fetch([first, outbound], "https://ipinfo.io/json", guarded=True))
            if not relay.verified.is_set():
                raise ValueError
    except guest_assets.GuestError:
        raise
    except network.panel.CLIENT_ERRORS + (ZoneInfoNotFoundError, clash.SetupError):
        raise ActionRequired("未能经本机客户端、指定首跳和落地测得出口，请检查连接及检测工具。") from None
    return {**request, **exit_info, "source_digest": route.binding}


def measure(request):
    if "client" in request:
        return measure_client(request)
    _, proxy, _ = network.selection(request)
    landing = network.validate_landing(request["landing"], allow_domain=True)
    udp = landing["type"] in network.UDP_TYPES
    if udp and (proxy.get("udp") is False or proxy["type"] == "http"):
        raise ActionRequired("此落地协议需要支持 UDP 的首跳，请更换首跳节点。")
    if "first_hop" in request:
        try:
            proxy = resolve(proxy)
        except (OSError, ValueError):
            raise ActionRequired("请检查首跳 VPS 的域名或公网 IPv4 地址。") from None
        if udp:
            proxy["udp"] = True
        request = {**request, "first_hop": proxy}
    first = dict(proxy, name="asvm-source")
    try:
        landing = resolve(landing, first)
        if "first_hop" in request:
            network.check_endpoints(proxy, landing)
        outbound = dict(landing, name="asvm-exit", **{"dialer-proxy": first["name"], "ip-version": "ipv4"})
        exit_info = observation(fetch([first, outbound], "https://ipinfo.io/json"))
    except ActionRequired:
        raise
    except (clash.SetupError, OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.SubprocessError, ZoneInfoNotFoundError):
        raise ActionRequired("未能通过所选首跳和 VPS 测得公网 IPv4 与时区。请检查节点、协议或连通性。") from None
    return {**request, "landing": landing, **exit_info,
            "source_digest": network.node_digest(proxy)}
