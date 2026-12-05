r"""手机 / 平板访问：在主服务之外再开一个 0.0.0.0 的 HTTP 监听。

主服务仍然只绑 127.0.0.1（桌面 WebView2 用），手机走这个额外端口：

- 同一 Wi-Fi：http://<局域网 IP>:8766/?t=<token>
- 外网：装 Tailscale，手机和电脑登录同一账号后
  http://<100.x 的 Tailscale IP>:8766/?t=<token>

不开这个监听时，端口根本不存在；开了以后也只放行本机 / 局域网 /
Tailscale 的 Host（见 services/auth.py），并且所有 /api 仍然要令牌。
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import shutil
import socket
import subprocess
import threading
import time
from http.server import ThreadingHTTPServer

from services import auth

logger = logging.getLogger("remote")

DEFAULT_PORT = 8766
PORT_TRIES = 12
# 手机端在这些端口上等"我在哪儿"的广播（见 mobile 的 LanFinder）
LAN_ADVERT_PORT = 47667
LAN_ADVERT_INTERVAL = 3.0
TAILSCALE_PATHS = (
    r"C:\Program Files\Tailscale\tailscale.exe",
    r"C:\Program Files (x86)\Tailscale\tailscale.exe",
)


def _lan_advert_payload(port: int) -> bytes:
    """一包 JSON：手机收到就不用再让用户从电脑上复制地址了。"""
    lan = lan_ip()
    if not lan:
        return b""
    payload = {
        "app": "veyra",
        "url": f"http://{lan}:{port}/?t={auth.token()}",
        "lan_ip": lan,
        "port": port,
        "name": socket.gethostname(),
    }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")



def _tailscale_exe() -> str:
    found = shutil.which("tailscale")
    if found:
        return found
    for path in TAILSCALE_PATHS:
        if os.path.isfile(path):
            return path
    return ""


def _run(cmd: list[str], timeout: float = 3.0) -> str:
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        done = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=flags,
        )
        return (done.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def tailscale_ip() -> str:
    """Tailscale 的 100.x 地址；没装 / 没登录时返回空串。"""
    exe = _tailscale_exe()
    if not exe:
        return ""
    for line in _run([exe, "ip", "-4"]).splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ip = ipaddress.ip_address(line)
        except ValueError:
            continue
        if ip.version == 4:
            return str(ip)
    return ""


_PROXY_TUN_NET = ipaddress.ip_network("198.18.0.0/15")
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_RFC1918_192 = ipaddress.ip_network("192.168.0.0/16")
_RFC1918_10 = ipaddress.ip_network("10.0.0.0/8")
_RFC1918_172 = ipaddress.ip_network("172.16.0.0/12")


def _is_real_lan_ipv4(ip_str: str) -> bool:
    """过滤回环、链路本地、代理 TUN（198.18.0.0/15）和 Tailscale/CGNAT（100.64.0.0/10）。"""
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if ip.version != 4:
        return False
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return False
    if ip in _PROXY_TUN_NET or ip in _CGNAT_NET:
        return False
    return True


def _lan_priority(ip_str: str) -> int:
    ip = ipaddress.ip_address(ip_str)
    if ip in _RFC1918_192:
        return 0
    if ip in _RFC1918_10:
        return 1
    if ip in _RFC1918_172:
        return 2
    return 3


def _pick_lan_ip(default_ip: str, host_ips: list[str]) -> str:
    if default_ip and _is_real_lan_ipv4(default_ip):
        return default_ip
    candidates = [ip for ip in host_ips if _is_real_lan_ipv4(ip)]
    if candidates:
        candidates.sort(key=_lan_priority)
        return candidates[0]
    if default_ip and not default_ip.startswith("127."):
        return default_ip
    for ip in host_ips:
        if ip and not ip.startswith("127."):
            return ip
    return ""


def lan_ip() -> str:
    """默认路由的局域网地址；遇到代理 TUN 虚拟网卡时从本机网卡挑真实局域网 IP。"""
    default_ip = ""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            default_ip = sock.getsockname()[0]
        finally:
            sock.close()
    except OSError:
        pass
    if default_ip and _is_real_lan_ipv4(default_ip):
        return default_ip

    host_ips: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and ip not in host_ips:
                host_ips.append(ip)
    except OSError:
        pass
    return _pick_lan_ip(default_ip, host_ips)


# `tailscale serve status` 有点慢；面板每次打开都调一次没必要，缓存 10 秒
_serve_cache = {"at": 0.0, "url": ""}


def tailscale_serve_url() -> str:
    """Tailscale Serve 的 HTTPS 根地址（没配就是空串）。

    有了它，Chrome 才认为站点是安全上下文，才给「安装到桌面」。
    """
    now = time.monotonic()
    if now - _serve_cache["at"] < 10.0:
        return _serve_cache["url"]
    exe = _tailscale_exe()
    url = ""
    if exe:
        for line in _run([exe, "serve", "status"]).splitlines():
            line = line.strip()
            if line.startswith("https://"):
                url = line.split()[0].rstrip("/")
                break
    _serve_cache["at"] = now
    _serve_cache["url"] = url
    return url


class RemoteAccess:
    """一个可随时开/关的额外 HTTP 监听，复用主服务的 Handler / Bridge。"""

    def __init__(self, port: int = DEFAULT_PORT) -> None:
        self.preferred_port = int(port)
        self.port = int(port)
        self.server = None
        self.thread = None
        self.error = ""
        self._lock = threading.Lock()
        self._advert_stop: threading.Event | None = None
        self._advert_thread: threading.Thread | None = None

    def _advert_loop(self, stop: threading.Event) -> None:
        """每 3 秒往局域网广播一次自己的地址；手机端收到就能直接连，不用手输。"""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            while not stop.is_set():
                payload = _lan_advert_payload(self.port)
                if payload:
                    targets = ["255.255.255.255"]
                    lan = lan_ip()
                    if lan.count(".") == 3:
                        targets.append(lan.rsplit(".", 1)[0] + ".255")
                    for target in targets:
                        try:
                            sock.sendto(payload, (target, LAN_ADVERT_PORT))
                        except OSError:
                            pass
                stop.wait(LAN_ADVERT_INTERVAL)
        finally:
            sock.close()

    def _start_advert(self) -> None:
        if self._advert_thread is not None:
            return
        stop = threading.Event()
        self._advert_stop = stop
        self._advert_thread = threading.Thread(
            target=self._advert_loop, args=(stop,), name="lan-advert", daemon=True
        )
        self._advert_thread.start()

    def _stop_advert(self) -> None:
        if self._advert_stop is not None:
            self._advert_stop.set()
        self._advert_stop = None
        self._advert_thread = None

    def start(self, handler_cls) -> bool:
        with self._lock:
            if self.server is not None:
                return True
            last_error: Exception | None = None
            for port in range(self.preferred_port, self.preferred_port + PORT_TRIES):
                try:
                    server = ThreadingHTTPServer(("0.0.0.0", port), handler_cls)
                except OSError as exc:
                    last_error = exc
                    continue
                server.daemon_threads = True
                self.server = server
                self.port = port
                self.error = ""
                self.thread = threading.Thread(
                    target=server.serve_forever,
                    name="remote-http",
                    daemon=True,
                )
                self.thread.start()
                self._start_advert()
                logger.info("远程访问已开启：0.0.0.0:%s（局域网广播 udp/%s）", port, LAN_ADVERT_PORT)
                return True
            self.error = f"端口被占用：{last_error}"
            logger.warning("远程访问没起来：%s", self.error)
            return False

    def stop(self) -> None:
        with self._lock:
            self._stop_advert()
            server = self.server
            thread = self.thread
            self.server = None
            self.thread = None
            if server is None:
                return
            try:
                server.shutdown()
            except Exception:  # noqa: BLE001 - 关监听失败也不该拖垮退出
                logger.warning("关闭远程监听失败", exc_info=True)
            try:
                server.server_close()
            except Exception:  # noqa: BLE001
                pass
            if thread is not None and thread.is_alive():
                thread.join(timeout=2)
            logger.info("远程访问已关闭")

    def running(self) -> bool:
        return self.server is not None

    def status(self) -> dict:
        tailscale = tailscale_ip()
        lan = lan_ip()
        serve_url = tailscale_serve_url()
        token = auth.token()
        urls: list[dict] = []
        if serve_url:
            urls.append(
                {
                    "label": "HTTPS（可安装）",
                    "url": f"{serve_url}/?t={token}",
                }
            )
        if tailscale:
            urls.append(
                {
                    "label": "Tailscale",
                    "url": f"http://{tailscale}:{self.port}/?t={token}",
                }
            )
        if lan and lan != tailscale:
            urls.append(
                {
                    "label": "局域网",
                    "url": f"http://{lan}:{self.port}/?t={token}",
                }
            )
        return {
            "running": self.running(),
            "port": self.port,
            "urls": urls,
            "tailscale": {
                "installed": bool(_tailscale_exe()),
                "ip": tailscale,
                "serve_url": serve_url,
            },
            "lan_ip": lan,
            "error": self.error,
        }
