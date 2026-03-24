import time
from typing import Any

import httpx

from app.settings import get_settings


class RemnawaveAPIError(RuntimeError):
    pass


class RemnawaveClient:
    def __init__(self) -> None:
        settings = get_settings()
        self.base_url = settings.remnawave_base_url.rstrip("/")
        self.timeout = settings.remnawave_timeout_seconds
        self.verify = settings.remnawave_verify_ssl
        self.headers = {
            "Authorization": f"Bearer {settings.remnawave_token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if settings.remnawave_caddy_token:
            self.headers["Caddy-Token"] = settings.remnawave_caddy_token

    def _request(self, method: str, path: str, *, expected: set[int] | None = None, json: dict | None = None, params: dict | None = None) -> dict:
        if not self.base_url or not get_settings().remnawave_token:
            raise RemnawaveAPIError("Remnawave is not configured")
        expected = expected or {200, 201}
        url = f"{self.base_url}{path}"
        try:
            with httpx.Client(timeout=self.timeout, verify=self.verify, headers=self.headers) as client:
                response = client.request(method, url, json=json, params=params)
        except httpx.HTTPError as exc:
            raise RemnawaveAPIError(f"Remnawave request failed: {exc}") from exc
        if response.status_code not in expected:
            raise RemnawaveAPIError(f"Remnawave returned {response.status_code}: {response.text[:300]}")
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise RemnawaveAPIError("Remnawave returned invalid JSON") from exc

    @staticmethod
    def _unwrap(payload: dict) -> dict:
        if not isinstance(payload, dict):
            return {}
        if isinstance(payload.get("data"), dict):
            return payload["data"]
        if isinstance(payload.get("obj"), dict):
            return payload["obj"]
        return payload

    @staticmethod
    def _unwrap_list(payload: dict) -> list[dict]:
        if not isinstance(payload, dict):
            return []
        data = payload.get("data")
        if isinstance(data, list):
            return data
        data = payload.get("items")
        if isinstance(data, list):
            return data
        data = payload.get("hosts")
        if isinstance(data, list):
            return data
        data = payload.get("users")
        if isinstance(data, list):
            return data
        return []

    def list_users(self) -> list[dict]:
        return self._unwrap_list(self._request("GET", "/api/users"))

    def get_user(self, provider_user_id: str) -> dict:
        return self._unwrap(self._request("GET", f"/api/users/{provider_user_id}"))

    def create_user(self, payload: dict) -> dict:
        data = self._request("POST", "/api/users", expected={200, 201}, json=payload)
        return self._unwrap(data)

    def update_user(self, provider_user_id: str, payload: dict) -> dict:
        data = self._request("PATCH", f"/api/users/{provider_user_id}", expected={200, 201}, json=payload)
        return self._unwrap(data)

    def delete_user(self, provider_user_id: str) -> dict:
        return self._request("DELETE", f"/api/users/{provider_user_id}", expected={200, 204})

    def list_hosts(self) -> list[dict]:
        return self._unwrap_list(self._request("GET", "/api/hosts"))

    def find_user_by_username(self, username: str) -> dict | None:
        username = (username or "").strip().lower()
        if not username:
            return None
        for item in self.list_users():
            candidate = str(item.get("username") or item.get("email") or "").strip().lower()
            if candidate == username:
                return item
        return None

    def build_user_payload(
        self,
        *,
        username: str,
        expires_at_ts: int,
        device_limit: int,
        internal_squad: str,
        external_squad: str | None,
        bundle_code: str,
    ) -> dict:
        return {
            "username": username,
            "expireAt": expires_at_ts * 1000,
            "trafficLimitBytes": 0,
            "activeInternalSquad": internal_squad,
            "internalSquadName": internal_squad,
            "externalSquadNames": [external_squad] if external_squad else [],
            "deviceLimit": device_limit,
            "note": f"SakhaVPN bundle={bundle_code} synced_at={int(time.time())}",
        }

    @staticmethod
    def extract_subscription_url(payload: dict) -> str | None:
        for key in ("subscriptionUrl", "subscription_url", "link", "url"):
            value = payload.get(key)
            if value:
                return value
        obj = payload.get("subscription") or {}
        if isinstance(obj, dict):
            for key in ("url", "subscriptionUrl", "subscription_url"):
                value = obj.get(key)
                if value:
                    return value
        return None

    @staticmethod
    def normalize_user_payload(payload: dict) -> dict[str, Any]:
        return {
            "provider_user_id": str(payload.get("uuid") or payload.get("id") or payload.get("_id") or ""),
            "provider_username": payload.get("username") or payload.get("email"),
            "subscription_url": RemnawaveClient.extract_subscription_url(payload),
            "raw": payload,
        }
