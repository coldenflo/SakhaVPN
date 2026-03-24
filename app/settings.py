import json
import os
from dataclasses import dataclass, field
from functools import lru_cache

try:
    import config as legacy_config
except Exception:
    legacy_config = None


def _legacy(name: str, default=None):
    if legacy_config is None:
        return default
    return getattr(legacy_config, name, default)


def _env(name: str, default=None):
    value = os.getenv(name)
    return default if value is None else value


def _int_env(name: str, default: int) -> int:
    try:
        return int(_env(name, default))
    except (TypeError, ValueError):
        return default


def _bool_env(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _json_env(name: str, default):
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def _list_env(name: str, default: list[int]) -> list[int]:
    raw = os.getenv(name)
    if not raw:
        return default
    out = []
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            out.append(int(item))
        except ValueError:
            continue
    return out or default


def _default_route_profiles() -> list[dict]:
    return [
        {
            "code": "standard-direct",
            "name": "Standard Direct",
            "entry_country": None,
            "egress_country": None,
            "routing_mode": "direct",
            "is_antiblock": False,
        },
        {
            "code": "ru-entry-eu-exit",
            "name": "RU Entry -> EU Exit",
            "entry_country": "RU",
            "egress_country": "EU",
            "routing_mode": "chained",
            "is_antiblock": True,
        },
    ]


def _default_location_catalog() -> list[dict]:
    return [
        {
            "key": "finland",
            "name": "Finland",
            "country_code": "FI",
            "route_profile_code": "standard-direct",
            "is_active": True,
            "is_trial_enabled": True,
            "is_antiblock": False,
            "sort_order": 10,
        },
        {
            "key": "germany",
            "name": "Germany",
            "country_code": "DE",
            "route_profile_code": "standard-direct",
            "is_active": True,
            "is_trial_enabled": True,
            "is_antiblock": False,
            "sort_order": 20,
        },
        {
            "key": "netherlands",
            "name": "Netherlands",
            "country_code": "NL",
            "route_profile_code": "standard-direct",
            "is_active": True,
            "is_trial_enabled": True,
            "is_antiblock": False,
            "sort_order": 30,
        },
        {
            "key": "antiblock-finland",
            "name": "AntiBlock Finland",
            "country_code": "FI",
            "route_profile_code": "ru-entry-eu-exit",
            "is_active": True,
            "is_trial_enabled": False,
            "is_antiblock": True,
            "sort_order": 110,
        },
        {
            "key": "antiblock-germany",
            "name": "AntiBlock Germany",
            "country_code": "DE",
            "route_profile_code": "ru-entry-eu-exit",
            "is_active": True,
            "is_trial_enabled": False,
            "is_antiblock": True,
            "sort_order": 120,
        },
    ]


def _default_access_bundles() -> list[dict]:
    return [
        {
            "code": "standard-global",
            "name": "Standard Global",
            "description": "Paid bundle with all standard and anti-block locations.",
            "is_trial": False,
            "device_limit": 5,
            "location_keys": [
                "finland",
                "germany",
                "netherlands",
                "antiblock-finland",
                "antiblock-germany",
            ],
        },
        {
            "code": "trial-lite",
            "name": "Trial Lite",
            "description": "Trial bundle with a limited set of standard locations.",
            "is_trial": True,
            "device_limit": 1,
            "location_keys": ["finland", "germany"],
        },
    ]


def _default_remnawave_host_map() -> list[dict]:
    return [
        {
            "location_key": "finland",
            "provider_host_id": "finland",
            "host_key": "finland",
            "config_profile_key": "direct-eu",
            "visible": True,
            "hidden": False,
            "remark": "Finland",
        },
        {
            "location_key": "germany",
            "provider_host_id": "germany",
            "host_key": "germany",
            "config_profile_key": "direct-eu",
            "visible": True,
            "hidden": False,
            "remark": "Germany",
        },
        {
            "location_key": "netherlands",
            "provider_host_id": "netherlands",
            "host_key": "netherlands",
            "config_profile_key": "direct-eu",
            "visible": True,
            "hidden": False,
            "remark": "Netherlands",
        },
        {
            "location_key": "antiblock-finland",
            "provider_host_id": "antiblock-finland",
            "host_key": "antiblock-finland",
            "config_profile_key": "entry-ru-antiblock",
            "visible": True,
            "hidden": False,
            "remark": "AntiBlock Finland",
        },
        {
            "location_key": "antiblock-germany",
            "provider_host_id": "antiblock-germany",
            "host_key": "antiblock-germany",
            "config_profile_key": "entry-ru-antiblock",
            "visible": True,
            "hidden": False,
            "remark": "AntiBlock Germany",
        },
    ]


@dataclass
class Settings:
    environment: str = field(default_factory=lambda: _env("APP_ENV", "development"))
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", "sqlite:///./sakha.db"))
    redis_url: str = field(default_factory=lambda: _env("REDIS_URL", "redis://redis:6379/0"))
    api_host: str = field(default_factory=lambda: _env("BACKEND_HOST", _legacy("BACKEND_HOST", "0.0.0.0")))
    api_port: int = field(default_factory=lambda: _int_env("BACKEND_PORT", int(_legacy("BACKEND_PORT", 8000))))
    api_token: str = field(default_factory=lambda: _env("BACKEND_API_TOKEN", _legacy("BACKEND_API_TOKEN", "")))
    telegram_bot_token: str = field(default_factory=lambda: _env("TELEGRAM_BOT_TOKEN", _legacy("TELEGRAM_BOT_TOKEN", "")))
    admin_telegram_ids: list[int] = field(default_factory=lambda: _list_env("ADMIN_TELEGRAM_IDS", list(_legacy("ADMIN_TELEGRAM_IDS", []) or [])))
    admin_telegram_usernames: list[str] = field(default_factory=lambda: _json_env("ADMIN_TELEGRAM_USERNAMES", list(_legacy("ADMIN_TELEGRAM_USERNAMES", []) or [])))
    monthly_report_tz: str = field(default_factory=lambda: _env("MONTHLY_ADMIN_REPORT_TZ", _legacy("MONTHLY_ADMIN_REPORT_TZ", "Asia/Shanghai")))
    referral_bonus_days: int = field(default_factory=lambda: _int_env("REFERRAL_BONUS_DAYS", int(_legacy("REFERRAL_BONUS_DAYS", 7))))
    test_period_duration_days: int = field(default_factory=lambda: _int_env("TEST_PERIOD_DURATION_DAYS", int(_legacy("TEST_PERIOD_DURATION_DAYS", 3))))
    test_period_data_limit_gb: int = field(default_factory=lambda: _int_env("TEST_PERIOD_DATA_LIMIT_GB", int(_legacy("TEST_PERIOD_DATA_LIMIT_GB", 10))))
    renewal_notice_days: list[int] = field(default_factory=lambda: _json_env("RENEWAL_NOTICE_DAYS", list(_legacy("RENEWAL_NOTICE_DAYS", [7, 3, 1]))))
    expired_check_interval_seconds: int = field(default_factory=lambda: _int_env("EXPIRED_CHECK_INTERVAL_SECONDS", int(_legacy("EXPIRED_CHECK_INTERVAL_SECONDS", 3600))))
    yookassa_shop_id: str = field(default_factory=lambda: _env("YOOKASSA_SHOP_ID", ""))
    yookassa_secret_key: str = field(default_factory=lambda: _env("YOOKASSA_SECRET_KEY", ""))
    yookassa_return_url: str = field(default_factory=lambda: _env("YOOKASSA_RETURN_URL", "https://t.me"))
    clients_db_file: str = field(default_factory=lambda: _env("CLIENTS_DB_FILE", _legacy("CLIENTS_DB_FILE", "clients_db.json")))
    pending_payments_file: str = field(default_factory=lambda: _env("PENDING_PAYMENTS_FILE", _legacy("PENDING_PAYMENTS_FILE", "pending_payments.json")))
    referrals_db_file: str = field(default_factory=lambda: _env("REFERRALS_DB_FILE", _legacy("REFERRALS_DB_FILE", "referrals_db.json")))
    user_db_file: str = field(default_factory=lambda: _env("USER_DB_FILE", "user_db.json"))
    accounting_ledger_file: str = field(default_factory=lambda: _env("ACCOUNTING_LEDGER_FILE", _legacy("ACCOUNTING_LEDGER_FILE", "accounting_ledger.jsonl")))
    accounting_reports_dir: str = field(default_factory=lambda: _env("ACCOUNTING_REPORTS_DIR", _legacy("ACCOUNTING_REPORTS_DIR", "reports")))
    default_server_key: str = field(default_factory=lambda: _env("DEFAULT_SERVER_KEY", _legacy("DEFAULT_SERVER_KEY", "us1")))
    servers: dict = field(default_factory=lambda: _json_env("SERVERS", dict(_legacy("SERVERS", {}) or {})))
    provider_backend: str = field(default_factory=lambda: _env("PROVIDER_BACKEND", "remnawave"))
    trial_bundle_code: str = field(default_factory=lambda: _env("TRIAL_BUNDLE_CODE", "trial-lite"))
    paid_bundle_code: str = field(default_factory=lambda: _env("PAID_BUNDLE_CODE", "standard-global"))
    trial_device_limit: int = field(default_factory=lambda: _int_env("TRIAL_DEVICE_LIMIT", 1))
    paid_device_limit: int = field(default_factory=lambda: _int_env("PAID_DEVICE_LIMIT", 5))
    remnawave_base_url: str = field(default_factory=lambda: _env("REMNAWAVE_BASE_URL", ""))
    remnawave_token: str = field(default_factory=lambda: _env("REMNAWAVE_TOKEN", ""))
    remnawave_caddy_token: str = field(default_factory=lambda: _env("REMNAWAVE_CADDY_TOKEN", ""))
    remnawave_verify_ssl: bool = field(default_factory=lambda: _bool_env("REMNAWAVE_VERIFY_SSL", True))
    remnawave_timeout_seconds: int = field(default_factory=lambda: _int_env("REMNAWAVE_TIMEOUT_SECONDS", 30))
    remnawave_internal_squad_paid: str = field(default_factory=lambda: _env("REMNAWAVE_INTERNAL_SQUAD_PAID", "paid"))
    remnawave_internal_squad_trial: str = field(default_factory=lambda: _env("REMNAWAVE_INTERNAL_SQUAD_TRIAL", "trial"))
    remnawave_external_squad_antiblock: str = field(default_factory=lambda: _env("REMNAWAVE_EXTERNAL_SQUAD_ANTIBLOCK", "antiblock-ru"))
    remnawave_route_profiles: list[dict] = field(default_factory=lambda: _json_env("ROUTE_PROFILES", _default_route_profiles()))
    remnawave_location_catalog: list[dict] = field(default_factory=lambda: _json_env("LOCATION_CATALOG", _default_location_catalog()))
    remnawave_access_bundles: list[dict] = field(default_factory=lambda: _json_env("ACCESS_BUNDLES", _default_access_bundles()))
    remnawave_host_map: list[dict] = field(default_factory=lambda: _json_env("REMNAWAVE_HOST_MAP", _default_remnawave_host_map()))

    @property
    def celery_broker_url(self) -> str:
        return self.redis_url

    @property
    def celery_result_backend(self) -> str:
        return self.redis_url

    @property
    def database_enabled(self) -> bool:
        return bool(os.getenv("DATABASE_URL") or _legacy("DATABASE_URL", ""))

    @property
    def remnawave_enabled(self) -> bool:
        return self.provider_backend == "remnawave" and bool(self.remnawave_base_url and self.remnawave_token)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
