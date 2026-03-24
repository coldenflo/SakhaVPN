import json
import logging
import threading
import time
from typing import Optional
from urllib.parse import quote

import requests

from app.settings import get_settings

logger = logging.getLogger(__name__)

_api_clients: dict[str, "XUIAPIClient"] = {}
_panel_semaphores: dict[str, threading.BoundedSemaphore] = {}


class XUIAPIClient:
    def __init__(self, base_url, base_path, username, password, verify_ssl=True, request_semaphore=None):
        self.base_url = f"{base_url.rstrip('/')}{base_path}"
        self.username = username
        self.password = password
        self.session = requests.Session()
        self.session.headers.update({"Accept-Encoding": "identity"})
        self.session.verify = verify_ssl
        self.logged_in = False
        self._request_semaphore = request_semaphore
        self.login()

    def login(self) -> bool:
        if self.logged_in and self.session.cookies:
            return True
        login_url = f"{self.base_url}/login"
        credentials = {"username": self.username, "password": self.password}
        for attempt in range(3):
            try:
                response = self.session.post(login_url, data=credentials, timeout=30)
                if response.status_code == 200:
                    self.logged_in = True
                    return True
            except requests.RequestException as exc:
                logger.error("3x-ui login failed: %s", exc)
            time.sleep(2 if attempt < 2 else 0)
        self.logged_in = False
        return False

    def _make_request(self, method, endpoint, **kwargs):
        if not self.logged_in and not self.login():
            return None
        url = f"{self.base_url}/panel/api{endpoint}"
        headers = kwargs.pop("headers", {}) or {}
        headers.setdefault("Accept-Encoding", "identity")
        sem = self._request_semaphore
        try:
            if sem is None:
                response = self.session.request(method, url, timeout=30, headers=headers, **kwargs)
            else:
                with sem:
                    response = self.session.request(method, url, timeout=30, headers=headers, **kwargs)
        except requests.RequestException as exc:
            logger.error("3x-ui request failed: %s", exc)
            return None

        if (response.text and "Login Page" in response.text) or response.status_code in (401, 403):
            self.logged_in = False
            if self.login():
                try:
                    response = self.session.request(method, url, timeout=30, headers=headers, **kwargs)
                except requests.RequestException as exc:
                    logger.error("3x-ui retry failed: %s", exc)
                    return None
        return response

    def add_client(self, inbound_id: int, email: str, client_uuid: str, expiry_time_ms: int, total_gb: int):
        endpoint = "/inbounds/addClient"
        total_bytes = total_gb * 1024 ** 3 if total_gb > 0 else 0
        client_settings = {
            "clients": [{
                "id": client_uuid,
                "email": email,
                "enable": True,
                "totalGB": total_bytes,
                "expiryTime": expiry_time_ms,
                "limitIp": 1,
                "flow": "xtls-rprx-vision",
            }]
        }
        payload = {"id": inbound_id, "settings": json.dumps(client_settings)}
        return self._make_request("POST", endpoint, json=payload)

    def update_client(self, inbound_id: int, client_uuid: str, email: str, expiry_time_ms: int, total_gb: int, enable: bool = True):
        endpoint = f"/inbounds/updateClient/{quote(client_uuid)}"
        total_bytes = total_gb * 1024 ** 3 if total_gb > 0 else 0
        client_settings = {
            "clients": [{
                "id": client_uuid,
                "email": email,
                "enable": enable,
                "totalGB": total_bytes,
                "expiryTime": expiry_time_ms,
                "limitIp": 1,
                "flow": "xtls-rprx-vision",
            }]
        }
        payload = {"id": inbound_id, "settings": json.dumps(client_settings)}
        return self._make_request("POST", endpoint, json=payload)

    def delete_client(self, inbound_id: int, client_uuid: str):
        return self._make_request("POST", f"/inbounds/{inbound_id}/delClient/{client_uuid}")

    def get_client_traffics(self, email: str):
        return self._make_request("GET", f"/inbounds/getClientTraffics/{quote(email)}")

    def get_inbound(self, inbound_id: int):
        return self._make_request("GET", f"/inbounds/get/{inbound_id}")

    def get_inbound_clients(self, inbound_id: int) -> Optional[list]:
        response = self.get_inbound(inbound_id)
        if not response or response.status_code != 200:
            return None
        try:
            payload = response.json()
            inbound_data = payload.get("obj") or {}
            settings = json.loads(inbound_data.get("settings", "{}"))
            return settings.get("clients", [])
        except Exception:
            return None


def _normalize_base_path(base_path: str) -> str:
    if not base_path:
        return ""
    return base_path if base_path.startswith("/") else "/" + base_path


def get_server_conf(server_key: str | None) -> dict:
    settings = get_settings()
    servers = settings.servers or {}
    if not server_key:
        server_key = settings.default_server_key
    conf = servers.get(server_key)
    if conf:
        data = dict(conf)
        data["key"] = server_key
        data["base_path"] = _normalize_base_path(data.get("base_path", ""))
        return data
    return {
        "key": settings.default_server_key,
        "name": getattr(__import__("config"), "SERVER_NAME", "Server"),
        "panel_url": getattr(__import__("config"), "XUI_PANEL_URL", ""),
        "base_path": _normalize_base_path(getattr(__import__("config"), "XUI_PANEL_BASE_PATH", "")),
        "username": getattr(__import__("config"), "XUI_USERNAME", ""),
        "password": getattr(__import__("config"), "XUI_PASSWORD", ""),
        "inbound_id": int(getattr(__import__("config"), "INBOUND_ID", 1)),
        "enabled": True,
        "insecure_ssl": False,
    }


def get_api_client(server_key: str | None):
    conf = get_server_conf(server_key)
    key = conf["key"]
    if key in _api_clients:
        return _api_clients[key]
    sem = _panel_semaphores.setdefault(key, threading.BoundedSemaphore(value=3))
    client = XUIAPIClient(
        conf["panel_url"],
        conf.get("base_path", ""),
        conf.get("username", ""),
        conf.get("password", ""),
        verify_ssl=not bool(conf.get("insecure_ssl")),
        request_semaphore=sem,
    )
    _api_clients[key] = client
    return client


def construct_vless_link(client_uuid: str, client_email: str, inbound_data: dict, server_conf: dict) -> str | None:
    try:
        listen_port = inbound_data.get("port")
        panel_url = server_conf.get("panel_url")
        server_address = panel_url.split("//", 1)[1].split(":", 1)[0]
        stream_settings = json.loads(inbound_data.get("streamSettings", "{}"))
        link = f"vless://{client_uuid}@{server_address}:{listen_port}"
        params = {
            "type": stream_settings.get("network", "tcp"),
            "security": stream_settings.get("security", "none"),
            "encryption": "none",
            "flow": "xtls-rprx-vision",
        }
        if params["security"] == "reality":
            reality_settings = stream_settings.get("realitySettings", {})
            nested_settings = reality_settings.get("settings", {})
            params.update({
                "pbk": nested_settings.get("publicKey", ""),
                "fp": nested_settings.get("fingerprint", ""),
                "sni": (reality_settings.get("serverNames") or [""])[0],
                "sid": (reality_settings.get("shortIds") or [""])[0],
                "spx": nested_settings.get("spiderX", ""),
            })
        query_string = "&".join(f"{k}={quote(str(v), safe='')}" for k, v in params.items() if v)
        return f"{link}?{query_string}#{quote(client_email)}"
    except Exception:
        return None

