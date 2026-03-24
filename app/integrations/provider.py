import secrets
import time
import uuid
from dataclasses import dataclass

from app.integrations.remnawave import RemnawaveAPIError, RemnawaveClient
from app.integrations.xui import construct_vless_link, get_api_client, get_server_conf
from app.models import AccessBundle, Location, ProviderAccount, Subscription, User
from app.repositories import list_bundle_locations
from app.settings import get_settings


@dataclass
class ProviderUsage:
    used_bytes: int = 0
    total_bytes: int = 0
    expiry_timestamp: int = 0
    is_active: bool = True


class XuiGateway:
    backend = "xui"

    def _pick_server_key(self, user: User, subscription: Subscription) -> str:
        meta = subscription.metadata_json or {}
        return meta.get("server_key") or user.selected_server_key or get_settings().default_server_key

    def _ensure_payload_defaults(self, account: ProviderAccount, user: User, subscription: Subscription) -> dict:
        payload = dict(account.payload or {})
        if not payload.get("key_uuid"):
            payload["key_uuid"] = str(uuid.uuid4())
        if not payload.get("email"):
            username = (user.username or f"user{user.telegram_id}").replace(" ", "_")
            payload["email"] = f"{username}{int(time.time())}-{secrets.token_hex(2)}"
        payload.setdefault("server_key", self._pick_server_key(user, subscription))
        return payload

    def ensure_user(
        self,
        *,
        user: User,
        account: ProviderAccount,
        subscription: Subscription,
        bundle: AccessBundle,
        expires_at_ts: int,
    ) -> ProviderAccount:
        payload = self._ensure_payload_defaults(account, user, subscription)
        server_key = payload["server_key"]
        conf = get_server_conf(server_key)
        inbound_id = int(conf.get("inbound_id") or 1)
        client = get_api_client(server_key)
        if not payload.get("provisioned"):
            response = client.add_client(inbound_id, payload["email"], payload["key_uuid"], expires_at_ts * 1000, total_gb=0)
            if not response or response.status_code != 200:
                raise RuntimeError("3x-ui add_client failed")
            payload["provisioned"] = True
        account.provider_user_id = payload["key_uuid"]
        account.provider_username = payload["email"]
        account.status = "active"
        account.internal_squad = "trial" if bundle.is_trial else "paid"
        account.external_squad = "antiblock-ru" if "antiblock" in (bundle.code or "") else None
        account.payload = payload
        account.subscription_url = self.get_subscription_url(account)
        return account

    def set_expiry(self, *, account: ProviderAccount, expires_at_ts: int) -> ProviderAccount:
        payload = dict(account.payload or {})
        server_key = payload.get("server_key") or get_settings().default_server_key
        conf = get_server_conf(server_key)
        inbound_id = int(conf.get("inbound_id") or 1)
        client = get_api_client(server_key)
        response = client.update_client(
            inbound_id,
            payload["key_uuid"],
            payload["email"],
            expires_at_ts * 1000,
            0,
            enable=True,
        )
        if not response or response.status_code != 200:
            raise RuntimeError("3x-ui update_client failed")
        payload["expiry_timestamp"] = expires_at_ts
        account.payload = payload
        account.status = "active"
        account.subscription_url = self.get_subscription_url(account)
        return account

    def assign_access_bundle(self, *, account: ProviderAccount, bundle: AccessBundle) -> ProviderAccount:
        payload = dict(account.payload or {})
        payload["bundle_code"] = bundle.code
        payload["device_limit"] = bundle.device_limit
        account.payload = payload
        return account

    def list_visible_locations(self, *, session, bundle_code: str | None = None) -> list[Location]:
        if bundle_code:
            return list_bundle_locations(session, bundle_code)
        return []

    def get_subscription_url(self, account: ProviderAccount) -> str | None:
        payload = dict(account.payload or {})
        server_key = payload.get("server_key")
        key_uuid = payload.get("key_uuid")
        email = payload.get("email")
        if not server_key or not key_uuid or not email:
            return account.subscription_url
        conf = get_server_conf(server_key)
        inbound_id = int(conf.get("inbound_id") or 1)
        client = get_api_client(server_key)
        response = client.get_inbound(inbound_id)
        if not response or response.status_code != 200:
            return account.subscription_url
        inbound_data = response.json().get("obj") or {}
        return construct_vless_link(key_uuid, email, inbound_data, conf)

    def suspend_user(self, *, account: ProviderAccount) -> ProviderAccount:
        payload = dict(account.payload or {})
        server_key = payload.get("server_key") or get_settings().default_server_key
        conf = get_server_conf(server_key)
        inbound_id = int(conf.get("inbound_id") or 1)
        client = get_api_client(server_key)
        expiry_ts = int(payload.get("expiry_timestamp") or 0)
        response = client.update_client(inbound_id, payload["key_uuid"], payload["email"], expiry_ts * 1000, 0, enable=False)
        if not response or response.status_code != 200:
            raise RuntimeError("3x-ui disable failed")
        account.status = "disabled"
        payload["enabled"] = False
        account.payload = payload
        return account

    def resume_user(self, *, account: ProviderAccount) -> ProviderAccount:
        payload = dict(account.payload or {})
        server_key = payload.get("server_key") or get_settings().default_server_key
        conf = get_server_conf(server_key)
        inbound_id = int(conf.get("inbound_id") or 1)
        client = get_api_client(server_key)
        expiry_ts = int(payload.get("expiry_timestamp") or 0)
        response = client.update_client(inbound_id, payload["key_uuid"], payload["email"], expiry_ts * 1000, 0, enable=True)
        if not response or response.status_code != 200:
            raise RuntimeError("3x-ui resume failed")
        account.status = "active"
        payload["enabled"] = True
        account.payload = payload
        return account

    def delete_user(self, *, account: ProviderAccount) -> None:
        payload = dict(account.payload or {})
        server_key = payload.get("server_key") or get_settings().default_server_key
        conf = get_server_conf(server_key)
        inbound_id = int(conf.get("inbound_id") or 1)
        client = get_api_client(server_key)
        if payload.get("key_uuid"):
            client.delete_client(inbound_id, payload["key_uuid"])
        account.status = "deleted"

    def sync_usage(self, *, account: ProviderAccount) -> ProviderUsage:
        payload = dict(account.payload or {})
        server_key = payload.get("server_key") or get_settings().default_server_key
        client = get_api_client(server_key)
        response = client.get_client_traffics(payload.get("email", ""))
        if not response or response.status_code != 200:
            return ProviderUsage(expiry_timestamp=int(payload.get("expiry_timestamp") or 0), is_active=account.status == "active")
        stats = response.json().get("obj") or {}
        return ProviderUsage(
            used_bytes=int(stats.get("up", 0)) + int(stats.get("down", 0)),
            total_bytes=int(stats.get("total", 0)),
            expiry_timestamp=int(int(stats.get("expiryTime") or 0) / 1000) if stats.get("expiryTime") else int(payload.get("expiry_timestamp") or 0),
            is_active=bool(stats.get("enable", True)),
        )


class RemnawaveGateway:
    backend = "remnawave"

    def __init__(self) -> None:
        self.client = RemnawaveClient()

    @staticmethod
    def _provider_username(user: User, account: ProviderAccount) -> str:
        if account.provider_username:
            return account.provider_username
        if user.username:
            return user.username
        return f"tg-{user.telegram_id}"

    def ensure_user(
        self,
        *,
        user: User,
        account: ProviderAccount,
        subscription: Subscription,
        bundle: AccessBundle,
        expires_at_ts: int,
    ) -> ProviderAccount:
        settings = get_settings()
        username = self._provider_username(user, account)
        external_squad = settings.remnawave_external_squad_antiblock if "antiblock" in bundle.code else None
        payload = self.client.build_user_payload(
            username=username,
            expires_at_ts=expires_at_ts,
            device_limit=subscription.device_limit,
            internal_squad=settings.remnawave_internal_squad_trial if bundle.is_trial else settings.remnawave_internal_squad_paid,
            external_squad=external_squad,
            bundle_code=bundle.code,
        )
        if account.provider_user_id:
            result = self.client.update_user(account.provider_user_id, payload)
        else:
            existing = self.client.find_user_by_username(username)
            if existing:
                normalized = self.client.normalize_user_payload(existing)
                account.provider_user_id = normalized["provider_user_id"] or account.provider_user_id
            result = self.client.update_user(account.provider_user_id, payload) if account.provider_user_id else self.client.create_user(payload)
        normalized = self.client.normalize_user_payload(result)
        account.provider_user_id = normalized["provider_user_id"] or account.provider_user_id
        account.provider_username = normalized["provider_username"] or username
        account.subscription_url = normalized["subscription_url"] or account.subscription_url
        account.internal_squad = payload["internalSquadName"]
        account.external_squad = external_squad
        account.status = "active"
        account.last_synced_at_ts = int(time.time())
        merged_payload = dict(account.payload or {})
        merged_payload.update({"bundle_code": bundle.code, "device_limit": subscription.device_limit, "raw": normalized["raw"]})
        account.payload = merged_payload
        return account

    def set_expiry(self, *, account: ProviderAccount, expires_at_ts: int) -> ProviderAccount:
        if not account.provider_user_id:
            raise RemnawaveAPIError("Provider user is missing")
        result = self.client.update_user(account.provider_user_id, {"expireAt": expires_at_ts * 1000})
        account.last_synced_at_ts = int(time.time())
        raw = dict(account.payload or {})
        raw["raw"] = result
        account.payload = raw
        account.status = "active"
        return account

    def assign_access_bundle(self, *, account: ProviderAccount, bundle: AccessBundle) -> ProviderAccount:
        if not account.provider_user_id:
            raise RemnawaveAPIError("Provider user is missing")
        settings = get_settings()
        external_squad = settings.remnawave_external_squad_antiblock if "antiblock" in bundle.code else None
        result = self.client.update_user(
            account.provider_user_id,
            {
                "internalSquadName": settings.remnawave_internal_squad_trial if bundle.is_trial else settings.remnawave_internal_squad_paid,
                "externalSquadNames": [external_squad] if external_squad else [],
                "deviceLimit": bundle.device_limit,
            },
        )
        account.internal_squad = settings.remnawave_internal_squad_trial if bundle.is_trial else settings.remnawave_internal_squad_paid
        account.external_squad = external_squad
        account.last_synced_at_ts = int(time.time())
        raw = dict(account.payload or {})
        raw["bundle_code"] = bundle.code
        raw["raw"] = result
        account.payload = raw
        subscription_url = self.client.extract_subscription_url(result)
        if subscription_url:
            account.subscription_url = subscription_url
        return account

    def list_visible_locations(self, *, session, bundle_code: str | None = None) -> list[Location]:
        if bundle_code:
            return list_bundle_locations(session, bundle_code)
        return []

    def get_subscription_url(self, account: ProviderAccount) -> str | None:
        if account.subscription_url:
            return account.subscription_url
        raw = dict(account.payload or {}).get("raw") or {}
        return self.client.extract_subscription_url(raw)

    def suspend_user(self, *, account: ProviderAccount) -> ProviderAccount:
        if not account.provider_user_id:
            raise RemnawaveAPIError("Provider user is missing")
        result = self.client.update_user(account.provider_user_id, {"status": "disabled", "enabled": False})
        raw = dict(account.payload or {})
        raw["raw"] = result
        account.payload = raw
        account.status = "disabled"
        account.last_synced_at_ts = int(time.time())
        return account

    def resume_user(self, *, account: ProviderAccount) -> ProviderAccount:
        if not account.provider_user_id:
            raise RemnawaveAPIError("Provider user is missing")
        result = self.client.update_user(account.provider_user_id, {"status": "active", "enabled": True})
        raw = dict(account.payload or {})
        raw["raw"] = result
        account.payload = raw
        account.status = "active"
        account.last_synced_at_ts = int(time.time())
        return account

    def delete_user(self, *, account: ProviderAccount) -> None:
        if account.provider_user_id:
            self.client.delete_user(account.provider_user_id)
        account.status = "deleted"
        account.last_synced_at_ts = int(time.time())

    def sync_usage(self, *, account: ProviderAccount) -> ProviderUsage:
        if not account.provider_user_id:
            return ProviderUsage(is_active=False)
        result = self.client.get_user(account.provider_user_id)
        raw = dict(account.payload or {})
        raw["raw"] = result
        account.payload = raw
        account.subscription_url = self.client.extract_subscription_url(result) or account.subscription_url
        account.last_synced_at_ts = int(time.time())
        return ProviderUsage(
            used_bytes=int(result.get("usedTrafficBytes") or result.get("used_traffic_bytes") or 0),
            total_bytes=int(result.get("trafficLimitBytes") or result.get("traffic_limit_bytes") or 0),
            expiry_timestamp=int(int(result.get("expireAt") or result.get("expire_at") or 0) / 1000) if (result.get("expireAt") or result.get("expire_at")) else 0,
            is_active=bool(result.get("enabled", True)),
        )


def get_provider_gateway(provider_backend: str | None = None):
    backend = provider_backend or get_settings().provider_backend
    if backend == "xui":
        return XuiGateway()
    if backend == "remnawave":
        return RemnawaveGateway()
    raise ValueError(f"Unsupported provider backend: {backend}")
