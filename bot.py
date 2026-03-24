#!/usr/bin/env python
# pylint: disable=logging-fstring-interpolation, duplicate-code, too-many-lines, invalid-name, broad-except, too-many-arguments, too-many-locals, too-many-statements
# vpn_bot_3xui.py

import logging
import warnings
import requests
from urllib3.exceptions import InsecureRequestWarning
import uuid
import time
import json
import io
import os
import asyncio
import secrets
import qrcode
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from dateutil.relativedelta import relativedelta
from typing import Union, Optional
from urllib.parse import quote

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, NetworkError, TimedOut, RetryAfter

import tarfile
import tempfile

from app import compat as db_compat
from app.catalog import PLAN_NAME, PLAN_TIER_ID, allowed_durations, format_duration_label, get_plan_option
from app.services.orders import create_order as create_payment_order
from app.services.provisioning import create_trial_subscription
from app.services.reports import build_monthly_admin_report as db_build_monthly_admin_report
from app.services.reports import save_monthly_report as db_save_monthly_report
from app.services.subscriptions import get_catalog_locations_state, get_subscription_state
from app.settings import get_settings
# --- Import Configuration ---
try:
    import config
except ImportError:
    print("FATAL ERROR: config.py not found. Please create it from config.py.example.")
    exit(1)
except Exception as e:
    print(f"FATAL ERROR importing config.py: {e}")
    exit(1)


# --- Logging Configuration ---
LOGGING_LEVEL = logging.INFO
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=LOGGING_LEVEL
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

# Silence noisy PTB warnings that are informational and not actionable for this bot's UX.
# Also silence urllib3 warnings for intentionally disabled TLS verification on some panels.
warnings.filterwarnings("ignore", category=InsecureRequestWarning)

try:
    from telegram.warnings import PTBUserWarning
    warnings.filterwarnings(
        "ignore",
        category=PTBUserWarning,
        message=r"If 'per_message=False'.*",
    )
except Exception:
    pass

# --- Conversation Handler States ---
SELECTING_TIER, SELECTING_DURATION, WAITING_PAYMENT_CONFIRMATION, CONFIRM_DELETE, SELECTING_TOP_UP, SELECTING_RENEW_DURATION = range(6)

# --- Callback Data Constants ---
CALLBACK_BUY_PREFIX = "buy"
CALLBACK_TIER_PREFIX = "tier_"
CALLBACK_DURATION_PREFIX = "duration_"
CALLBACK_TEST_PREFIX = "test_key"
CALLBACK_DELETE_PREFIX = "delete_"
CALLBACK_CONFIRM_DELETE_PREFIX = "confirm_delete_"
CALLBACK_CANCEL_DELETE = "cancel_delete"
CALLBACK_MY_KEYS = "my_keys"
CALLBACK_SHOW_KEY_PREFIX = "show_key_"
CALLBACK_INSTRUCTIONS = "instructions"
CALLBACK_ADMIN_PREFIX = "admin_"
CALLBACK_ADMIN_APPROVE = f"{CALLBACK_ADMIN_PREFIX}approve_"
CALLBACK_ADMIN_REJECT = f"{CALLBACK_ADMIN_PREFIX}reject_"

# Admin key actions (admin-only)
CALLBACK_ADMIN_KEYACT_PREFIX = "adminkey_"  # e.g. adminkey_extend30_<uuid>
CALLBACK_BACK_TO_MAIN = "back_to_main"
CALLBACK_SERVERS = "servers"
CALLBACK_SERVER_SELECT_PREFIX = "server_select_"  # legacy: set default server

# Key migration (user-initiated)
CALLBACK_MIGRATE_KEY_PREFIX = "migrate_key_"         # migrate_key_<uuid>
CALLBACK_MIGRATE_TO_PREFIX = "migrate_to_"           # migrate_to_<serverKey>_<uuid>
CALLBACK_TOP_UP_DATA = "top_up_data"
CALLBACK_TOP_UP_SELECT_PREFIX = "top_up_select_"
CALLBACK_TOP_UP_AMOUNT_PREFIX = "top_up_amount_"
CALLBACK_RENEW_PREFIX = "renew_"
CALLBACK_RENEW_DURATION_PREFIX = "renew_duration_"
CALLBACK_USAGE_PREFIX = "usage_"
CALLBACK_DELETE_ALL = "delete_all"
CALLBACK_CONFIRM_DELETE_ALL = "confirm_delete_all"
CALLBACK_CANCEL_DELETE_ALL = "cancel_delete_all"

# --- Key list UX ---
CALLBACK_KEY_SELECT_PREFIX = "key_select_"

# --- Buy flow UX ---
CALLBACK_BUY_SERVER_PREFIX = "buy_server_"

# =======================================================================================
# === Telegram send helpers (retries/backoff)
# =======================================================================================

async def safe_answer(query: Optional[CallbackQuery], text: Optional[str] = None, **kwargs):
    """Safely answers a CallbackQuery. Never raises to avoid breaking UX on flaky networks."""
    if not query:
        return
    try:
        if text is None:
            await query.answer(**kwargs)
        else:
            await query.answer(text=text, **kwargs)
    except (TimedOut, NetworkError):
        return
    except Exception as e:
        logger.warning(f"Failed to answer callback query: {e}")


async def safe_send_message(bot, *args, **kwargs):
    """Send a message with basic retries for Telegram transient failures."""
    max_attempts = 5
    delay = 1
    for attempt in range(1, max_attempts + 1):
        try:
            return await bot.send_message(*args, **kwargs)
        except RetryAfter as e:
            wait_s = int(getattr(e, "retry_after", 5))
            logger.warning(f"Telegram RetryAfter: waiting {wait_s}s")
            time.sleep(wait_s)
        except TimedOut as e:
            logger.warning(f"Telegram TimedOut (attempt {attempt}/{max_attempts}): {e}")
            time.sleep(delay)
            delay = min(delay * 2, 15)
        except NetworkError as e:
            logger.warning(f"Telegram NetworkError (attempt {attempt}/{max_attempts}): {e}")
            time.sleep(delay)
            delay = min(delay * 2, 15)


async def safe_send_photo(bot, *args, **kwargs):
    """Send a photo with basic retries for Telegram transient failures."""
    max_attempts = 5
    delay = 1
    for attempt in range(1, max_attempts + 1):
        try:
            return await bot.send_photo(*args, **kwargs)
        except RetryAfter as e:
            wait_s = int(getattr(e, "retry_after", 5))
            logger.warning(f"Telegram RetryAfter: waiting {wait_s}s")
            time.sleep(wait_s)
        except TimedOut as e:
            logger.warning(f"Telegram TimedOut (attempt {attempt}/{max_attempts}): {e}")
            time.sleep(delay)
            delay = min(delay * 2, 15)
        except NetworkError as e:
            logger.warning(f"Telegram NetworkError (attempt {attempt}/{max_attempts}): {e}")
            time.sleep(delay)
            delay = min(delay * 2, 15)


async def safe_send_document(bot, *args, **kwargs):
    """Send a document with basic retries for Telegram transient failures."""
    max_attempts = 5
    delay = 1
    for attempt in range(1, max_attempts + 1):
        try:
            return await bot.send_document(*args, **kwargs)
        except RetryAfter as e:
            wait_s = int(getattr(e, "retry_after", 5))
            logger.warning(f"Telegram RetryAfter: waiting {wait_s}s")
            time.sleep(wait_s)
        except TimedOut as e:
            logger.warning(f"Telegram TimedOut (attempt {attempt}/{max_attempts}): {e}")
            time.sleep(delay)
            delay = min(delay * 2, 15)
        except NetworkError as e:
            logger.warning(f"Telegram NetworkError (attempt {attempt}/{max_attempts}): {e}")
            time.sleep(delay)
            delay = min(delay * 2, 15)


# =======================================================================================
# === JSON Database Management (Helper Functions)
# =======================================================================================
def _load_json_db(filepath: str) -> dict:
    """Loads a JSON file and returns its content as a dictionary."""
    if not os.path.exists(filepath):
        logger.info(f"Database file {filepath} not found, creating empty file.")
        try:
            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump({}, f)
            return {}
        except OSError as e:
            logger.error(f"Error creating database file {filepath}: {e}")
            return {}
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError) as e:
        logger.error(f"Error loading or parsing database file {filepath}: {e}")
        return {}

def _save_json_db(filepath: str, data: dict):
    """Saves a dictionary to a JSON file atomically."""
    try:
        temp_filepath = f"{filepath}.tmp_{uuid.uuid4().hex}"
        with open(temp_filepath, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
        os.replace(temp_filepath, filepath)
    except (OSError, TypeError) as e:
        logger.error(f"Error saving database file {filepath}: {e}")

def load_clients_db() -> dict:
    if db_compat.is_database_enabled():
        return db_compat.load_clients_db()
    return _load_json_db(config.CLIENTS_DB_FILE)
def save_clients_db(data: dict):
    if db_compat.is_database_enabled():
        db_compat.save_clients_db(data)
        return
    _save_json_db(config.CLIENTS_DB_FILE, data)
def load_pending_payments() -> dict:
    if db_compat.is_database_enabled():
        return db_compat.load_pending_payments()
    return _load_json_db(config.PENDING_PAYMENTS_FILE)
def save_pending_payments(data: dict):
    if db_compat.is_database_enabled():
        db_compat.save_pending_payments(data)
        return
    _save_json_db(config.PENDING_PAYMENTS_FILE, data)
def load_referrals_db() -> dict:
    if db_compat.is_database_enabled():
        return db_compat.load_referrals_db()
    return _load_json_db(config.REFERRALS_DB_FILE)
def save_referrals_db(data: dict):
    if db_compat.is_database_enabled():
        db_compat.save_referrals_db(data)
        return
    _save_json_db(config.REFERRALS_DB_FILE, data)
def load_user_db() -> dict:
    if db_compat.is_database_enabled():
        return db_compat.load_user_db()
    return _load_json_db('user_db.json')
def save_user_db(data: dict):
    if db_compat.is_database_enabled():
        db_compat.save_user_db(data)
        return
    _save_json_db('user_db.json', data)

# =======================================================================================
# === 3x-ui API Client Class
# =======================================================================================
class XUIAPIClient:
    """A client for interacting with the 3x-ui panel API."""
    def __init__(self, base_url, base_path, username, password, verify_ssl: bool = True, request_semaphore=None):
        self.base_url = f"{base_url.rstrip('/')}{base_path}"
        self.username = username
        self.password = password
        self.session = requests.Session()
        # Some 3x-ui deployments are misconfigured and return empty bodies when gzip is requested.
        # Force identity encoding for predictable API responses.
        self.session.headers.update({"Accept-Encoding": "identity"})
        # Allow self-signed certs if configured.
        self.session.verify = verify_ssl
        self.logged_in = False
        self._request_semaphore = request_semaphore
        self.login()

    def login(self) -> bool:
        """Logs into the panel and prepares the session for future requests."""
        # If we already have cookies and consider ourselves logged in, avoid relogin spam.
        try:
            if self.logged_in and self.session.cookies:
                return True
        except Exception:
            pass

        login_url = f"{self.base_url}/login"
        credentials = {"username": self.username, "password": self.password}
        retries = 3
        for attempt in range(retries):
            try:
                response = self.session.post(login_url, data=credentials, timeout=30)
                if response.status_code == 200:
                    # Keep this at INFO once per real login. Avoid flooding logs.
                    logger.info("Successfully logged into 3x-ui panel.")
                    self.logged_in = True
                    return True
                logger.error(f"3x-ui login failed. Status: {response.status_code}, Response: {response.text[:200]}")
            except requests.RequestException as e:
                logger.error(f"Error during 3x-ui login request (attempt {attempt+1}/{retries}): {e}")
                if attempt == retries - 1:
                    self.logged_in = False
                    return False
                time.sleep(2)
        self.logged_in = False
        return False

    def _make_request(self, method, endpoint, **kwargs) -> Optional[requests.Response]:
        """Makes an authenticated request to the panel API, handling re-login."""
        if not self.logged_in and not self.login():
            return None
        url = f"{self.base_url}/panel/api{endpoint}"
        # Defensively force identity encoding per request (some deployments break gzip).
        headers = kwargs.pop("headers", {}) or {}
        headers.setdefault("Accept-Encoding", "identity")

        sem = self._request_semaphore
        if sem is None:
            # Fallback no-semaphore mode
            try:
                response = self.session.request(method, url, timeout=30, headers=headers, **kwargs)
            except requests.RequestException as e:
                logger.error(f"Error during 3x-ui API request ({method} {url}): {e}")
                return None
        else:
            # Prevent stampedes to a single panel (login storms / rate limits)
            with sem:
                try:
                    response = self.session.request(method, url, timeout=30, headers=headers, **kwargs)
                except requests.RequestException as e:
                    logger.error(f"Error during 3x-ui API request ({method} {url}): {e}")
                    return None

        if (response.text and "Login Page" in response.text) or response.status_code in [401, 403]:
            logger.warning("Session likely expired. Re-logging in and retrying request.")
            self.logged_in = False
            if self.login():
                try:
                    if sem is None:
                        response = self.session.request(method, url, timeout=30, headers=headers, **kwargs)
                    else:
                        with sem:
                            response = self.session.request(method, url, timeout=30, headers=headers, **kwargs)
                except requests.RequestException as e:
                    logger.error(f"Error during 3x-ui API retry request ({method} {url}): {e}")
                    return None

        # Some broken proxies return 200 with empty body; treat it as failure.
        if response.status_code == 200 and (response.content is None or len(response.content) == 0):
            logger.warning(f"3x-ui API returned empty body: {method} {url}")

        return response

    def add_client(self, inbound_id: int, email: str, client_uuid: str, expiry_time_ms: int, total_gb: int) -> Optional[requests.Response]:
        endpoint = "/inbounds/addClient"
        total_bytes = total_gb * 1024**3 if total_gb > 0 else 0
        client_settings = {"clients": [{"id": client_uuid, "email": email, "enable": True, "totalGB": total_bytes, "expiryTime": expiry_time_ms, "limitIp": 1, "flow": "xtls-rprx-vision"}]}
        payload = {"id": inbound_id, "settings": json.dumps(client_settings)}
        return self._make_request("POST", endpoint, json=payload)

    def delete_client(self, inbound_id: int, client_uuid: str) -> Optional[requests.Response]:
        endpoint = f"/inbounds/{inbound_id}/delClient/{client_uuid}"
        return self._make_request("POST", endpoint)

    def get_client_traffics(self, email: str) -> Optional[requests.Response]:
        endpoint = f"/inbounds/getClientTraffics/{quote(email)}"
        return self._make_request("GET", endpoint)

    def update_client(self, inbound_id: int, client_uuid: str, email: str, expiry_time_ms: int, total_gb: int, enable: bool = True) -> Optional[requests.Response]:
        endpoint = f"/inbounds/updateClient/{quote(client_uuid)}"
        total_bytes = total_gb * 1024**3 if total_gb > 0 else 0
        client_settings = {"clients": [{"id": client_uuid, "email": email, "enable": enable, "totalGB": total_bytes, "expiryTime": expiry_time_ms, "limitIp": 1, "flow": "xtls-rprx-vision"}]}
        payload = {"id": inbound_id, "settings": json.dumps(client_settings)}
        return self._make_request("POST", endpoint, json=payload)

    def get_inbound(self, inbound_id: int) -> Optional[requests.Response]:
        endpoint = f"/inbounds/get/{inbound_id}"
        return self._make_request("GET", endpoint)

    def get_inbound_clients(self, inbound_id: int) -> Optional[list]:
        """Fetches all clients for a given inbound."""
        for attempt in range(3):
            response = self.get_inbound(inbound_id)
            if not response or response.status_code != 200:
                continue

            payload = None
            try:
                payload = response.json()
            except Exception as e:
                # Some panels/proxies return junk before JSON. Try to salvage.
                try:
                    txt = (response.text or "").lstrip()
                    i = txt.find('{')
                    if i != -1:
                        payload = json.loads(txt[i:])
                except Exception:
                    payload = None

                if payload is None:
                    head = (response.text or "")[:120].replace("\n", " ")
                    logger.error(
                        f"Error parsing inbound JSON (attempt {attempt+1}/3) from {self.base_url}: {e}; head={head!r}"
                    )
                    # re-login & retry
                    self.logged_in = False
                    self.login()
                    continue

            try:
                inbound_data = (payload or {}).get('obj')
                if inbound_data:
                    settings = json.loads(inbound_data.get('settings', '{}'))
                    return settings.get('clients', [])
            except json.JSONDecodeError as e:
                logger.error(f"Error parsing inbound clients settings from {self.base_url}: {e}")
                return None
        return None

# --- 3x-ui API clients (per server) ---
_api_clients: dict = {}

# Per-panel request throttling to avoid login storms and API flakiness.
# Use a small parallelism level per panel.
import threading
_panel_semaphores: dict[str, threading.BoundedSemaphore] = {}


def _get_panel_semaphore(server_key: str) -> threading.BoundedSemaphore:
    sem = _panel_semaphores.get(server_key)
    if sem:
        return sem
    # Default: up to 3 concurrent requests per panel.
    sem = threading.BoundedSemaphore(value=3)
    _panel_semaphores[server_key] = sem
    return sem



def _normalize_base_path(base_path: str) -> str:
    if not base_path:
        return ""
    return base_path if base_path.startswith("/") else "/" + base_path


def get_server_conf(server_key: Optional[str]) -> dict:
    servers = getattr(config, "SERVERS", None) or {}
    if not server_key:
        server_key = getattr(config, "DEFAULT_SERVER_KEY", "us1")
    conf = servers.get(server_key)
    if not conf:
        # fallback to legacy single-server config
        return {
            "key": "default",
            "name": getattr(config, "SERVER_NAME", "Server"),
            "panel_url": config.XUI_PANEL_URL,
            "base_path": config.XUI_PANEL_BASE_PATH,
            "username": config.XUI_USERNAME,
            "password": config.XUI_PASSWORD,
            "inbound_id": config.INBOUND_ID,
            "enabled": True,
        }
    conf = dict(conf)
    conf["key"] = server_key
    conf["base_path"] = _normalize_base_path(conf.get("base_path", ""))
    return conf


def get_user_server_key(user_id: int) -> str:
    # Persisted choice in user_db.json
    db = load_user_db()
    key = (db.get(str(user_id)) or {}).get("server_key")
    if key:
        return key
    return getattr(config, "DEFAULT_SERVER_KEY", "us1")


def set_user_server_key(user_id: int, server_key: str):
    db = load_user_db()
    entry = db.get(str(user_id)) or {}
    entry["server_key"] = server_key
    db[str(user_id)] = entry
    save_user_db(db)


def get_api_client_for_server(server_key: str) -> XUIAPIClient:
    conf = get_server_conf(server_key)
    if not conf.get("enabled", True):
        raise RuntimeError("Server disabled")
    cache_key = conf.get("key")
    if cache_key in _api_clients:
        return _api_clients[cache_key]
    verify_ssl = not bool(conf.get("insecure_ssl"))
    sem = _get_panel_semaphore(cache_key)
    client = XUIAPIClient(
        conf["panel_url"],
        conf["base_path"],
        conf["username"],
        conf["password"],
        verify_ssl=verify_ssl,
        request_semaphore=sem,
    )
    _api_clients[cache_key] = client
    return client


def get_client_and_conf_for_user(user_id: int):
    server_key = get_user_server_key(user_id)
    conf = get_server_conf(server_key)
    client = get_api_client_for_server(server_key)
    inbound_id = int(conf.get("inbound_id") or config.INBOUND_ID)
    return client, conf, inbound_id

# =======================================================================================
# === Core Bot Logic & Helper Functions
# =======================================================================================
def escape_markdown_v2(text: Union[str, int, float, None]) -> str:
    if text is None: return ""
    text = str(text)
    escape_chars = r'_*[]()~`>#+-=|{}.!'
    return ''.join(f'\\{char}' if char in escape_chars else char for char in text)


def is_admin(user_id: int) -> bool:
    try:
        return int(user_id) in set(getattr(config, "ADMIN_TELEGRAM_IDS", []) or [])
    except Exception:
        return False

def append_jsonl(path: str, obj: dict) -> None:
    if db_compat.is_database_enabled():
        db_compat.append_ledger_entry(obj)
        return
    try:
        line = json.dumps(obj, ensure_ascii=False)
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception as e:
        logger.error(f"Failed to append jsonl to {path}: {e}", exc_info=True)


def accounting_ledger_path() -> str:
    return os.path.join(os.path.dirname(__file__), getattr(config, "ACCOUNTING_LEDGER_FILE", "accounting_ledger.jsonl"))


def accounting_reports_dir() -> str:
    d = os.path.join(os.path.dirname(__file__), getattr(config, "ACCOUNTING_REPORTS_DIR", "reports"))
    os.makedirs(d, exist_ok=True)
    return d


def add_ledger_entry(entry: dict) -> None:
    entry = dict(entry)
    entry.setdefault("ts", int(time.time()))
    append_jsonl(accounting_ledger_path(), entry)


def iter_ledger_entries() -> list[dict]:
    if db_compat.is_database_enabled():
        return db_compat.iter_ledger_entries()
    path = accounting_ledger_path()
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception:
                continue
    return out


def ledger_entries_for_user(user_id: int, limit: int = 30) -> list[dict]:
    uid = int(user_id)
    entries = [e for e in iter_ledger_entries() if int(e.get("user_id") or 0) == uid]
    entries.sort(key=lambda e: int(e.get("ts") or 0), reverse=True)
    return entries[:limit]


def month_key_from_ts(ts: int, tz_name: str) -> str:
    tz = ZoneInfo(tz_name)
    dt = datetime.fromtimestamp(ts, tz=tz)
    return dt.strftime("%Y-%m")


def build_monthly_admin_report(month_key: str, tz_name: str) -> tuple[str, dict]:
    if db_compat.is_database_enabled():
        return db_build_monthly_admin_report(month_key, tz_name)
    entries = [e for e in iter_ledger_entries() if month_key_from_ts(int(e.get("ts", 0) or 0), tz_name) == month_key]

    by_server = {}
    by_type = {}
    totals = {"rub": 0, "kzt": 0, "cny": 0}

    for e in entries:
        sk = e.get("server_key") or "unknown"
        by_server.setdefault(sk, {"count": 0, "rub": 0, "kzt": 0, "cny": 0})
        by_server[sk]["count"] += 1
        for cur in ("rub", "kzt", "cny"):
            amt = int(e.get(f"amount_{cur}") or 0)
            by_server[sk][cur] += amt
            totals[cur] += amt

        t = e.get("type") or "unknown"
        by_type[t] = by_type.get(t, 0) + 1

    # Human-readable server badges
    def _server_label(sk: str) -> str:
        try:
            name = get_server_conf(sk).get("name", sk)
            return name.split(' ', 1)[-1]
        except Exception:
            return sk

    lines = [
        f"📊 Отчёт за {month_key} ({tz_name})",
        "",
        f"Транзакций: {len(entries)}",
        f"Итого: {totals['rub']}₽ / {totals['kzt']}₸ / {totals['cny']}¥",
        "",
        "По типам:",
    ]
    for k, v in sorted(by_type.items(), key=lambda x: (-x[1], x[0])):
        lines.append(f"- {k}: {v}")

    lines.append("")
    lines.append("По серверам:")
    for sk, d in sorted(by_server.items(), key=lambda x: (-x[1]["rub"], -x[1]["count"], x[0])):
        lines.append(f"- {_server_label(sk)}: {d['count']} покупок, {d['rub']}₽ / {d['kzt']}₸ / {d['cny']}¥")

    summary = {
        "month": month_key,
        "tz": tz_name,
        "count": len(entries),
        "totals": totals,
        "by_type": by_type,
        "by_server": by_server,
    }
    return "\n".join(lines), summary


def save_monthly_reports(month_key: str, report_text: str, report_json: dict) -> tuple[str, str]:
    if db_compat.is_database_enabled():
        return db_save_monthly_report(month_key, report_text, report_json)
    d = accounting_reports_dir()
    txt_path = os.path.join(d, f"accounting_{month_key}.txt")
    json_path = os.path.join(d, f"stats_{month_key}.json")
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(report_text + "\n")
    # JSON still generated on disk for internal use/debug (not sent to admins)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report_json, f, ensure_ascii=False, indent=2)
    return txt_path, json_path


def generate_and_send_monthly_admin_report(app_or_context, tz_name: str) -> None:
    """Can be called from APScheduler. Accepts either Application or Context."""
    now = datetime.now(ZoneInfo(tz_name))
    month_key = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")  # previous month
    report_text, report_json = build_monthly_admin_report(month_key, tz_name)
    txt_path, json_path = save_monthly_reports(month_key, report_text, report_json)

    # Resolve bot + create_task
    bot = getattr(app_or_context, "bot", None)
    create_task = getattr(app_or_context, "create_task", None)
    if bot is None and hasattr(app_or_context, "bot"):
        bot = app_or_context.bot

    def _spawn(coro):
        try:
            if callable(create_task):
                create_task(coro)
        except Exception:
            pass

    for admin_id in config.ADMIN_TELEGRAM_IDS:
        _spawn(safe_send_message(bot, chat_id=admin_id, text=report_text))
        _spawn(safe_send_document(bot, chat_id=admin_id, document=txt_path, filename=os.path.basename(txt_path)))


def generate_qr_code(text: str) -> Optional[io.BytesIO]:
    try:
        qr = qrcode.QRCode(version=1, error_correction=qrcode.constants.ERROR_CORRECT_L, box_size=10, border=4)
        qr.add_data(text)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        img_byte_arr = io.BytesIO()
        img.save(img_byte_arr, format='PNG')
        img_byte_arr.seek(0)
        return img_byte_arr
    except Exception as e:
        logger.error(f"Failed to generate QR code: {e}", exc_info=True)
        return None

def format_expiry_time(expiry_timestamp_s: Optional[int]) -> str:
    if not expiry_timestamp_s or expiry_timestamp_s == 0: return "Никогда"
    try:
        return datetime.fromtimestamp(expiry_timestamp_s, tz=timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    except (TypeError, ValueError):
        return "Неизвестно"

def format_bytes(byte_count: Union[int, float, None]) -> str:
    if byte_count is None: return "N/A"
    power, n, labels = 1024, 0, {0: '', 1: 'КБ', 2: 'МБ', 3: 'ГБ', 4: 'ТБ'}
    while byte_count >= power and n < len(labels) - 1:
        byte_count /= power
        n += 1
    return f"{byte_count:.2f} {labels[n]}"

async def notify_admin(context: ContextTypes.DEFAULT_TYPE, message: str, reply_markup: Optional[InlineKeyboardMarkup] = None):
    if not config.ADMIN_TELEGRAM_IDS:
        logger.warning("ADMIN_TELEGRAM_IDS not set, cannot send notification.")
        return
    for admin_id in config.ADMIN_TELEGRAM_IDS:
        try:
            await safe_send_message(context.bot, chat_id=admin_id, text=message, parse_mode=ParseMode.MARKDOWN_V2, reply_markup=reply_markup)
        except Exception as e:
            logger.error(f"Failed to send notification to admin ID {admin_id}: {e}")

def construct_vless_link(client_uuid: str, client_email: str, inbound_data: dict, server_conf: dict) -> Optional[str]:
    try:
        listen_port = inbound_data.get('port')
        panel_url = server_conf.get('panel_url') or config.XUI_PANEL_URL
        server_address = panel_url.split('//')[1].split(':')[0]
        stream_settings = json.loads(inbound_data.get('streamSettings', '{}'))
        link = f"vless://{client_uuid}@{server_address}:{listen_port}"
        
        params = {
            'type': stream_settings.get('network', 'tcp'),
            'security': stream_settings.get('security', 'none'),
            # Many clients expect explicit encryption for VLESS.
            'encryption': 'none',
        }

        if params['security'] == 'reality':
            reality_settings = stream_settings.get('realitySettings', {})
            nested_settings = reality_settings.get('settings', {})
            params.update({
                'pbk': nested_settings.get('publicKey', ''),
                'fp': nested_settings.get('fingerprint', ''),
                'sni': reality_settings.get('serverNames', [''])[0],
                'sid': reality_settings.get('shortIds', [''])[0],
                'spx': nested_settings.get('spiderX', ''),
            })
        
        params['flow'] = 'xtls-rprx-vision'
        
        query_string = "&".join([f"{k}={quote(str(v), safe='')}" for k, v in params.items() if v])
        encoded_email = quote(client_email)
        return f"{link}?{query_string}#{encoded_email}"
    except Exception as e:
        logger.error(f"Error constructing VLESS link: {e}", exc_info=True)
        return None

async def send_key_to_user(context: ContextTypes.DEFAULT_TYPE, user_id: int, chat_id: int, client_uuid: str, client_email: str, plan_label: str):
    # IMPORTANT: do NOT rely on user's currently-selected server when generating/sending a key.
    # The key belongs to a specific server (stored in clients_db), and using the wrong server
    # will generate a VLESS link to the wrong host.
    clients_db = load_clients_db()
    data = clients_db.get(client_uuid, {})
    server_key = data.get("server_key") or get_user_server_key(user_id)
    server_conf = get_server_conf(server_key)
    inbound_id = int(server_conf.get("inbound_id") or config.INBOUND_ID)
    client = get_api_client_for_server(server_key)

    response = client.get_inbound(inbound_id)
    if not response or response.status_code != 200:
        await safe_send_message(context.bot, chat_id, escape_markdown_v2("❌ Ошибка: Не удалось получить конфигурацию сервера."), parse_mode=ParseMode.MARKDOWN_V2)
        return
    try:
        inbound_details = response.json().get('obj')
        if not inbound_details: raise ValueError("Inbound 'obj' not found.")
    except (json.JSONDecodeError, ValueError) as e:
        logger.error(f"Failed to parse inbound details: {e}")
        await safe_send_message(context.bot, chat_id, escape_markdown_v2("❌ Ошибка: Некорректный ответ от сервера."), parse_mode=ParseMode.MARKDOWN_V2)
        return

    vless_link = construct_vless_link(client_uuid, client_email, inbound_details, server_conf)
    if not vless_link:
        await safe_send_message(context.bot, chat_id, escape_markdown_v2("❌ Ошибка: Не удалось создать ссылку-ключ."), parse_mode=ParseMode.MARKDOWN_V2)
        return

    qr_image = generate_qr_code(vless_link)

    # IMPORTANT UX NOTE:
    # Telegram can't remove a photo from an existing message. If we use a photo message
    # as the "navigation surface" (inline keyboard), the QR will visually "stick" on
    # subsequent screens because only the caption changes.
    # So: send QR as a separate photo (no navigation), and keep navigation in text messages.

    import html as _html

    qr_caption = f"QR для тарифа {plan_label}"

    # Use HTML here to avoid MarkdownV2 escaping bugs (which can prevent sending the link).
    plan_label_html = _html.escape(str(plan_label))
    vless_link_html = _html.escape(str(vless_link))

    message_text = (
        f"✅ Ваш VPN ключ для тарифа <b>{plan_label_html}</b> создан!\n\n"
        f"📋 <b>Скопируйте ссылку:</b>\n<code>{vless_link_html}</code>\n\n"
        f"Если нужно — отсканируйте QR (сообщение выше)."
    )

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📱 Инструкции", callback_data=CALLBACK_INSTRUCTIONS)],
        [InlineKeyboardButton("🔑 Мои ключи", callback_data=CALLBACK_MY_KEYS), InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)],
    ])

    try:
        if qr_image:
            await safe_send_photo(context.bot, chat_id=chat_id, photo=qr_image, caption=qr_caption)
        await safe_send_message(context.bot, chat_id=chat_id, text=message_text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        logger.info(f"Successfully sent VLESS config (UUID: {client_uuid}) to chat {chat_id}")
    except Exception as e:
        logger.error(f"Error sending key to user {chat_id}: {e}", exc_info=True)
        import html as _html
        await safe_send_message(context.bot, chat_id, f"✅ Ключ создан! Скопируйте:\n<code>{_html.escape(str(vless_link))}</code>", parse_mode=ParseMode.HTML)

async def back_to_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if not query: return ConversationHandler.END
    await safe_answer(query)
    text = "Выберите действие:"
    keyboard = [
        [InlineKeyboardButton("🛒 Купить VPN", callback_data=CALLBACK_BUY_PREFIX)],
        [InlineKeyboardButton(f"🎁 Тест {config.TEST_PERIOD_DURATION_DAYS} день", callback_data=CALLBACK_TEST_PREFIX)],
        [InlineKeyboardButton("🔑 Мои ключи", callback_data=CALLBACK_MY_KEYS)],
        [InlineKeyboardButton("📊 Мой трафик", callback_data="myusage")],
        [InlineKeyboardButton("🌍 Сменить сервер", callback_data=CALLBACK_SERVERS)],
        [InlineKeyboardButton("📱 Инструкции", callback_data=CALLBACK_INSTRUCTIONS)],
        [InlineKeyboardButton("🤝 Реф программа", callback_data="referral")],
        [InlineKeyboardButton("📡 Статус сервиса", callback_data="status")],
    ]
    try:
        await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
    except BadRequest as e:
        if "Message is not modified" not in str(e): logger.error(f"Error editing to main menu: {e}")
    return ConversationHandler.END

# =======================================================================================
# === Command & Callback Handlers
# =======================================================================================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    logger.info(f"User {user.id} ({user.username}) started the bot.")
    context.user_data['user_info'] = {'id': user.id, 'username': user.username, 'first_name': user.first_name}
    if context.args and len(context.args) > 0:
        try:
            referrer_id = int(context.args[0].replace('ref_', ''))
            if referrer_id != user.id:
                referrals_db = load_referrals_db()
                if str(user.id) not in referrals_db:
                    referrals_db[str(user.id)] = {'referrer_id': referrer_id, 'has_purchased': False}
                    save_referrals_db(referrals_db)
                    await update.message.reply_text("🎉 Вы были приглашены! Бонус будет применен к вашему другу после вашей первой покупки.")
                    logger.info(f"User {user.id} was referred by {referrer_id}.")
        except (ValueError, IndexError):
            logger.warning(f"Invalid referral code from {user.id}: {context.args[0]}")

    text = (
        f"Что умеет этот бот?\n\n"
        f"⚡ Наш VPN — максимум скорости для Telegram\n\n"
        f"🚀 Ускоряет загрузку сообщений, фото и видео\n"
        f"📞 Стабильные звонки и видеосвязь без лагов\n"
        f"🎮 Высокая скорость для стримов и онлайн\-игр\n"
        f"🔒 Надёжное и стабильное соединение\n"
        f"📱 До 2 устройств на одну подписку\n"
        f"🎁 {config.TEST_PERIOD_DURATION_DAYS} день бесплатно — без ввода карты\n\n"
        f"⚡ Нажмите «Начать», чтобы попробовать прямо сейчас\!"
    )
    keyboard = [[InlineKeyboardButton("🛒 Купить VPN", callback_data=CALLBACK_BUY_PREFIX)],
                [InlineKeyboardButton(f"🎁 Тест {config.TEST_PERIOD_DURATION_DAYS} день", callback_data=CALLBACK_TEST_PREFIX)],
                [InlineKeyboardButton("🔑 Мои ключи", callback_data=CALLBACK_MY_KEYS)],
                [InlineKeyboardButton("📊 Мой трафик", callback_data="myusage")],
                [InlineKeyboardButton("🌍 Сменить сервер", callback_data=CALLBACK_SERVERS)],
                [InlineKeyboardButton("📱 Инструкции", callback_data=CALLBACK_INSTRUCTIONS)],
                [InlineKeyboardButton("🤝 Реф программа", callback_data="referral")],
                [InlineKeyboardButton("📡 Статус сервиса", callback_data="status")]]
    await update.message.reply_markdown_v2(text, reply_markup=InlineKeyboardMarkup(keyboard))

async def my_usage_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed myusage")
    if query: await safe_answer(query)
    clients_db = load_clients_db()
    user_keys = [data for data in clients_db.values() if data.get('user_id') == user_id and data.get('is_active', True)]
    if not user_keys:
        text = "У вас нет активных ключей\\."
        keyboard = [[InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]
        await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
        return
    text = "📊 *Ваш Трафик*\n\n"
    for idx, data in enumerate(user_keys, 1):
        server_key = data.get('server_key') or get_user_server_key(user_id)
        server_conf = get_server_conf(server_key)
        inbound_id = int(server_conf.get("inbound_id") or config.INBOUND_ID)
        client = get_api_client_for_server(server_key)
        response = client.get_client_traffics(data['email'])
        if not response or response.status_code != 200:
            text += f"Ключ {idx}: Не удалось получить данные о трафике\n\n"
            continue
        try:
            stats = response.json().get('obj')
            used_bytes = stats.get('up', 0) + stats.get('down', 0)
            limit_bytes = stats.get('total', 0)
            expiry = stats.get('expiryTime', 0) / 1000
            percent = (used_bytes / limit_bytes * 100) if limit_bytes > 0 else 0
            bar = '█' * int(percent / 10) + '░' * (10 - int(percent / 10))
            used = format_bytes(used_bytes)
            limit = format_bytes(limit_bytes) if limit_bytes > 0 else 'Безлимит'
            expiry_str = format_expiry_time(expiry)
            if limit_bytes > 0:
                text += (f"Ключ {idx}:\n"
                         f"Использовано: *{escape_markdown_v2(used)}* из *{escape_markdown_v2(limit)}*\n"
                         f"\\[{escape_markdown_v2(bar)}\\] {escape_markdown_v2(f'{percent:.1f}')}\\%\n"
                         f"Истекает: *{escape_markdown_v2(expiry_str)}*\n\n")
            else:
                text += (f"Ключ {idx}:\n"
                         f"Использовано: *{escape_markdown_v2(used)}*\n"
                         f"Лимит: *Безлимит*\n"
                         f"Истекает: *{escape_markdown_v2(expiry_str)}*\n\n")
        except (json.JSONDecodeError, AttributeError, TypeError) as e:
            logger.error(f"Error parsing usage stats for {data['email']}: {e}")
            text += f"Ключ {idx}: Ошибка при обработке данных о трафике\\.\n\n"
    keyboard = [[InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]
    await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)

async def smart_edit_message(query: CallbackQuery, text: str, reply_markup: InlineKeyboardMarkup = None, parse_mode: str = ParseMode.MARKDOWN_V2, **kwargs):
    """Edits message text or caption based on message type.

    PTB has slightly different kwargs between edit_message_text vs edit_message_caption.
    We defensively drop unsupported kwargs to avoid user-facing crashes.
    """
    message = query.message

    if message.photo:  # If it's a photo message
        # Telegram doesn't support link previews in captions; PTB will error if we pass this.
        kwargs.pop("disable_web_page_preview", None)
        await query.edit_message_caption(caption=text, reply_markup=reply_markup, parse_mode=parse_mode, **kwargs)
    else:  # Assume text
        await query.edit_message_text(text=text, reply_markup=reply_markup, parse_mode=parse_mode, **kwargs)

async def referral_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed referral")
    if query: await safe_answer(query)
    bot = await context.bot.get_me()
    link = f"https://t.me/{bot.username}?start=ref_{user_id}"
    db = load_referrals_db()
    count = sum(1 for d in db.values() if d.get('referrer_id') == user_id)
    success = sum(1 for d in db.values() if d.get('referrer_id') == user_id and d.get('has_purchased'))
    text = (f"🤝 *Реферальная Программа*\n\n"
            f"Приглашайте друзей и получайте *{config.REFERRAL_BONUS_DAYS} дней* подписки бесплатно за каждого друга, который совершит свою первую покупку\\!\n\n"
            f"*Ваша ссылка:*\n`{escape_markdown_v2(link)}`\n\n"
            f"*Статистика:*\nПриглашено: *{count}*\nСовершили покупку: *{success}*")
    keyboard = [[InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]
    await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)

async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    logger.info(f"User {update.effective_user.id} pressed status")
    await safe_answer(query, "Проверяем статус...")
    if db_compat.is_database_enabled():
        locations = await asyncio.to_thread(get_catalog_locations_state)
        online = sum(1 for item in locations if item.get("status") in {"configured", "online"})
        antiblock = sum(1 for item in locations if item.get("anti_block"))
        text = (
            f"✅ *Сервис онлайн*\\.\n\n"
            f"Локаций доступно: *{online}*\n"
            f"AntiBlock маршрутов: *{antiblock}*\n"
            f"Провайдер: *{escape_markdown_v2(get_settings().provider_backend)}*"
        )
        keyboard = [[InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]
        await smart_edit_message(update.callback_query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
        return
    client, server_conf, inbound_id = get_client_and_conf_for_user(update.effective_user.id)
    response = client.get_inbound(inbound_id)
    status = "✅ *Сервис Онлайн*\\." if response and response.status_code == 200 else "⚠️ *Проблемы с Сервисом*\\."
    keyboard = [[InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]
    await smart_edit_message(update.callback_query, status, reply_markup=InlineKeyboardMarkup(keyboard), disable_web_page_preview=True)

async def servers_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Main menu action: migrate a specific key to another server."""
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed servers")

    await safe_answer(query)

    clients_db = load_clients_db()
    user_keys = [
        (uuid, data) for uuid, data in clients_db.items()
        if data.get('user_id') == user_id and data.get('is_active', True)
    ]

    if not user_keys:
        await smart_edit_message(
            query,
            "У вас нет активных ключей\.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]),
            parse_mode=ParseMode.MARKDOWN_V2,
        )
        return

    # Show keys to pick for migration
    user_keys.sort(key=lambda x: int(x[1].get('created_at') or 0), reverse=True)

    lines = ["🌍 *Смена сервера*", "", "Выберите ключ для смены сервера:"]
    keyboard = []
    for client_uuid, data in user_keys[:30]:
        sk = data.get('server_key') or get_user_server_key(user_id)
        try:
            badge = get_server_conf(sk).get('name', sk).split(' ', 1)[-1]
        except Exception:
            badge = sk
        tier = data.get('tier_id') or 'n/a'
        exp = format_expiry_time(data.get('expiry_timestamp'))
        lines.append(f"- {escape_markdown_v2(badge)} {escape_markdown_v2(tier)} (до {escape_markdown_v2(exp)})")
        keyboard.append([InlineKeyboardButton(f"{badge} • {tier} • до {exp}", callback_data=f"{CALLBACK_MIGRATE_KEY_PREFIX}{client_uuid}")])

    keyboard.append([InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)])
    await smart_edit_message(query, "\n".join(lines), reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)


async def server_select_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Legacy handler: set user's default server (not used in main UX anymore)."""
    query = update.callback_query
    user_id = update.effective_user.id
    server_key = query.data.split(CALLBACK_SERVER_SELECT_PREFIX, 1)[1]
    conf = get_server_conf(server_key)
    if not conf.get("enabled", True):
        await safe_answer(query, "Сервер недоступен\.")
        return
    set_user_server_key(user_id, server_key)
    await safe_answer(query, f"Выбран сервер: {conf['name']}")
    await back_to_main_menu(update, context)


async def migrate_choose_key_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    await safe_answer(query)

    client_uuid = query.data.split(CALLBACK_MIGRATE_KEY_PREFIX, 1)[1]
    clients_db = load_clients_db()
    if client_uuid not in clients_db or clients_db[client_uuid].get('user_id') != user_id:
        await safe_answer(query, "Не ваш ключ\.")
        return

    key_data = clients_db[client_uuid]
    src_server_key = key_data.get('server_key') or get_user_server_key(user_id)

    servers = getattr(config, "SERVERS", {}) or {}
    keys = [k for k, s in servers.items() if s.get('enabled', True)]

    # Placeholder
    await smart_edit_message(
        query,
        "🌍 *Смена сервера*\n\nВыберите сервер назначения\.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Назад", callback_data=CALLBACK_SERVERS)]]),
        parse_mode=ParseMode.MARKDOWN_V2,
    )

    keyboard = []
    for k in keys:
        if k == src_server_key:
            continue
        conf = get_server_conf(k)
        keyboard.append([InlineKeyboardButton(conf['name'], callback_data=f"{CALLBACK_MIGRATE_TO_PREFIX}{k}_{client_uuid}")])

    keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data=CALLBACK_SERVERS)])
    await smart_edit_message(query, "🌍 *Смена сервера*\n\nВыберите сервер назначения:", reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)


async def _disable_old_key_job(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    job = getattr(ctx, 'job', None)
    data = getattr(job, 'data', None) if job else None
    if not isinstance(data, dict):
        return

    old_uuid = data.get('old_uuid')
    server_key = data.get('server_key')
    inbound_id = int(data.get('inbound_id') or config.INBOUND_ID)
    email = data.get('email')

    if not old_uuid or not server_key or not email:
        return

    try:
        client = get_api_client_for_server(server_key)
        resp = client.get_client_traffics(email)
        if not resp or not (resp.json() or {}).get('obj'):
            return
        stats = resp.json()['obj']
        expiry_ms = int(stats.get('expiryTime') or 0)
        total_gb = int(stats.get('total') or 0) // (1024 ** 3)
        upd = client.update_client(inbound_id, old_uuid, email, expiry_ms, total_gb, enable=False)
        ok = bool(upd) and (upd.json() or {}).get('success')
        if ok:
            clients_db = load_clients_db()
            if old_uuid in clients_db:
                clients_db[old_uuid]['is_active'] = False
                clients_db[old_uuid]['migrated_disabled_at'] = int(time.time())
                save_clients_db(clients_db)
            logger.info(f"Disabled old key after migration: {old_uuid} on {server_key}")
    except Exception as e:
        logger.error(f"Failed to disable old key after migration: {old_uuid} on {server_key}: {e}")


async def migrate_to_server_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    await safe_answer(query, "Переношу…")

    payload = query.data.split(CALLBACK_MIGRATE_TO_PREFIX, 1)[1]
    try:
        target_server_key, old_uuid = payload.split('_', 1)
    except Exception:
        await smart_edit_message(query, "❌ Ошибка запроса\.", parse_mode=ParseMode.MARKDOWN_V2)
        return

    clients_db = load_clients_db()
    if old_uuid not in clients_db or clients_db[old_uuid].get('user_id') != user_id:
        await smart_edit_message(query, "❌ Ключ не найден\.", parse_mode=ParseMode.MARKDOWN_V2)
        return

    old = clients_db[old_uuid]
    src_server_key = old.get('server_key') or get_user_server_key(user_id)
    src_conf = get_server_conf(src_server_key)
    src_inbound_id = int(src_conf.get('inbound_id') or config.INBOUND_ID)
    src_client = get_api_client_for_server(src_server_key)

    # Read authoritative stats from source panel
    email_old = old.get('email')
    resp = src_client.get_client_traffics(email_old)
    if not resp or not (resp.json() or {}).get('obj'):
        await smart_edit_message(query, "❌ Не удалось прочитать параметры ключа на исходном сервере\.", parse_mode=ParseMode.MARKDOWN_V2)
        return

    stats = resp.json()['obj']
    expiry_ms = int(stats.get('expiryTime') or 0)
    total_gb = int(stats.get('total') or 0) // (1024 ** 3)

    # Create on target with same expiry/limit
    target_conf = get_server_conf(target_server_key)
    target_inbound_id = int(target_conf.get('inbound_id') or config.INBOUND_ID)
    target_client = get_api_client_for_server(target_server_key)

    new_uuid = str(uuid.uuid4())
    base_username = (update.effective_user.username or f"user{user_id}")
    new_email = f"{base_username}{int(time.time())}-{secrets.token_hex(2)}"

    create = target_client.add_client(target_inbound_id, new_email, new_uuid, expiry_ms, total_gb)
    ok = bool(create) and (create.json() or {}).get('success')
    if not ok:
        await smart_edit_message(query, "❌ Не удалось создать ключ на новом сервере\.", parse_mode=ParseMode.MARKDOWN_V2)
        return

    # Save new key
    expiry_dt = datetime.fromtimestamp(expiry_ms / 1000, timezone.utc) if expiry_ms else None
    clients_db[new_uuid] = {
        "user_id": user_id,
        "email": new_email,
        "is_active": True,
        "server_key": target_server_key,
        "created_at": int(time.time()),
        "expiry_timestamp": int(expiry_dt.timestamp()) if expiry_dt else 0,
        "tier_id": old.get('tier_id'),
        "reminders_sent": [],
        "migrated_from": old_uuid,
    }

    # Mark old key as migrating; keep it active for 1 hour
    disable_at = int(time.time()) + 3600
    old['migration_disable_at'] = disable_at
    old['migration_target_server_key'] = target_server_key
    old['migration_new_uuid'] = new_uuid

    save_clients_db(clients_db)

    # Send new key to user
    plan_label = config.SUBSCRIPTION_TIERS.get(old.get('tier_id'), {}).get('label', 'Key')
    await send_key_to_user(context, user_id, query.message.chat_id, new_uuid, new_email, f"{plan_label} (перенесён)")

    # Schedule disable old key after 1 hour
    try:
        if context.job_queue:
            context.job_queue.run_once(
                _disable_old_key_job,
                when=3600,
                data={
                    'old_uuid': old_uuid,
                    'server_key': src_server_key,
                    'inbound_id': src_inbound_id,
                    'email': email_old,
                },
                name=f"disable_old_{old_uuid}",
            )
    except Exception as e:
        logger.error(f"Failed to schedule disable job for old key {old_uuid}: {e}")

    await smart_edit_message(
        query,
        "✅ Ключ перенесён\. Старый ключ будет отключен через 1 час\.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔑 Мои ключи", callback_data=CALLBACK_MY_KEYS)], [InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]),
        parse_mode=ParseMode.MARKDOWN_V2,
    )


async def instructions_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed instructions")
    await safe_answer(query)
    client, server_conf, inbound_id = get_client_and_conf_for_user(user_id)
    clients_db = load_clients_db()
    user_keys = [
        (uuid, data) for uuid, data in clients_db.items() 
        if data.get('user_id') == user_id and data.get('is_active', True)
    ]
    now = time.time()
    active_keys = [(u, d) for u, d in user_keys if d.get('expiry_timestamp', 0) > now]
    
    text = (f"📱 *Инструкции*\n\n"
            f"1\\. Скачайте приложение *v2rayTUN*\\.\n"
            f"2\\. В боте получите ключ \\(длинная ссылка, начинающаяся с `vless://`\\)\\.\n"
            f"3\\. Скопируйте ссылку и в приложении нажмите на \\+ и вставьте из буфера обмена\\.\n"
            f"4\\. Подключитесь\\. Готово\\!")

    if active_keys:
        latest_uuid, latest_key_data = max(active_keys, key=lambda item: item[1].get('created_at', 0))
        # Generate link using the server where the latest key actually lives.
        latest_server_key = latest_key_data.get("server_key") or get_user_server_key(user_id)
        latest_server_conf = get_server_conf(latest_server_key)
        latest_inbound_id = int(latest_server_conf.get("inbound_id") or config.INBOUND_ID)
        latest_client = get_api_client_for_server(latest_server_key)

        response = latest_client.get_inbound(latest_inbound_id)
        if response and response.status_code == 200:
            inbound_details = response.json().get('obj')
            if inbound_details:
                vless_link = construct_vless_link(latest_uuid, latest_key_data['email'], inbound_details, latest_server_conf)
                if vless_link:
                    text += f"\n\n🔑 *Ваш последний действующий активный ключ для копирования:*\n`{escape_markdown_v2(vless_link)}`"
    else:
        text += f"\n\nУ вас нет действующих активных кодов\\."

    keyboard = [[InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]
    await smart_edit_message(update.callback_query, text, reply_markup=InlineKeyboardMarkup(keyboard),)

async def buy_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed buy")
    await safe_answer(query)
    keyboard = []
    for months in allowed_durations():
        option = get_plan_option(months)
        keyboard.append([InlineKeyboardButton(f"{format_duration_label(months)} — {option.price_rub}₽", callback_data=f"{CALLBACK_DURATION_PREFIX}{months}")])

    keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data=CALLBACK_BACK_TO_MAIN)])
    await smart_edit_message(
        query,
        "Одна подписка открывает все стандартные локации и AntiBlock-маршруты для РФ\.\n\nВыберите срок подписки:",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode=ParseMode.MARKDOWN_V2,
    )
    return SELECTING_DURATION

async def buy_server_select_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    return await buy_command(update, context)


async def select_tier(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    tier_id = query.data.split(CALLBACK_TIER_PREFIX)[1]
    context.user_data["selected_tier"] = tier_id
    await safe_answer(query)
    keyboard = [
        [InlineKeyboardButton(f"{i} месяц" if i == 1 else f"{i} месяца" if 1 < i < 5 else f"{i} месяцев", callback_data=f"{CALLBACK_DURATION_PREFIX}{i}")]
        for i in range(1, 13)
    ]
    keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data=CALLBACK_BUY_PREFIX)])
    await smart_edit_message(query, "Выберите срок подписки:", reply_markup=InlineKeyboardMarkup(keyboard))
    return SELECTING_DURATION

async def select_duration(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    duration_months = int(query.data.split(CALLBACK_DURATION_PREFIX)[1])
    user = update.effective_user
    settings = get_settings()
    option = get_plan_option(duration_months)
    order = await asyncio.to_thread(
        create_payment_order,
        user.id,
        user.username,
        user.first_name,
        query.message.chat_id,
        None,
        duration_months,
        "purchase",
        None,
        "telegram",
        settings.paid_bundle_code,
        settings.provider_backend,
        settings.paid_device_limit,
    )
    payment_url = getattr(order, "payment_url", None)
    lines = [
        "Ваш заказ:",
        f"Тариф: *{escape_markdown_v2(PLAN_NAME)}*",
        f"Срок: *{duration_months} мес\\.*",
        f"Локации: *все доступные*, включая *AntiBlock* для РФ",
        f"Устройств: *{settings.paid_device_limit}*",
        f"Сумма: `{option.price_rub}₽`",
        "",
    ]
    if payment_url:
        lines.append(f"[Перейти к оплате]({escape_markdown_v2(payment_url)})")
    else:
        lines.append("Ссылка на оплату пока недоступна\\. Проверьте настройки YooKassa на сервере\\.")
    await smart_edit_message(query, "\n".join(lines), parse_mode=ParseMode.MARKDOWN_V2, disable_web_page_preview=True)
    return WAITING_PAYMENT_CONFIRMATION

async def test_key_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    user = update.effective_user
    logger.info(f"User {user_id} pressed test_key")
    await safe_answer(query)
    user_db = load_user_db()
    current_month = datetime.now(timezone.utc).strftime('%Y-%m')
    user_key = str(user_id)
    if user_key in user_db and user_db[user_key].get('last_test_month') == current_month:
        text = "Вы уже получили тестовый ключ в этом месяце\\."
        keyboard = [[InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]
        await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
        return
    if db_compat.is_database_enabled():
        try:
            result = await asyncio.to_thread(
                create_trial_subscription,
                user.id,
                user.username,
                user.first_name,
                query.message.chat_id,
            )
        except Exception as exc:
            logger.error(f"Trial subscription failed for user {user_id}: {exc}", exc_info=True)
            await smart_edit_message(query, "Ошибка создания тестовой подписки\\.", parse_mode=ParseMode.MARKDOWN_V2)
            return
        entry = user_db.get(user_key) or {}
        entry['last_test_month'] = current_month
        user_db[user_key] = entry
        save_user_db(user_db)
        keyboard = [
            [InlineKeyboardButton("📡 Моя подписка", callback_data=CALLBACK_MY_KEYS)],
            [InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)],
        ]
        lines = [
            f"✅ Тестовый доступ активирован на *{escape_markdown_v2(str(get_settings().test_period_duration_days))}* дня\\.",
            "",
            "Локации из trial:",
        ]
        for location_name in result.get("locations") or []:
            lines.append(f"• {escape_markdown_v2(location_name)}")
        if result.get("subscription_url"):
            lines.extend(
                [
                    "",
                    "*Subscription URL:*",
                    f"`{escape_markdown_v2(result['subscription_url'])}`",
                ]
            )
        await smart_edit_message(query, "\n".join(lines), reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
        return

    username = user.username if user.username else f"user{user_id}"
    client, server_conf, inbound_id = get_client_and_conf_for_user(user_id)
    clients_db = load_clients_db()
    client_uuid = str(uuid.uuid4())
    # Email in 3x-ui must be unique within inbound. Since local DB can be empty/out-of-sync,
    # generate a unique email suffix to avoid "Duplicate email" errors.
    email = f"{username}{int(time.time())}"
    expiry_date = datetime.now(timezone.utc) + timedelta(days=config.TEST_PERIOD_DURATION_DAYS)
    expiry_time_ms = int(expiry_date.timestamp() * 1000)
    data_limit_gb = config.TEST_PERIOD_DATA_LIMIT_GB
    logger.info(f"Creating test key on server={server_conf.get('key')} inbound={inbound_id} email={email}")
    response = client.add_client(inbound_id, email, client_uuid, expiry_time_ms, data_limit_gb)
    ok = False
    if response:
        try:
            ok = bool((response.json() or {}).get("success"))
        except Exception as e:
            head = (getattr(response, "text", "") or "")[:200].replace("\n", " ")
            logger.error(f"Test key: failed to parse add_client response JSON: {e}; head={head!r}")
            ok = False

    if response and ok:
        logger.info(f"Test key created in panel OK for user {user_id}, uuid={client_uuid}")
        clients_db[client_uuid] = {
            "user_id": user_id,
            "email": email,
            "is_active": True,
            "is_test": True,
            "server_key": server_conf.get("key"),
            "created_at": int(time.time()),
            "expiry_timestamp": int(expiry_date.timestamp()),
            "tier_id": "test",
            'reminders_sent': []
        }
        save_clients_db(clients_db)
        logger.info(f"Test key saved to local DB for user {user_id}, email={email}")

        entry = user_db.get(user_key) or {}
        entry['last_test_month'] = current_month
        user_db[user_key] = entry
        save_user_db(user_db)

        plan_label = f"Тест - {config.TEST_PERIOD_DURATION_DAYS} день"
        await send_key_to_user(context, update.effective_user.id, query.message.chat_id, client_uuid, email, plan_label)
    else:
        head = (getattr(response, 'text', '') or '')[:200].replace("\n", " ") if response else "NO_RESPONSE"
        logger.error(f"Test key failed for user {user_id}: response={None if response is None else response.status_code}, head={head!r}")
        text = "Ошибка создания тестового ключа\\."
        await smart_edit_message(query, text, parse_mode=ParseMode.MARKDOWN_V2)

async def sync_user_keys_with_panel(user_id: int) -> dict:
    """Synchronizes the local clients_db with actual clients across ALL enabled 3x-ui servers.

    This keeps "Мои ключи" correct when users have keys on different servers.
    """
    clients_db = load_clients_db()

    servers = getattr(config, "SERVERS", {}) or {}
    enabled_server_keys = [k for k, s in servers.items() if s.get("enabled", True)]
    if not enabled_server_keys:
        return clients_db

    # Ensure older entries have server_key
    default_key = getattr(config, "DEFAULT_SERVER_KEY", "us1")
    changed = False
    for uuid, data in clients_db.items():
        if data.get("user_id") == user_id and not data.get("server_key"):
            data["server_key"] = default_key
            changed = True

    def _fetch(server_key: str):
        conf = get_server_conf(server_key)
        inbound_id = int(conf.get("inbound_id") or config.INBOUND_ID)
        c = get_api_client_for_server(server_key)
        return server_key, c.get_inbound_clients(inbound_id)

    results = await asyncio.gather(*[asyncio.to_thread(_fetch, k) for k in enabled_server_keys], return_exceptions=True)

    for res in results:
        if isinstance(res, Exception):
            continue
        server_key, panel_clients = res
        if panel_clients is None:
            continue

        panel_by_email = {cl.get('email'): cl for cl in panel_clients if isinstance(cl, dict) and cl.get('email')}
        panel_emails = set(panel_by_email.keys())

        # Remove local keys for this server that no longer exist
        for uuid, data in list(clients_db.items()):
            if data.get('user_id') != user_id:
                continue
            if data.get('server_key') != server_key:
                continue
            email = data.get('email')
            if email and email not in panel_emails:
                del clients_db[uuid]
                changed = True

        # Update local keys for this server
        for uuid, data in clients_db.items():
            if data.get('user_id') != user_id:
                continue
            if data.get('server_key') != server_key:
                continue
            email = data.get('email')
            panel = panel_by_email.get(email)
            if not panel:
                continue
            expiry_ms = int(panel.get('expiryTime') or 0)
            enable = panel.get('enable', True)
            data['is_active'] = enable
            data['expiry_timestamp'] = int(expiry_ms / 1000) if expiry_ms else 0
            changed = True

    if changed:
        save_clients_db(clients_db)

    return clients_db

async def my_keys_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    keyboard = []
    logger.info(f"User {user_id} pressed my_keys")
    await safe_answer(query, "Синхронизируем подписку...")

    if db_compat.is_database_enabled():
        state = await asyncio.to_thread(get_subscription_state, user_id)
        if not state or not state.get("subscription"):
            keyboard.append([InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)])
            await smart_edit_message(query, "У вас нет активной подписки\\.", reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
            return

        subscription = state["subscription"]
        provider_account = state.get("provider_account") or {}
        usage = state.get("usage") or {}
        locations = state.get("locations") or []
        used_bytes = int(usage.get("used_bytes") or 0)
        total_bytes = int(usage.get("total_bytes") or 0)
        expiry_str = format_expiry_time(usage.get("expiry_timestamp") or subscription.get("ends_at_ts"))
        text_lines = [
            "📡 *Моя подписка*",
            "",
            f"Статус: *{escape_markdown_v2(subscription.get('bundle_name') or PLAN_NAME)}*",
            f"Провайдер: *{escape_markdown_v2(subscription.get('provider_backend') or 'unknown')}*",
            f"Устройств: *{escape_markdown_v2(str(subscription.get('device_limit') or 1))}*",
            f"Истекает: *{escape_markdown_v2(expiry_str)}*",
            f"Трафик: *{escape_markdown_v2(format_bytes(used_bytes))}* / *{escape_markdown_v2(format_bytes(total_bytes) if total_bytes > 0 else 'Безлимит')}*",
            "",
            "*Доступные локации:*",
        ]
        for item in locations:
            prefix = "🛡 " if item.get("anti_block") else "• "
            text_lines.append(f"{prefix}{escape_markdown_v2(item.get('name', 'Unknown'))}")
        subscription_url = subscription.get("connection_url") or provider_account.get("subscription_url")
        if subscription_url:
            text_lines.extend(
                [
                    "",
                    "*Subscription URL:*",
                    f"`{escape_markdown_v2(subscription_url)}`",
                ]
            )

        compat_keys = load_clients_db()
        primary_key_uuid = None
        for key_uuid, data in compat_keys.items():
            if data.get("user_id") == user_id and data.get("is_active", True):
                primary_key_uuid = key_uuid
                break

        if primary_key_uuid:
            keyboard.append([InlineKeyboardButton("📋 Показать URL", callback_data=f"{CALLBACK_SHOW_KEY_PREFIX}{primary_key_uuid}")])
            keyboard.append([InlineKeyboardButton("🔄 Продлить", callback_data=f"{CALLBACK_RENEW_PREFIX}{primary_key_uuid}")])
        keyboard.append([InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)])
        await smart_edit_message(query, "\n".join(text_lines), reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
        return

    # Sync keys with panels across all servers before displaying
    clients_db = await sync_user_keys_with_panel(user_id)

    user_keys = [(uuid, data) for uuid, data in clients_db.items() if data.get('user_id') == user_id and data.get('is_active', True)]
    user_keys.sort(key=lambda x: x[1].get('created_at', 0), reverse=True)

    if not user_keys:
        text = "У вас нет активных ключей\\."
        keyboard.append([InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)])
        await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard))
        return

    text = "🔑 *Ваши ключи:*\n\nНажмите на ключ, чтобы открыть действия\.\n\n"

    for idx, (uuid, data) in enumerate(user_keys, 1):
        tier_id = data.get('tier_id', 'Unknown')
        label = config.SUBSCRIPTION_TIERS.get(tier_id, {}).get('label', PLAN_NAME if tier_id == PLAN_TIER_ID else tier_id)
        if data.get('is_test'):
            label = "Тест"

        server_key = data.get('server_key') or getattr(config, "DEFAULT_SERVER_KEY", "us1")
        server_name = get_server_conf(server_key).get('name', server_key)
        # Short badge like "🇺🇸№1" / "🇳🇱№2"
        server_badge = server_name.split(' ', 1)[-1]

        expiry = format_expiry_time(data.get('expiry_timestamp'))
        line = f"{idx}\\. {escape_markdown_v2(server_badge)} {escape_markdown_v2(label)}"
        text += f"{line}\n"

        keyboard.append([
            InlineKeyboardButton(f"🔑 {idx}", callback_data=f"{CALLBACK_KEY_SELECT_PREFIX}{uuid}"),
            InlineKeyboardButton("❌", callback_data=f"{CALLBACK_DELETE_PREFIX}{uuid}"),
        ])

    keyboard.append([InlineKeyboardButton("🗑 Удалить все ключи", callback_data=CALLBACK_DELETE_ALL)])
    keyboard.append([InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)])
    await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)

async def key_select_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    client_uuid = query.data.split(CALLBACK_KEY_SELECT_PREFIX, 1)[1]
    clients_db = load_clients_db()

    if client_uuid not in clients_db or clients_db[client_uuid].get('user_id') != user_id:
        await safe_answer(query, "Не ваш ключ\.")
        return

    data = clients_db[client_uuid]
    tier_id = data.get('tier_id', 'Unknown')
    label = config.SUBSCRIPTION_TIERS.get(tier_id, {}).get('label', PLAN_NAME if tier_id == PLAN_TIER_ID else tier_id)
    if data.get('is_test'):
        label = "Тест"

    server_key = data.get('server_key') or getattr(config, "DEFAULT_SERVER_KEY", "us1")
    server_name = get_server_conf(server_key).get('name', server_key)
    expiry = format_expiry_time(data.get('expiry_timestamp'))

    text = (
        f"🔑 *Ключ*\n\n"
        f"Сервер: *{escape_markdown_v2(server_name)}*\n"
        f"Тариф: *{escape_markdown_v2(label)}*\n"
        f"Истекает: *{escape_markdown_v2(expiry)}*\n\n"
        f"Выберите действие:"
    )

    keyboard = [
        [InlineKeyboardButton("👀 Показать ключ", callback_data=f"{CALLBACK_SHOW_KEY_PREFIX}{client_uuid}")],
        [InlineKeyboardButton("📊 Трафик", callback_data=f"{CALLBACK_USAGE_PREFIX}{client_uuid}")],
        [InlineKeyboardButton("🔄 Продлить", callback_data=f"{CALLBACK_RENEW_PREFIX}{client_uuid}")],
        [InlineKeyboardButton("🗑 Удалить", callback_data=f"{CALLBACK_DELETE_PREFIX}{client_uuid}")],
        [InlineKeyboardButton("🔙 Назад к ключам", callback_data=CALLBACK_MY_KEYS)],
    ]

    await safe_answer(query)
    await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)


async def show_key_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed show_key")
    client_uuid = query.data.split(CALLBACK_SHOW_KEY_PREFIX)[1]
    clients_db = load_clients_db()
    if client_uuid not in clients_db or clients_db[client_uuid].get('user_id') != user_id:
        await safe_answer(query, "Не ваш ключ\\.")
        return

    data = clients_db[client_uuid]
    subscription_url = (data.get('subscription_url') or (data.get('extra_data') or {}).get('subscription_url') or {})
    if isinstance(subscription_url, str) and subscription_url:
        qr_image = generate_qr_code(subscription_url)
        text = (
            f"✅ Ваша подписка активна\\.\n\n"
            f"*Subscription URL:*\n`{escape_markdown_v2(subscription_url)}`\n\n"
            f"Импортируйте ссылку в клиент или отсканируйте QR\\."
        )
        keyboard = [[InlineKeyboardButton("📡 Моя подписка", callback_data=CALLBACK_MY_KEYS)]]
        if qr_image:
            await safe_send_photo(context.bot, chat_id=query.message.chat_id, photo=qr_image, caption="QR для подписки")
        await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
        await safe_answer(query, "Subscription URL отправлен\\.")
        return

    server_key = data.get('server_key') or get_user_server_key(user_id)
    server_conf = get_server_conf(server_key)
    inbound_id = int(server_conf.get("inbound_id") or config.INBOUND_ID)
    client = get_api_client_for_server(server_key)

    # Quick sanity check that inbound is reachable
    response = client.get_inbound(inbound_id)
    if not response or response.status_code != 200:
        await safe_answer(query, "Ошибка сервера\\.")
        return

    plan_label = config.SUBSCRIPTION_TIERS.get(data['tier_id'], {}).get('label', PLAN_NAME)
    await send_key_to_user(context, user_id, query.message.chat_id, client_uuid, data['email'], plan_label)
    await safe_answer(query, "Ключ отправлен\\.")

async def delete_key_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed delete")
    client_uuid = query.data.split(CALLBACK_DELETE_PREFIX)[1]
    clients_db = load_clients_db()
    if client_uuid not in clients_db or clients_db[client_uuid].get('user_id') != user_id:
        await safe_answer(query, "Не ваш ключ.")
        return ConversationHandler.END
    data = clients_db[client_uuid]
    now = int(time.time())
    if data.get('is_test') and data.get('expiry_timestamp', 0) > now:
        await safe_answer(query, "Нельзя удалить активный тестовый ключ.")
        return ConversationHandler.END
    text = "Вы уверены, что хотите удалить этот ключ?"
    keyboard = [[InlineKeyboardButton("Да, удалить", callback_data=f"{CALLBACK_CONFIRM_DELETE_PREFIX}{client_uuid}"),
                 InlineKeyboardButton("Отмена", callback_data=CALLBACK_CANCEL_DELETE)]]
    await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
    return CONFIRM_DELETE

async def confirm_delete_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user_id = update.effective_user.id
    try:
        client_uuid = query.data.split(CALLBACK_CONFIRM_DELETE_PREFIX)[1]
    except IndexError:
        logger.error(f"Invalid callback data for delete: {query.data}")
        await safe_answer(query, "Ошибка в запросе.")
        return ConversationHandler.END

    clients_db = load_clients_db()
    if client_uuid not in clients_db or clients_db[client_uuid].get('user_id') != user_id:
        await safe_answer(query, "Не ваш ключ.")
        return ConversationHandler.END

    data = clients_db[client_uuid]

    # IMPORTANT: delete must be executed on the panel where THIS key was created,
    # not on the user's currently selected server.
    server_key = data.get('server_key') or get_user_server_key(user_id)
    server_conf = get_server_conf(server_key)
    inbound_id = int(server_conf.get('inbound_id') or config.INBOUND_ID)
    client = get_api_client_for_server(server_key)

    response = None
    try:
        response = client.delete_client(inbound_id, client_uuid)
        ok = bool(response) and response.status_code == 200
        if ok:
            try:
                ok = bool((response.json() or {}).get('success', True))
            except Exception:
                ok = True
    except Exception as e:
        logger.error(f"Failed to delete client {client_uuid} on server={server_key} inbound={inbound_id}: {e}")
        ok = False

    if ok:
        data['is_active'] = False
        save_clients_db(clients_db)
        text = "✅ Ключ удален\\."
        await smart_edit_message(query, text, parse_mode=ParseMode.MARKDOWN_V2)
        await my_keys_command(update, context)
    else:
        body = None
        try:
            body = response.text if response is not None else None
        except Exception:
            body = None
        logger.error(f"Delete failed for client {client_uuid} on server={server_key} inbound={inbound_id}; status={getattr(response,'status_code',None)} body={body!r}")
        text = "❌ Ошибка удаления ключа\\."
        await smart_edit_message(query, text, parse_mode=ParseMode.MARKDOWN_V2)

    return ConversationHandler.END

async def delete_all_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed delete_all")
    clients_db = load_clients_db()
    user_keys = [uuid for uuid, data in clients_db.items() if data.get('user_id') == user_id and data.get('is_active', True)]
    if not user_keys:
        await safe_answer(query, "Нет ключей для удаления")
        return ConversationHandler.END
    text = "Вы уверены, что хотите удалить ВСЕ ключи\\?"
    keyboard = [[InlineKeyboardButton("Удалить все", callback_data=CALLBACK_CONFIRM_DELETE_ALL),
                 InlineKeyboardButton("Отмена", callback_data=CALLBACK_CANCEL_DELETE_ALL)]]
    await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
    return CONFIRM_DELETE

async def confirm_delete_all_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user_id = query.from_user.id
    await safe_answer(query, "Удаляю…")

    clients_db = load_clients_db()
    now = int(time.time())

    # Delete all non-test keys (or expired tests) across ALL servers.
    user_keys_to_delete = [
        uuid for uuid, data in clients_db.items()
        if data.get('user_id') == user_id
        and data.get('is_active', True)
        and not (data.get('is_test') and data.get('expiry_timestamp', 0) > now)
    ]

    if not user_keys_to_delete:
        await smart_edit_message(query, "Нет ключей для удаления\.", parse_mode=ParseMode.MARKDOWN_V2)
        await asyncio.sleep(1)
        await my_keys_command(update, context)
        return ConversationHandler.END

    text = "Удаление ключей\.\.\. Пожалуйста\, подождите\."
    await smart_edit_message(query, text, parse_mode=ParseMode.MARKDOWN_V2)

    deleted_count = 0
    failed_count = 0

    # Group keys by server_key so we delete from the correct panel/inbound.
    by_server: dict[str, list[str]] = {}
    for client_uuid in user_keys_to_delete:
        sk = clients_db.get(client_uuid, {}).get('server_key') or get_user_server_key(user_id)
        by_server.setdefault(sk, []).append(client_uuid)

    for server_key, uuids in by_server.items():
        server_conf = get_server_conf(server_key)
        inbound_id = int(server_conf.get('inbound_id') or config.INBOUND_ID)
        client = get_api_client_for_server(server_key)

        for client_uuid in uuids:
            try:
                resp = client.delete_client(inbound_id, client_uuid)
                ok = bool(resp) and resp.status_code == 200
                if ok:
                    try:
                        ok = bool((resp.json() or {}).get('success', True))
                    except Exception:
                        ok = True
                if ok:
                    clients_db[client_uuid]['is_active'] = False
                    deleted_count += 1
                else:
                    failed_count += 1
            except Exception:
                failed_count += 1

    save_clients_db(clients_db)

    keyboard = [[InlineKeyboardButton("🔑 Мои ключи", callback_data=CALLBACK_MY_KEYS), InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]
    text = f"Операция завершена\\.\\nУспешно удалено: {deleted_count}\\nНе удалось удалить: {failed_count}"
    await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
    return ConversationHandler.END

async def cancel_delete_all_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await my_keys_command(update, context)
    return ConversationHandler.END

async def cancel_delete_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await my_keys_command(update, context)
    return ConversationHandler.END

async def key_usage_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed usage")
    client_uuid = query.data.split(CALLBACK_USAGE_PREFIX)[1]
    clients_db = load_clients_db()
    if client_uuid not in clients_db or clients_db[client_uuid].get('user_id') != user_id:
        await safe_answer(query, "Не ваш ключ\\.")
        return
    data = clients_db[client_uuid]
    server_key = data.get('server_key') or get_user_server_key(user_id)
    server_conf = get_server_conf(server_key)
    inbound_id = int(server_conf.get("inbound_id") or config.INBOUND_ID)
    client = get_api_client_for_server(server_key)
    response = client.get_client_traffics(data['email'])
    if not response or response.status_code != 200:
        text = "Не удалось получить данные о трафике\\."
        await smart_edit_message(query, text, parse_mode=ParseMode.MARKDOWN_V2)
        return
    try:
        stats = response.json().get('obj')
        used_bytes = stats.get('up', 0) + stats.get('down', 0)
        limit_bytes = stats.get('total', 0)
        expiry = stats.get('expiryTime', 0) / 1000
        percent = (used_bytes / limit_bytes * 100) if limit_bytes > 0 else 0
        bar = '█' * int(percent / 10) + '░' * (10 - int(percent / 10))
        used = format_bytes(used_bytes)
        limit = format_bytes(limit_bytes) if limit_bytes > 0 else 'Безлимит'
        expiry_str = format_expiry_time(expiry)
        if limit_bytes > 0:
            text = (f"📊 *Трафик для ключа*\n\n"
                    f"Использовано: *{escape_markdown_v2(used)}* из *{escape_markdown_v2(limit)}*\n"
                    f"\\[{escape_markdown_v2(bar)}\\] {escape_markdown_v2(f'{percent:.1f}')}\\%\n\n"
                    f"Истекает: *{escape_markdown_v2(expiry_str)}*")
        else:
            text = (f"📊 *Трафик для ключа*\n\n"
                    f"Использовано: *{escape_markdown_v2(used)}*\n"
                    f"Лимит: *Безлимит*\n\n"
                    f"Истекает: *{escape_markdown_v2(expiry_str)}*")
        keyboard = [[InlineKeyboardButton("🔙 Назад к ключам", callback_data=CALLBACK_MY_KEYS)]]
        await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
    except (json.JSONDecodeError, AttributeError, TypeError) as e:
        logger.error(f"Error parsing usage stats for {data['email']}: {e}")
        text = "Ошибка при обработке данных о трафике\\."
        await smart_edit_message(query, text, parse_mode=ParseMode.MARKDOWN_V2)

async def top_up_select_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await safe_answer(query)
    keyboard = [[InlineKeyboardButton("🔙 Назад к ключам", callback_data=CALLBACK_MY_KEYS)]]
    await smart_edit_message(query, "Докупка трафика отключена в новой модели подписки\\. Теперь доступ продаётся только по сроку действия\\.", reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
    return ConversationHandler.END

async def top_up_amount_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await safe_answer(query)
    await smart_edit_message(query, "Докупка трафика больше не поддерживается\\.", parse_mode=ParseMode.MARKDOWN_V2)
    return ConversationHandler.END

async def renew_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed renew")
    client_uuid = query.data.split(CALLBACK_RENEW_PREFIX)[1]
    clients_db = load_clients_db()
    if client_uuid not in clients_db or clients_db[client_uuid].get('user_id') != user_id:
        await safe_answer(query, "Не ваш ключ\\.")
        return ConversationHandler.END
    context.user_data['renew_uuid'] = client_uuid
    keyboard = [
        [InlineKeyboardButton(f"{format_duration_label(i)} — {get_plan_option(i).price_rub}₽", callback_data=f"{CALLBACK_RENEW_DURATION_PREFIX}{i}")]
        for i in allowed_durations()
    ]
    keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data=CALLBACK_MY_KEYS)])
    await smart_edit_message(query, "Выберите срок продления:", reply_markup=InlineKeyboardMarkup(keyboard))
    return SELECTING_RENEW_DURATION

async def select_renew_duration(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    duration_months = int(query.data.split(CALLBACK_RENEW_DURATION_PREFIX)[1])
    client_uuid = context.user_data.get('renew_uuid')
    if not client_uuid:
        text = "Ошибка: ключ не выбран\\."
        await smart_edit_message(query, text, parse_mode=ParseMode.MARKDOWN_V2)
        return ConversationHandler.END
    user = update.effective_user
    clients_db = load_clients_db()
    settings = get_settings()
    order = await asyncio.to_thread(
        create_payment_order,
        user.id,
        user.username,
        user.first_name,
        query.message.chat_id,
        None,
        duration_months,
        "renew",
        client_uuid,
        "telegram",
        settings.paid_bundle_code,
        settings.provider_backend,
        settings.paid_device_limit,
    )
    option = get_plan_option(duration_months)
    lines = [
        f"Ваш заказ на продление: {duration_months} мес\\.",
        f"Сумма: `{option.price_rub}₽`",
        "",
    ]
    if getattr(order, "payment_url", None):
        lines.append(f"[Перейти к оплате]({escape_markdown_v2(order.payment_url)})")
    else:
        lines.append("Ссылка на оплату пока недоступна\\. Проверьте настройки YooKassa на сервере\\.")
    await smart_edit_message(query, "\n".join(lines), parse_mode=ParseMode.MARKDOWN_V2, disable_web_page_preview=True)
    return WAITING_PAYMENT_CONFIRMATION

async def admin_approve_payment(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query.from_user.id not in config.ADMIN_TELEGRAM_IDS:
        await safe_answer(query, "Недостаточно прав\\.", show_alert=True)
        return

    # Always answer callback quickly to avoid "hanging" UI.
    await safe_answer(query, "Ок, обрабатываю…")

    request_id = query.data.split(CALLBACK_ADMIN_APPROVE)[1]
    pending_payments = load_pending_payments()

    if request_id not in pending_payments:
        # Likely double-tap or already processed by another admin.
        try:
            await query.edit_message_text("Запрос не найден или уже обработан\\.")
        except BadRequest as e:
            if "Message is not modified" not in str(e):
                logger.error(f"Failed to edit admin message for missing request: {e}")
        return
        
    payment_data = pending_payments.pop(request_id)
    save_pending_payments(pending_payments)

    user_id = payment_data['user_id']
    chat_id = payment_data['chat_id']
    username = payment_data.get('username')
    first_name = payment_data.get('first_name')
    username_str = f"@{username}" if username else f"ID {user_id}"

    # Use the server that was selected when the request was created (or current default).
    server_key = payment_data.get("server_key") or get_user_server_key(user_id)
    server_conf = get_server_conf(server_key)
    inbound_id = int(server_conf.get("inbound_id") or config.INBOUND_ID)
    client = get_api_client_for_server(server_key)
    
    if payment_data['type'] == 'subscription':
        user = query.from_user
        user_username = username if username else f"user{user_id}"
        client_uuid = str(uuid.uuid4())
        clients_db = load_clients_db()
        user_keys = [data for data in clients_db.values() if data.get('user_id') == user_id]
        num = len(user_keys) + 1
        # Email must be unique inside 3x-ui. Keep it human-readable but add randomness
        # to avoid collisions when local DB is empty/out-of-sync or requests race.
        email = f"{user_username}{num}-{secrets.token_hex(2)}"

        duration_months = payment_data['duration_months']
        tier_id = payment_data['tier_id']
        tier_details = config.SUBSCRIPTION_TIERS[tier_id]
        data_limit_gb = tier_details['data_limit_gb']
        
        expiry_date = datetime.now(timezone.utc) + relativedelta(months=duration_months)
        expiry_time_ms = int(expiry_date.timestamp() * 1000)
        
        response = client.add_client(inbound_id, email, client_uuid, expiry_time_ms, data_limit_gb)
        
        if response and response.json().get("success"):
            clients_db = load_clients_db()
            clients_db[client_uuid] = {
                "user_id": user_id,
                "email": email,
                "is_active": True,
                "server_key": server_key,
                "created_at": int(time.time()),
                "expiry_timestamp": int(expiry_date.timestamp()),
                "tier_id": tier_id,
                'reminders_sent': []
            }
            save_clients_db(clients_db)
            plan_label = f"{tier_details['label']} - {duration_months} мес."
            await send_key_to_user(context, user_id, chat_id, client_uuid, email, plan_label)

            # Accounting
            add_ledger_entry({
                "type": "subscription",
                "request_id": request_id,
                "user_id": user_id,
                "username": username,
                "tier_id": tier_id,
                "duration_months": duration_months,
                "server_key": server_key,
                "amount_rub": int(payment_data.get("price_rub") or 0),
                "amount_kzt": int(payment_data.get("price_kzt") or 0),
                "amount_cny": int(payment_data.get("price_cny") or 0),
                "client_uuid": client_uuid,
                "email": email,
            })

            try:
                await query.edit_message_text(f"✅ Запрос {request_id} одобрен. Ключ отправлен пользователю {username_str}.")
            except BadRequest as e:
                if "Message is not modified" not in str(e):
                    logger.error(f"Failed to edit approve message: {e}")
            
            # Referral bonus
            referrals_db = load_referrals_db()
            user_str = str(user_id)
            if user_str in referrals_db and not referrals_db[user_str].get('has_purchased', False):
                referrals_db[user_str]['has_purchased'] = True
                save_referrals_db(referrals_db)
                referrer_id = referrals_db[user_str]['referrer_id']
                clients_db = load_clients_db()
                referrer_keys = [(u, d) for u, d in clients_db.items() if d.get('user_id') == referrer_id and d.get('is_active', True)]
                if referrer_keys:
                    latest_uuid, latest_data = max(referrer_keys, key=lambda x: x[1].get('created_at', 0))
                    current_expiry = datetime.fromtimestamp(latest_data['expiry_timestamp'], timezone.utc)
                    new_expiry = current_expiry + timedelta(days=config.REFERRAL_BONUS_DAYS)
                    new_expiry_ms = int(new_expiry.timestamp() * 1000)
                    email_ref = latest_data['email']
                    ref_client, ref_server_conf, ref_inbound_id = get_client_and_conf_for_user(referrer_id)
                    resp_traffic = ref_client.get_client_traffics(email_ref)
                    if resp_traffic and resp_traffic.json().get('obj'):
                        stats = resp_traffic.json()['obj']
                        total_gb = stats['total'] // (1024 ** 3)
                        update_resp = ref_client.update_client(ref_inbound_id, latest_uuid, email_ref, new_expiry_ms, total_gb)
                        if update_resp and update_resp.json().get("success"):
                            latest_data['expiry_timestamp'] = int(new_expiry.timestamp())
                            save_clients_db(clients_db)
                            await safe_send_message(context.bot, referrer_id, f"🎉 Ваш друг совершил покупку! Вы получаете {config.REFERRAL_BONUS_DAYS} дней бонуса на подписку.")
        else:
            await query.edit_message_text(f"❌ Ошибка создания клиента для {username_str}. Ответ API: {response.text if response else 'No response'}")
    elif payment_data['type'] == 'top_up':
        client_uuid = payment_data['uuid']
        add_gb = payment_data['add_gb']
        clients_db = load_clients_db()
        if client_uuid not in clients_db:
            await query.edit_message_text("Ключ не найден.")
            return
        data = clients_db[client_uuid]
        email = data['email']
        resp_traffic = client.get_client_traffics(email)
        if resp_traffic and resp_traffic.json().get('obj'):
            stats = resp_traffic.json()['obj']
            new_total_gb = (stats['total'] // (1024 ** 3)) + add_gb
            expiry_ms = stats['expiryTime']
            enable = stats['enable']
            update_resp = client.update_client(inbound_id, client_uuid, email, expiry_ms, new_total_gb, enable)
            if update_resp and update_resp.json().get("success"):
                # Accounting
                add_ledger_entry({
                    "type": "top_up",
                    "request_id": request_id,
                    "user_id": user_id,
                    "username": username,
                    "server_key": server_key,
                    "client_uuid": client_uuid,
                    "email": email,
                    "add_gb": add_gb,
                    "amount_rub": int(payment_data.get("price_rub") or 0),
                    "amount_kzt": int(payment_data.get("price_kzt") or 0),
                    "amount_cny": int(payment_data.get("price_cny") or 0),
                })

                await safe_send_message(context.bot, chat_id, f"✅ Ваш трафик увеличен на {add_gb} ГБ!")
                await query.edit_message_text(f"✅ Top-up approved for {username_str}.")
            else:
                await query.edit_message_text("❌ Ошибка обновления трафика.")
        else:
            await query.edit_message_text("❌ Ошибка получения текущих данных.")
    elif payment_data['type'] == 'renew':
        client_uuid = payment_data['uuid']
        duration_months = payment_data['duration_months']
        clients_db = load_clients_db()
        if client_uuid not in clients_db:
            await query.edit_message_text("Ключ не найден.")
            return
        data = clients_db[client_uuid]
        email = data['email']
        resp_traffic = client.get_client_traffics(email)
        if resp_traffic and resp_traffic.json().get('obj'):
            stats = resp_traffic.json()['obj']
            current_expiry_ms = stats['expiryTime']
            current_expiry_dt = datetime.fromtimestamp(current_expiry_ms / 1000, timezone.utc)
            new_expiry_dt = current_expiry_dt + relativedelta(months=duration_months)
            new_expiry_ms = int(new_expiry_dt.timestamp() * 1000)
            total_gb = stats['total'] // (1024 ** 3)
            enable = stats['enable']
            update_resp = client.update_client(inbound_id, client_uuid, email, new_expiry_ms, total_gb, enable)
            if update_resp and update_resp.json().get("success"):
                data['expiry_timestamp'] = int(new_expiry_dt.timestamp())
                save_clients_db(clients_db)

                # Accounting
                add_ledger_entry({
                    "type": "renew",
                    "request_id": request_id,
                    "user_id": user_id,
                    "username": username,
                    "server_key": server_key,
                    "client_uuid": client_uuid,
                    "email": email,
                    "duration_months": duration_months,
                    "amount_rub": int(payment_data.get("price_rub") or 0),
                    "amount_kzt": int(payment_data.get("price_kzt") or 0),
                    "amount_cny": int(payment_data.get("price_cny") or 0),
                })

                await safe_send_message(context.bot, chat_id, f"✅ Ваша подписка продлена на {duration_months} месяцев!")
                await query.edit_message_text(f"✅ Renew approved for {username_str}.")
            else:
                await query.edit_message_text("❌ Ошибка продления подписки.")
        else:
            await query.edit_message_text("❌ Ошибка получения текущих данных.")

async def admin_reject_payment(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query.from_user.id not in config.ADMIN_TELEGRAM_IDS:
        await safe_answer(query, "Недостаточно прав.", show_alert=True)
        return
    request_id = query.data.split(CALLBACK_ADMIN_REJECT)[1]
    pending_payments = load_pending_payments()
    if request_id in pending_payments:
        payment_data = pending_payments.pop(request_id)
        save_pending_payments(pending_payments)
        username = payment_data.get('username')
        user_id = payment_data['user_id']
        username_str = f"@{username}" if username else f"ID {user_id}"
        await safe_send_message(context.bot, payment_data['chat_id'], "❌ Ваш запрос на оплату отклонен.")
        await query.edit_message_text(f"❌ Запрос {request_id} отклонен для пользователя {username_str}.")
    else:
        await query.edit_message_text("Запрос не найден или уже обработан.")

async def admin_menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    if not is_admin(user_id):
        return

    text = (
        "🛠 Админ-меню\n"
        "Команды:\n"
        "- /user <telegram_id> — показать ключи и последние операции\n"
        "- /key <uuid> — управление ключом (продлить/трафик/disable/delete)\n"
        "- /report [YYYY-MM] — отчёт по бухгалтерии (месяц, по умолчанию текущий)\n"
        "- /backup — архив базы (без config.py/venv)\n"
    )
    await safe_send_message(context.bot, chat_id=update.effective_chat.id, text=text)


async def admin_user_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        await safe_send_message(context.bot, chat_id=update.effective_chat.id, text="Использование: /user <telegram_id>")
        return

    try:
        target_user_id = int(context.args[0])
    except Exception:
        await safe_send_message(context.bot, chat_id=update.effective_chat.id, text="Неверный user_id")
        return

    clients_db = load_clients_db()
    keys = [(u, d) for u, d in clients_db.items() if int(d.get('user_id') or 0) == target_user_id]
    keys.sort(key=lambda x: int(x[1].get('created_at') or 0), reverse=True)

    lines = [f"👤 User {target_user_id}", ""]
    if not keys:
        lines.append("Ключей в локальной базе не найдено.")
    else:
        lines.append(f"Ключей: {len(keys)}")
        for uuid_, d in keys[:20]:
            sk = d.get('server_key') or 'unknown'
            badge = (get_server_conf(sk).get('name', sk).split(' ', 1)[-1]) if sk else 'unknown'
            exp = d.get('expiry_timestamp')
            exp_str = format_expiry_time(exp)
            tier = d.get('tier_id') or 'n/a'
            active = d.get('is_active', True)
            lines.append(f"- {badge} {uuid_} | tier={tier} | active={active} | exp={exp_str}")

    lines.append("")
    lines.append("🧾 Последние операции (ledger):")
    entries = ledger_entries_for_user(target_user_id, limit=15)
    if not entries:
        lines.append("- нет")
    else:
        for e in entries:
            ts = int(e.get('ts') or 0)
            dt = datetime.fromtimestamp(ts, tz=timezone.utc).strftime('%Y-%m-%d') if ts else 'n/a'
            t = e.get('type')
            rub = int(e.get('amount_rub') or 0)
            sk = e.get('server_key') or 'unknown'
            lines.append(f"- {dt} {t} {rub}₽ server={sk} uuid={e.get('client_uuid')}")

    await safe_send_message(context.bot, chat_id=update.effective_chat.id, text="\n".join(lines))


async def admin_key_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        await safe_send_message(context.bot, chat_id=update.effective_chat.id, text="Использование: /key <uuid>")
        return

    client_uuid = context.args[0].strip()
    clients_db = load_clients_db()
    if client_uuid not in clients_db:
        await safe_send_message(context.bot, chat_id=update.effective_chat.id, text="Ключ не найден в локальной базе")
        return

    d = clients_db[client_uuid]
    sk = d.get('server_key') or get_user_server_key(int(d.get('user_id') or 0))
    badge = (get_server_conf(sk).get('name', sk).split(' ', 1)[-1])
    exp_str = format_expiry_time(d.get('expiry_timestamp'))

    text = (
        f"🔑 Key: {client_uuid}\n"
        f"User: {d.get('user_id')}\n"
        f"Server: {badge} ({sk})\n"
        f"Email: {d.get('email')}\n"
        f"Tier: {d.get('tier_id')}\n"
        f"Active: {d.get('is_active', True)}\n"
        f"Expiry: {exp_str}\n"
    )

    keyboard = [
        [InlineKeyboardButton("➕ продлить +30д", callback_data=f"{CALLBACK_ADMIN_KEYACT_PREFIX}extend30_{client_uuid}"),
         InlineKeyboardButton("➕ продлить +7д", callback_data=f"{CALLBACK_ADMIN_KEYACT_PREFIX}extend7_{client_uuid}")],
        [InlineKeyboardButton("➕ трафик +50GB", callback_data=f"{CALLBACK_ADMIN_KEYACT_PREFIX}add50_{client_uuid}"),
         InlineKeyboardButton("⛔ disable", callback_data=f"{CALLBACK_ADMIN_KEYACT_PREFIX}disable_{client_uuid}")],
        [InlineKeyboardButton("🗑 delete", callback_data=f"{CALLBACK_ADMIN_KEYACT_PREFIX}delete_{client_uuid}")],
    ]

    await safe_send_message(context.bot, chat_id=update.effective_chat.id, text=text, reply_markup=InlineKeyboardMarkup(keyboard))


async def admin_keyact_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not is_admin(query.from_user.id):
        await safe_answer(query, "Нет прав", show_alert=True)
        return

    data = query.data[len(CALLBACK_ADMIN_KEYACT_PREFIX):]
    try:
        action, client_uuid = data.split("_", 1)
    except Exception:
        await safe_answer(query, "Ошибка запроса")
        return

    clients_db = load_clients_db()
    if client_uuid not in clients_db:
        await safe_answer(query, "Ключ не найден")
        return

    key_data = clients_db[client_uuid]
    server_key = key_data.get('server_key') or get_user_server_key(int(key_data.get('user_id') or 0))
    server_conf = get_server_conf(server_key)
    inbound_id = int(server_conf.get('inbound_id') or config.INBOUND_ID)
    client = get_api_client_for_server(server_key)

    await safe_answer(query, "Ок, делаю…")

    # Load current stats from panel for authoritative values
    email = key_data.get('email')
    resp = client.get_client_traffics(email)
    stats = None
    if resp and (resp.json() or {}).get('obj'):
        stats = resp.json()['obj']

    try:
        if action.startswith('extend'):
            days = 30 if action == 'extend30' else 7
            if not stats:
                raise RuntimeError('No traffic stats')
            current_expiry_ms = int(stats.get('expiryTime') or 0)
            cur_dt = datetime.fromtimestamp(current_expiry_ms / 1000, timezone.utc)
            new_dt = cur_dt + timedelta(days=days)
            new_ms = int(new_dt.timestamp() * 1000)
            total_gb = int(stats.get('total') or 0) // (1024 ** 3)
            enable = bool(stats.get('enable', True))
            upd = client.update_client(inbound_id, client_uuid, email, new_ms, total_gb, enable)
            ok = bool(upd) and (upd.json() or {}).get('success')
            if ok:
                key_data['expiry_timestamp'] = int(new_dt.timestamp())
                save_clients_db(clients_db)
                await smart_edit_message(query, f"✅ Продлено на {days} дней")
            else:
                await smart_edit_message(query, "❌ Не удалось продлить")
            return

        if action == 'add50':
            if not stats:
                raise RuntimeError('No traffic stats')
            current_expiry_ms = int(stats.get('expiryTime') or 0)
            total_gb = int(stats.get('total') or 0) // (1024 ** 3)
            enable = bool(stats.get('enable', True))
            new_total_gb = total_gb + 50
            upd = client.update_client(inbound_id, client_uuid, email, current_expiry_ms, new_total_gb, enable)
            ok = bool(upd) and (upd.json() or {}).get('success')
            if ok:
                await smart_edit_message(query, "✅ Трафик увеличен на 50GB")
            else:
                await smart_edit_message(query, "❌ Не удалось увеличить трафик")
            return

        if action == 'disable':
            if not stats:
                raise RuntimeError('No traffic stats')
            current_expiry_ms = int(stats.get('expiryTime') or 0)
            total_gb = int(stats.get('total') or 0) // (1024 ** 3)
            upd = client.update_client(inbound_id, client_uuid, email, current_expiry_ms, total_gb, enable=False)
            ok = bool(upd) and (upd.json() or {}).get('success')
            if ok:
                key_data['is_active'] = False
                save_clients_db(clients_db)
                await smart_edit_message(query, "✅ Отключено")
            else:
                await smart_edit_message(query, "❌ Не удалось отключить")
            return

        if action == 'delete':
            respd = client.delete_client(inbound_id, client_uuid)
            ok = bool(respd) and (respd.json() or {}).get('success')
            if ok:
                key_data['is_active'] = False
                save_clients_db(clients_db)
                await smart_edit_message(query, "✅ Удалено")
            else:
                await smart_edit_message(query, "❌ Не удалось удалить")
            return

        await smart_edit_message(query, "Неизвестное действие")

    except Exception as e:
        logger.error(f"Admin key action failed: {action} uuid={client_uuid}: {e}")
        await smart_edit_message(query, f"❌ Ошибка: {e}")


async def admin_report_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update.effective_user.id):
        return

    tz_name = getattr(config, 'MONTHLY_ADMIN_REPORT_TZ', 'Asia/Shanghai')
    if context.args:
        month_key = context.args[0].strip()
    else:
        now = datetime.now(ZoneInfo(tz_name))
        month_key = now.strftime('%Y-%m')

    report_text, report_json = build_monthly_admin_report(month_key, tz_name)
    txt_path, json_path = save_monthly_reports(month_key, report_text, report_json)

    await safe_send_message(context.bot, chat_id=update.effective_chat.id, text=report_text)
    await safe_send_document(context.bot, chat_id=update.effective_chat.id, document=txt_path, filename=os.path.basename(txt_path))


async def admin_backup_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update.effective_user.id):
        return

    base_dir = os.path.dirname(__file__)
    include_files = [
        os.path.join(base_dir, 'bot.py'),
        os.path.join(base_dir, getattr(config, 'CLIENTS_DB_FILE', 'clients_db_xui.json')),
        os.path.join(base_dir, getattr(config, 'PENDING_PAYMENTS_FILE', 'pending_payments_xui.json')),
        os.path.join(base_dir, 'user_db.json'),
        os.path.join(base_dir, getattr(config, 'REFERRALS_DB_FILE', 'referrals_db.json')),
        os.path.join(base_dir, getattr(config, 'ACCOUNTING_LEDGER_FILE', 'accounting_ledger.jsonl')),
    ]

    # Add all report .txt files
    rep_dir = accounting_reports_dir()
    report_txts = []
    try:
        for fn in os.listdir(rep_dir):
            if fn.endswith('.txt'):
                report_txts.append(os.path.join(rep_dir, fn))
    except Exception:
        pass

    include_files.extend(report_txts)

    ts = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')
    with tempfile.TemporaryDirectory() as td:
        out_path = os.path.join(td, f'vpn_bot_backup_{ts}.tar.gz')
        with tarfile.open(out_path, 'w:gz') as tar:
            for p in include_files:
                if not p or not os.path.exists(p):
                    continue
                arcname = os.path.relpath(p, base_dir)
                # Exclude secrets by design (config.py, venv)
                if arcname in ('config.py',) or arcname.startswith('venv/'):
                    continue
                tar.add(p, arcname=arcname)

        await safe_send_document(context.bot, chat_id=update.effective_chat.id, document=out_path, filename=os.path.basename(out_path))


async def error_handler_telegram(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error(f"Exception while handling an update: {context.error}", exc_info=context.error)

async def check_expiring_keys_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.info("Running job to check for expiring keys...")
    clients_db = load_clients_db()
    now_ts = int(time.time())
    for client_uuid, data in list(clients_db.items()):
        if not data.get("is_active") or data.get("expiry_timestamp") is None:
            continue
        time_left_seconds = data["expiry_timestamp"] - now_ts
        if time_left_seconds < 0:
            # Для истекших ключей: отключить в панели и установить expired_at, если не было
            email = data['email']
            server_key = data.get('server_key') or get_user_server_key(data['user_id'])
            server_conf = get_server_conf(server_key)
            inbound_id = int(server_conf.get('inbound_id') or config.INBOUND_ID)
            client = get_api_client_for_server(server_key)
            resp_traffic = client.get_client_traffics(email)
            if resp_traffic and resp_traffic.json().get('obj'):
                stats = resp_traffic.json()['obj']
                total_gb = stats['total'] // (1024 ** 3)
                expiry_ms = stats['expiryTime']
                client.update_client(inbound_id, client_uuid, email, expiry_ms, total_gb, enable=False)
                data['is_active'] = False
                if 'expired_at' not in data:
                    data['expired_at'] = now_ts
                logger.info(f"Disabled expired key {client_uuid} for user {data['user_id']}")
            # Проверка на удаление через 3 дня после истечения
            expired_at = data.get('expired_at', 0)
            if now_ts > expired_at + (3 * 86400):  # 3 days in seconds
                response = client.delete_client(inbound_id, client_uuid)
                if response and response.json().get("success"):
                    del clients_db[client_uuid]
                    logger.info(f"Automatically deleted expired key {client_uuid} for user {data['user_id']} after 3 days grace period")
            if data.get("is_test"):
                response = client.delete_client(inbound_id, client_uuid)
                if response and response.json().get("success"):
                    del clients_db[client_uuid]
                    logger.info(f"Automatically deleted expired test key {client_uuid} for user {data['user_id']}")
            continue
        # Инициализация флагов напоминаний, если нет
        if 'reminders_sent' not in data:
            data['reminders_sent'] = []
        for notice_days in config.RENEWAL_NOTICE_DAYS:
            notice_seconds = notice_days * 86400
            if time_left_seconds <= notice_seconds and notice_days not in data['reminders_sent'] and not data.get('is_test'):
                try:
                    user_id = data["user_id"]
                    tier_label = config.SUBSCRIPTION_TIERS.get(data['tier_id'], {}).get('label', 'Ваш ключ')
                    message = f"⚠️ {tier_label} истекает через {notice_days} дней. Продлите, чтобы не потерять доступ!"
                    keyboard = [[InlineKeyboardButton("🔄 Продлить", callback_data=f"{CALLBACK_RENEW_PREFIX}{client_uuid}")]]
                    await safe_send_message(context.bot, user_id, message, reply_markup=InlineKeyboardMarkup(keyboard))
                    data['reminders_sent'].append(notice_days)
                    logger.info(f"Sent {notice_days}-day renewal reminder to user {user_id} for key {client_uuid}")
                except Exception as e:
                    logger.error(f"Failed to send renewal reminder to user {data['user_id']}: {e}")
    save_clients_db(clients_db)


# =======================================================================================
# === Main Application Setup
# =======================================================================================
def main() -> None:
    """Starts the bot and registers all handlers."""
    if not all([config.TELEGRAM_BOT_TOKEN, config.ADMIN_TELEGRAM_IDS, config.XUI_PANEL_URL]):
        print("FATAL ERROR: Essential configuration variables are missing in config.py.")
        exit(1)

    application = Application.builder().token(config.TELEGRAM_BOT_TOKEN).build()

    # --- Conversation Handlers ---
    conv_handler = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(buy_command, pattern=f"^{CALLBACK_BUY_PREFIX}$"),
            CallbackQueryHandler(top_up_select_command, pattern=f"^{CALLBACK_TOP_UP_SELECT_PREFIX}"),
            CallbackQueryHandler(renew_command, pattern=f"^{CALLBACK_RENEW_PREFIX}"),
            CallbackQueryHandler(delete_all_command, pattern=f"^{CALLBACK_DELETE_ALL}$"),
            CallbackQueryHandler(delete_key_command, pattern=f"^{CALLBACK_DELETE_PREFIX}"),
        ],
        states={
            SELECTING_TIER: [
                CallbackQueryHandler(buy_server_select_command, pattern=f"^{CALLBACK_BUY_SERVER_PREFIX}"),
                CallbackQueryHandler(select_tier, pattern=f"^{CALLBACK_TIER_PREFIX}")
            ],
            SELECTING_DURATION: [CallbackQueryHandler(select_duration, pattern=f"^{CALLBACK_DURATION_PREFIX}")],
            SELECTING_TOP_UP: [CallbackQueryHandler(top_up_amount_command, pattern=f"^{CALLBACK_TOP_UP_AMOUNT_PREFIX}")],
            SELECTING_RENEW_DURATION: [CallbackQueryHandler(select_renew_duration, pattern=f"^{CALLBACK_RENEW_DURATION_PREFIX}")],
            WAITING_PAYMENT_CONFIRMATION: [CallbackQueryHandler(back_to_main_menu, pattern=f"^{CALLBACK_BACK_TO_MAIN}$")],
            CONFIRM_DELETE: [
                CallbackQueryHandler(confirm_delete_all_command, pattern=f"^{CALLBACK_CONFIRM_DELETE_ALL}$"),
                CallbackQueryHandler(confirm_delete_command, pattern=f"^{CALLBACK_CONFIRM_DELETE_PREFIX}"),
                CallbackQueryHandler(cancel_delete_all_command, pattern=f"^{CALLBACK_CANCEL_DELETE_ALL}$"),
                CallbackQueryHandler(cancel_delete_command, pattern=f"^{CALLBACK_CANCEL_DELETE}$")
            ],
        },
        fallbacks=[CommandHandler("start", start), CallbackQueryHandler(back_to_main_menu)],
    )

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CallbackQueryHandler(my_usage_command, pattern="^myusage$"))
    application.add_handler(CommandHandler("myusage", my_usage_command))

    # Admin convenience commands
    application.add_handler(CommandHandler("admin", admin_menu_command))
    application.add_handler(CommandHandler("user", admin_user_command))
    application.add_handler(CommandHandler("key", admin_key_command))
    application.add_handler(CommandHandler("report", admin_report_command))
    application.add_handler(CommandHandler("backup", admin_backup_command))
    application.add_handler(CallbackQueryHandler(admin_keyact_callback, pattern=f"^{CALLBACK_ADMIN_KEYACT_PREFIX}"))
    application.add_handler(CallbackQueryHandler(referral_command, pattern="^referral$"))
    application.add_handler(CommandHandler("referral", referral_command))
    application.add_handler(CallbackQueryHandler(status_command, pattern="^status$"))
    application.add_handler(CommandHandler("status", status_command))
    application.add_handler(CallbackQueryHandler(servers_command, pattern=f"^{CALLBACK_SERVERS}$"))
    application.add_handler(CallbackQueryHandler(server_select_command, pattern=f"^{CALLBACK_SERVER_SELECT_PREFIX}"))
    application.add_handler(CallbackQueryHandler(migrate_choose_key_command, pattern=f"^{CALLBACK_MIGRATE_KEY_PREFIX}"))
    application.add_handler(CallbackQueryHandler(migrate_to_server_command, pattern=f"^{CALLBACK_MIGRATE_TO_PREFIX}"))
    application.add_handler(CallbackQueryHandler(instructions_command, pattern=f"^{CALLBACK_INSTRUCTIONS}$"))
    application.add_handler(CallbackQueryHandler(back_to_main_menu, pattern=f"^{CALLBACK_BACK_TO_MAIN}$"))
    application.add_handler(CallbackQueryHandler(admin_approve_payment, pattern=f"^{CALLBACK_ADMIN_APPROVE}"))
    application.add_handler(CallbackQueryHandler(admin_reject_payment, pattern=f"^{CALLBACK_ADMIN_REJECT}"))
    application.add_handler(CallbackQueryHandler(test_key_command, pattern=f"^{CALLBACK_TEST_PREFIX}$"))
    application.add_handler(CallbackQueryHandler(my_keys_command, pattern=f"^{CALLBACK_MY_KEYS}$"))
    application.add_handler(CallbackQueryHandler(key_select_command, pattern=f"^{CALLBACK_KEY_SELECT_PREFIX}"))
    application.add_handler(CallbackQueryHandler(show_key_command, pattern=f"^{CALLBACK_SHOW_KEY_PREFIX}"))
    application.add_handler(CallbackQueryHandler(key_usage_command, pattern=f"^{CALLBACK_USAGE_PREFIX}"))
    
    application.add_handler(conv_handler)
    
    application.add_error_handler(error_handler_telegram)
    
    if application.job_queue:
        application.job_queue.run_repeating(check_expiring_keys_job, interval=config.EXPIRED_CHECK_INTERVAL_SECONDS, first=10)

        # Monthly admin report (previous month) on day 1 at 10:05 (UTC+8 by default)
        try:
            tz_name = getattr(config, "MONTHLY_ADMIN_REPORT_TZ", "Asia/Shanghai")
            application.job_queue.scheduler.add_job(
                lambda: generate_and_send_monthly_admin_report(application, tz_name),
                trigger="cron",
                day=1,
                hour=10,
                minute=5,
                timezone=tz_name,
                id="monthly_admin_report",
                replace_existing=True,
            )
        except Exception as e:
            logger.error(f"Failed to schedule monthly admin report: {e}")
    else:
        logger.warning("JobQueue not available. Renewal reminders will not be sent. "
                       "Install 'python-telegram-bot[job-queue]' to enable this feature.")


    logger.info("Starting 3x-ui VPN Bot...")
    print("\n--- 3x-ui VPN Bot is running ---")

    # If DNS/network is temporarily down, python-telegram-bot may fail on startup (e.g. during getMe()).
    # Keep the service alive and retry instead of crashing and hitting systemd StartLimit.
    while True:
        try:
            application.run_polling(allowed_updates=Update.ALL_TYPES)
            break
        except NetworkError as e:
            logger.error(f"Telegram NetworkError (will retry in 30s): {e}")
            time.sleep(30)
        except Exception:
            logger.exception("Fatal error in run_polling")
            raise


if __name__ == "__main__":
    main()
