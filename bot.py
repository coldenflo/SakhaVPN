#!/usr/bin/env python
# pylint: disable=logging-fstring-interpolation, duplicate-code, too-many-lines, invalid-name, broad-except, too-many-arguments, too-many-locals, too-many-statements
# vpn_bot_3xui.py

import logging
import requests
import uuid
import time
import json
import io
import os
import asyncio
import threading
import qrcode
from datetime import datetime, timezone, timedelta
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
from telegram.error import BadRequest, Forbidden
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
CALLBACK_BACK_TO_MAIN = "back_to_main"
CALLBACK_TOP_UP_DATA = "top_up_data"
CALLBACK_TOP_UP_SELECT_PREFIX = "top_up_select_"
CALLBACK_TOP_UP_AMOUNT_PREFIX = "top_up_amount_"
CALLBACK_RENEW_PREFIX = "renew_"
CALLBACK_RENEW_DURATION_PREFIX = "renew_duration_"
CALLBACK_USAGE_PREFIX = "usage_"
CALLBACK_DELETE_ALL = "delete_all"
CALLBACK_CONFIRM_DELETE_ALL = "confirm_delete_all"
CALLBACK_CANCEL_DELETE_ALL = "cancel_delete_all"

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

def load_clients_db() -> dict: return _load_json_db(config.CLIENTS_DB_FILE)
def save_clients_db(data: dict): _save_json_db(config.CLIENTS_DB_FILE, data)
def load_pending_payments() -> dict: return _load_json_db(config.PENDING_PAYMENTS_FILE)
def save_pending_payments(data: dict): _save_json_db(config.PENDING_PAYMENTS_FILE, data)
def load_referrals_db() -> dict: return _load_json_db(config.REFERRALS_DB_FILE)
def save_referrals_db(data: dict): _save_json_db(config.REFERRALS_DB_FILE, data)
def load_user_db() -> dict: return _load_json_db('user_db.json')
def save_user_db(data: dict): _save_json_db('user_db.json', data)

# =======================================================================================
# === 3x-ui API Client Class
# =======================================================================================
class XUIAPIClient:
    """A client for interacting with the 3x-ui panel API."""
    def __init__(self, base_url, base_path, username, password):
        self.base_url = f"{base_url.rstrip('/')}{base_path}"
        self.username = username
        self.password = password
        self.session = requests.Session()
        self.logged_in = False
        self.login()

    def login(self) -> bool:
        """Logs into the panel and prepares the session for future requests."""
        login_url = f"{self.base_url}/login"
        credentials = {"username": self.username, "password": self.password}
        retries = 3  # Add retries
        for attempt in range(retries):
            try:
                response = self.session.post(login_url, data=credentials, timeout=30)  # Increased timeout
                if response.status_code == 200:
                    logger.info("Successfully logged into 3x-ui panel.")
                    self.logged_in = True
                    return True
                logger.error(f"3x-ui login failed. Status: {response.status_code}, Response: {response.text[:200]}")
            except requests.RequestException as e:
                logger.error(f"Error during 3x-ui login request (attempt {attempt+1}/{retries}): {e}")
                if attempt == retries - 1:
                    self.logged_in = False
                    return False
                time.sleep(2)  # Backoff before retry
        self.logged_in = False
        return False

    def _make_request(self, method, endpoint, **kwargs) -> Optional[requests.Response]:
        """Makes an authenticated request to the panel API, handling re-login."""
        if not self.logged_in and not self.login():
            return None
        url = f"{self.base_url}/panel/api{endpoint}"
        try:
            response = self.session.request(method, url, timeout=30, **kwargs)
            if "Login Page" in response.text or response.status_code in [401, 403]:
                logger.warning("Session likely expired. Re-logging in and retrying request.")
                if self.login():
                    response = self.session.request(method, url, timeout=30, **kwargs)
            return response
        except requests.RequestException as e:
            logger.error(f"Error during 3x-ui API request ({method} {url}): {e}")
            return None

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
        response = self.get_inbound(inbound_id)
        if response and response.status_code == 200:
            try:
                inbound_data = response.json().get('obj')
                if inbound_data:
                    settings = json.loads(inbound_data.get('settings', '{}'))
                    return settings.get('clients', [])
            except json.JSONDecodeError as e:
                logger.error(f"Error parsing inbound clients: {e}")
        return None

api_client = XUIAPIClient(config.XUI_PANEL_URL, config.XUI_PANEL_BASE_PATH, config.XUI_USERNAME, config.XUI_PASSWORD)

# =======================================================================================
# === Core Bot Logic & Helper Functions
# =======================================================================================
def escape_markdown_v2(text: Union[str, int, float, None]) -> str:
    if text is None: return ""
    text = str(text)
    escape_chars = r'_*[]()~`>#+-=|{}.!'
    return ''.join(f'\\{char}' if char in escape_chars else char for char in text)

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
            await context.bot.send_message(chat_id=admin_id, text=message, parse_mode=ParseMode.MARKDOWN_V2, reply_markup=reply_markup)
        except Exception as e:
            logger.error(f"Failed to send notification to admin ID {admin_id}: {e}")

def construct_vless_link(client_uuid: str, client_email: str, inbound_data: dict) -> Optional[str]:
    try:
        listen_port = inbound_data.get('port')
        if getattr(config, "XUI_PUBLIC_HOST", ""):
            server_address = config.XUI_PUBLIC_HOST
        else:
            from urllib.parse import urlparse
            parsed = urlparse(config.XUI_PANEL_URL)
            server_address = parsed.hostname or config.XUI_PANEL_URL
        stream_settings = json.loads(inbound_data.get('streamSettings', '{}'))
        link = f"vless://{client_uuid}@{server_address}:{listen_port}"
        
        params = {
            'type': stream_settings.get('network', 'tcp'),
            'security': stream_settings.get('security', 'none'),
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

async def send_key_to_user(context: ContextTypes.DEFAULT_TYPE, chat_id: int, client_uuid: str, client_email: str, plan_label: str):
    response = api_client.get_inbound(config.INBOUND_ID)
    if not response or response.status_code != 200:
        await context.bot.send_message(chat_id, escape_markdown_v2("❌ Ошибка: Не удалось получить конфигурацию сервера."), parse_mode=ParseMode.MARKDOWN_V2)
        return
    try:
        inbound_details = response.json().get('obj')
        if not inbound_details: raise ValueError("Inbound 'obj' not found.")
    except (json.JSONDecodeError, ValueError) as e:
        logger.error(f"Failed to parse inbound details: {e}")
        await context.bot.send_message(chat_id, escape_markdown_v2("❌ Ошибка: Некорректный ответ от сервера."), parse_mode=ParseMode.MARKDOWN_V2)
        return

    vless_link = construct_vless_link(client_uuid, client_email, inbound_details)
    if not vless_link:
        await context.bot.send_message(chat_id, escape_markdown_v2("❌ Ошибка: Не удалось создать ссылку-ключ."), parse_mode=ParseMode.MARKDOWN_V2)
        return

    qr_image = generate_qr_code(vless_link)
    message_text = (f"✅ Ваш VPN ключ для тарифа *{escape_markdown_v2(plan_label)}* создан\\!\n\n"
                    f"� *Нажмите\\, чтобы скопировать* 👇\n`{vless_link}`\n\n"
                    f"Или отсканируйте QR\\-код ниже 👇")
    keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("📱 Инструкции", callback_data=CALLBACK_INSTRUCTIONS)], [InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]])
    try:
        if qr_image:
            await context.bot.send_photo(chat_id=chat_id, photo=qr_image, caption=message_text, parse_mode=ParseMode.MARKDOWN_V2, reply_markup=keyboard)
        else:
            await context.bot.send_message(chat_id=chat_id, text=message_text, parse_mode=ParseMode.MARKDOWN_V2, reply_markup=keyboard)
        logger.info(f"Successfully sent VLESS config (UUID: {client_uuid}) to chat {chat_id}")
    except Exception as e:
        logger.error(f"Error sending key to user {chat_id}: {e}", exc_info=True)
        await context.bot.send_message(chat_id, f"✅ Ключ создан\\! Скопируйте:\n`{vless_link}`", parse_mode=ParseMode.MARKDOWN_V2)

async def back_to_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if not query: return ConversationHandler.END
    await query.answer()
    text = "Выберите действие:"
    keyboard = [
        [InlineKeyboardButton("🛒 Купить VPN", callback_data=CALLBACK_BUY_PREFIX)],
        [InlineKeyboardButton(f"🎁 Тест {config.TEST_PERIOD_DURATION_DAYS} день", callback_data=CALLBACK_TEST_PREFIX)],
        [InlineKeyboardButton("🔑 Мои ключи", callback_data=CALLBACK_MY_KEYS)],
        [InlineKeyboardButton("📊 Мой трафик", callback_data="myusage")],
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

    text = (f"Что умеет этот бот\\?\n\n"
            f"⚡ Sakha VPN — максимум скорости для Telegram\n\n"
            f"🚀 Ускоряет загрузку сообщений, фото и видео\n"
            f"📞 Стабильные звонки и видеосвязь без лагов\n"
            f"🎮 Высокая скорость для стримов и онлайн\\-игр\n"
            f"🔒 Надёжное и стабильное соединение\n"
            f"📱 До 2 устройств на одну подписку\n"
            f"🎁 3 дня бесплатно — без ввода карты\n\n"
            f"⚡ Нажмите «Начать», чтобы попробовать прямо сейчас\\!\n\n"
            f"Привет, {escape_markdown_v2(user.first_name)}\\! Выберите действие:")
    keyboard = [[InlineKeyboardButton("🛒 Купить VPN", callback_data=CALLBACK_BUY_PREFIX)],
                [InlineKeyboardButton(f"🎁 Тест {config.TEST_PERIOD_DURATION_DAYS} день", callback_data=CALLBACK_TEST_PREFIX)],
                [InlineKeyboardButton("🔑 Мои ключи", callback_data=CALLBACK_MY_KEYS)],
                [InlineKeyboardButton("📊 Мой трафик", callback_data="myusage")],
                [InlineKeyboardButton("📱 Инструкции", callback_data=CALLBACK_INSTRUCTIONS)],
                [InlineKeyboardButton("🤝 Реф программа", callback_data="referral")],
                [InlineKeyboardButton("📡 Статус сервиса", callback_data="status")]]
    await update.message.reply_markdown_v2(text, reply_markup=InlineKeyboardMarkup(keyboard))

async def my_usage_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed myusage")
    if query: await query.answer()
    clients_db = load_clients_db()
    user_keys = [data for data in clients_db.values() if data.get('user_id') == user_id and data.get('is_active', True)]
    if not user_keys:
        text = "У вас нет активных ключей\\."
        keyboard = [[InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]
        await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
        return
    text = "📊 *Ваш Трафик*\n\n"
    for idx, data in enumerate(user_keys, 1):
        response = api_client.get_client_traffics(data['email'])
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
            text += (f"Ключ {idx}:\n"
                     f"Использовано: *{escape_markdown_v2(used)}* из *{escape_markdown_v2(limit)}*\n"
                     f"\\[{escape_markdown_v2(bar)}\\] {escape_markdown_v2(f'{percent:.1f}')}\\%\n"
                     f"Истекает: *{escape_markdown_v2(expiry_str)}*\n\n")
        except (json.JSONDecodeError, AttributeError, TypeError) as e:
            logger.error(f"Error parsing usage stats for {data['email']}: {e}")
            text += f"Ключ {idx}: Ошибка при обработке данных о трафике\\.\n\n"
    keyboard = [[InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]
    await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)

async def smart_edit_message(query: CallbackQuery, text: str, reply_markup: InlineKeyboardMarkup = None, parse_mode: str = ParseMode.MARKDOWN_V2, **kwargs):
    """Edits message text or caption based on message type."""
    message = query.message
    if message.photo:  # If it's a photo message
        await query.edit_message_caption(caption=text, reply_markup=reply_markup, parse_mode=parse_mode, **kwargs)
    else:  # Assume text
        await query.edit_message_text(text=text, reply_markup=reply_markup, parse_mode=parse_mode, **kwargs)

async def referral_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed referral")
    if query: await query.answer()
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
    await query.answer("Проверяем статус...")
    response = api_client.get_inbound(config.INBOUND_ID)
    status = "✅ *Сервис Онлайн*\\." if response and response.status_code == 200 else "⚠️ *Проблемы с Сервисом*\\."
    keyboard = [[InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]
    await smart_edit_message(update.callback_query, status, reply_markup=InlineKeyboardMarkup(keyboard), disable_web_page_preview=True)

async def instructions_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed instructions")
    await query.answer()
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
        response = api_client.get_inbound(config.INBOUND_ID)
        if response and response.status_code == 200:
            inbound_details = response.json().get('obj')
            if inbound_details:
                vless_link = construct_vless_link(latest_uuid, latest_key_data['email'], inbound_details)
                if vless_link:
                    text += f"\n\n🔑 *Ваш последний действующий активный ключ для копирования:*\n`{vless_link}`"
    else:
        text += f"\n\nУ вас нет действующих активных кодов\\."

    keyboard = [[InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]
    await smart_edit_message(update.callback_query, text, reply_markup=InlineKeyboardMarkup(keyboard),)

async def buy_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed buy")
    await query.answer()
    keyboard = [
        [InlineKeyboardButton(details["label"], callback_data=f"{CALLBACK_TIER_PREFIX}{tier_id}")]
        for tier_id, details in config.SUBSCRIPTION_TIERS.items()
    ]
    keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data=CALLBACK_BACK_TO_MAIN)])
    await smart_edit_message(query, "Выберите тарифный план:", reply_markup=InlineKeyboardMarkup(keyboard))
    return SELECTING_TIER

async def select_tier(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    tier_id = query.data.split(CALLBACK_TIER_PREFIX)[1]
    context.user_data["selected_tier"] = tier_id
    await query.answer()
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
    tier_id = context.user_data["selected_tier"]
    tier_details = config.SUBSCRIPTION_TIERS[tier_id]
    
    price_rub = tier_details["price_rub_per_month"] * duration_months
    price_kzt = tier_details["price_kzt_per_month"] * duration_months
    price_cny = tier_details["price_cny_per_month"] * duration_months
    
    user = update.effective_user
    request_id = f"{user.id}_{int(time.time())}"
    pending_payments = load_pending_payments()
    pending_payments[request_id] = {
        "user_id": user.id,
        "chat_id": query.message.chat_id,
        "username": user.username,
        "first_name": user.first_name,
        "duration_months": duration_months,
        "tier_id": tier_id,
        "price_rub": price_rub,
        "price_kzt": price_kzt,
        "price_cny": price_cny,
        "request_time": int(time.time()),
        "type": "subscription"
    }
    save_pending_payments(pending_payments)

    admins_str = " или ".join([f"@{username}" for username in config.ADMIN_TELEGRAM_USERNAMES])
    text = (f"Ваш заказ:\n"
            f"Тариф: *{escape_markdown_v2(tier_details['label'])}*\n"
            f"Срок: *{duration_months} мес\\.*\n"
            f"Сумма: `{price_rub}₽ / {price_kzt}₸ / {price_cny}¥`\n\n"
            f"Для оплаты свяжитесь с одним из администраторов {admins_str} и сообщите ваш ID: `{user.id}`")
    
    admin_text = (f"⏳ Новый запрос на оплату\n"
                  f"Пользователь: {escape_markdown_v2(user.first_name)} \\(@{escape_markdown_v2(user.username)}\\)\n"
                  f"ID: `{user.id}`\n"
                  f"Тариф: *{escape_markdown_v2(tier_details['label'])}* на *{duration_months} мес\\.*\n"
                  f"Сумма: `{price_rub}₽ / {price_kzt}₸ / {price_cny}¥`")
    
    admin_keyboard = [[InlineKeyboardButton("✅ Одобрить", callback_data=f"{CALLBACK_ADMIN_APPROVE}{request_id}"),
                       InlineKeyboardButton("❌ Отклонить", callback_data=f"{CALLBACK_ADMIN_REJECT}{request_id}")]]

    await smart_edit_message(query, text, parse_mode=ParseMode.MARKDOWN_V2)
    await notify_admin(context, admin_text, reply_markup=InlineKeyboardMarkup(admin_keyboard))
    
    return WAITING_PAYMENT_CONFIRMATION

async def test_key_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    user = update.effective_user
    username = user.username if user.username else f"user{user_id}"
    clients_db = load_clients_db()
    logger.info(f"User {user_id} pressed test_key")
    await query.answer()
    test_keys = [data for data in clients_db.values() if data.get('user_id') == user_id and data.get('is_test', False)]
    user_db = load_user_db()
    current_month = datetime.now(timezone.utc).strftime('%Y-%m')
    user_key = str(user_id)
    if user_key in user_db and user_db[user_key].get('last_test_month') == current_month:
        text = "Вы уже получили тестовый ключ в этом месяце\\."
        keyboard = [[InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]
        await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
        return
    client_uuid = str(uuid.uuid4())
    user_keys = [data for data in clients_db.values() if data.get('user_id') == user_id]
    num = len(user_keys) + 1
    email = f"{username}{num}"
    expiry_date = datetime.now(timezone.utc) + timedelta(days=config.TEST_PERIOD_DURATION_DAYS)
    expiry_time_ms = int(expiry_date.timestamp() * 1000)
    data_limit_gb = config.TEST_PERIOD_DATA_LIMIT_GB
    response = api_client.add_client(config.INBOUND_ID, email, client_uuid, expiry_time_ms, data_limit_gb)
    if response and response.json().get("success"):
        clients_db[client_uuid] = {
            "user_id": user_id,
            "email": email,
            "is_active": True,
            "is_test": True,
            "created_at": int(time.time()),
            "expiry_timestamp": int(expiry_date.timestamp()),
            "tier_id": "test",
            'reminders_sent': []
        }
        save_clients_db(clients_db)
        user_db[user_key] = {'last_test_month': current_month}
        save_user_db(user_db)
        plan_label = f"Тест - {config.TEST_PERIOD_DURATION_DAYS} день"
        await send_key_to_user(context, query.message.chat_id, client_uuid, email, plan_label)
    else:
        text = "Ошибка создания тестового ключа\\."
        await smart_edit_message(query, text)

async def sync_user_keys_with_panel(user_id: int) -> dict:
    """Synchronizes the local clients_db with the actual clients in the 3x-ui panel for a specific user."""
    clients_db = load_clients_db()
    panel_clients = api_client.get_inbound_clients(config.INBOUND_ID)
    if not panel_clients:
        logger.error("Failed to fetch clients from panel during sync.")
        return clients_db

    user_emails = {data['email'] for data in clients_db.values() if data.get('user_id') == user_id}
    panel_emails = {client['email'] for client in panel_clients}

    # Remove local keys that no longer exist in panel
    for uuid, data in list(clients_db.items()):
        if data.get('user_id') == user_id and data['email'] not in panel_emails:
            del clients_db[uuid]
            logger.info(f"Removed non-existent key {uuid} for user {user_id} during sync.")

    # Update local data from panel (e.g., enable, expiry, totalGB)
    for panel_client in panel_clients:
        email = panel_client['email']
        matching_local = next((uuid for uuid, data in clients_db.items() if data.get('email') == email and data.get('user_id') == user_id), None)
        if matching_local:
            expiry_ms = panel_client.get('expiryTime', 0)
            total_bytes = panel_client.get('totalGB', 0)
            enable = panel_client.get('enable', True)
            clients_db[matching_local]['is_active'] = enable
            clients_db[matching_local]['expiry_timestamp'] = int(expiry_ms / 1000) if expiry_ms else 0
            logger.info(f"Updated key {matching_local} for user {user_id} from panel during sync.")

    save_clients_db(clients_db)
    return clients_db

async def my_keys_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    keyboard = []
    logger.info(f"User {user_id} pressed my_keys")
    await query.answer("Синхронизируем ключи...")

    # Sync keys with panel before displaying
    clients_db = await sync_user_keys_with_panel(user_id)

    user_keys = [(uuid, data) for uuid, data in clients_db.items() if data.get('user_id') == user_id and data.get('is_active', True)]
    if not user_keys:
        text = "У вас нет активных ключей\\."
        keyboard.append([InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)])
        await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard))
        return
    text = "🔑 *Ваши ключи:*\n\n"
    
    for idx, (uuid, data) in enumerate(user_keys, 1):
        tier_id = data.get('tier_id', 'Unknown')
        label = config.SUBSCRIPTION_TIERS.get(tier_id, {}).get('label', tier_id)
        if data.get('is_test'):
            label = "Тест"
        expiry = format_expiry_time(data.get('expiry_timestamp'))
        text += f"{idx}\\. {escape_markdown_v2(label)} \\- Истекает: {escape_markdown_v2(expiry)}\n"
        keyboard.append([
            InlineKeyboardButton(f"👀 Показать {idx}", callback_data=f"{CALLBACK_SHOW_KEY_PREFIX}{uuid}"),
            InlineKeyboardButton(f"🗑 Удалить {idx}", callback_data=f"{CALLBACK_DELETE_PREFIX}{uuid}")
        ])
        keyboard.append([
            InlineKeyboardButton(f"📊 Трафик {idx}", callback_data=f"{CALLBACK_USAGE_PREFIX}{uuid}"),
            InlineKeyboardButton(f"🔄 Продлить {idx}", callback_data=f"{CALLBACK_RENEW_PREFIX}{uuid}"),
            InlineKeyboardButton(f"💸 Докупить {idx}", callback_data=f"{CALLBACK_TOP_UP_SELECT_PREFIX}{uuid}")
        ])
    keyboard.append([InlineKeyboardButton("🗑 Удалить все ключи", callback_data=CALLBACK_DELETE_ALL)])
    keyboard.append([InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)])
    await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)

async def show_key_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed show_key")
    client_uuid = query.data.split(CALLBACK_SHOW_KEY_PREFIX)[1]
    clients_db = load_clients_db()
    if client_uuid not in clients_db or clients_db[client_uuid].get('user_id') != user_id:
        await query.answer("Не ваш ключ\\.")
        return
    data = clients_db[client_uuid]
    response = api_client.get_inbound(config.INBOUND_ID)
    if not response or response.status_code != 200:
        await query.answer("Ошибка сервера\\.")
        return
    inbound_details = response.json().get('obj')
    vless_link = construct_vless_link(client_uuid, data['email'], inbound_details)
    plan_label = config.SUBSCRIPTION_TIERS.get(data['tier_id'], {}).get('label', 'Key')
    await send_key_to_user(context, query.message.chat_id, client_uuid, data['email'], plan_label)
    await query.answer("Ключ отправлен\\.")

async def delete_key_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed delete")
    client_uuid = query.data.split(CALLBACK_DELETE_PREFIX)[1]
    clients_db = load_clients_db()
    if client_uuid not in clients_db or clients_db[client_uuid].get('user_id') != user_id:
        await query.answer("Не ваш ключ.")
        return ConversationHandler.END
    data = clients_db[client_uuid]
    now = int(time.time())
    if data.get('is_test') and data.get('expiry_timestamp', 0) > now:
        await query.answer("Нельзя удалить активный тестовый ключ.")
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
        await query.answer("Ошибка в запросе.")
        return ConversationHandler.END
    clients_db = load_clients_db()
    if client_uuid not in clients_db or clients_db[client_uuid].get('user_id') != user_id:
        await query.answer("Не ваш ключ.")
        return ConversationHandler.END
    data = clients_db[client_uuid]
    response = api_client.delete_client(config.INBOUND_ID, client_uuid)
    if response and response.json().get("success"):
        data['is_active'] = False
        save_clients_db(clients_db)
        text = "✅ Ключ удален\\."
        await smart_edit_message(query, text, parse_mode=ParseMode.MARKDOWN_V2)
        await my_keys_command(update, context)
    else:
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
        await query.answer("Нет ключей для удаления")
        return ConversationHandler.END
    text = "Вы уверены, что хотите удалить ВСЕ ключи\\?"
    keyboard = [[InlineKeyboardButton("Удалить все", callback_data=CALLBACK_CONFIRM_DELETE_ALL),
                 InlineKeyboardButton("Отмена", callback_data=CALLBACK_CANCEL_DELETE_ALL)]]
    await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
    return CONFIRM_DELETE

async def confirm_delete_all_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user_id = query.from_user.id
    clients_db = load_clients_db()
    now = int(time.time())
    user_keys_to_delete = [uuid for uuid, data in clients_db.items() if data.get('user_id') == user_id and data.get('is_active') and not (data.get('is_test') and data.get('expiry_timestamp', 0) > now)]

    text = "Удаление ключей\\.\\.\\. Пожалуйста\\, подождите\\."
    await smart_edit_message(query, text, parse_mode=ParseMode.MARKDOWN_V2)
    
    deleted_count = 0
    failed_count = 0
    for client_uuid in user_keys_to_delete:
        if api_client.delete_client(config.INBOUND_ID, client_uuid):
            clients_db[client_uuid]['is_active'] = False
            deleted_count += 1
        else:
            failed_count += 1
    
    if user_keys_to_delete:
        save_clients_db(clients_db)
        keyboard = [[InlineKeyboardButton("🏠 Главное меню", callback_data=CALLBACK_BACK_TO_MAIN)]]
        text = f"Операция завершена\\.\nУспешно удалено: {deleted_count}\nНе удалось удалить: {failed_count}"
    await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
    
    # Wait a bit then show the updated key list
    await asyncio.sleep(2)
    await my_keys_command(update, context)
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
        await query.answer("Не ваш ключ\\.")
        return
    data = clients_db[client_uuid]
    response = api_client.get_client_traffics(data['email'])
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
        text = (f"📊 *Трафик для ключа*\n\n"
                f"Использовано: *{escape_markdown_v2(used)}* из *{escape_markdown_v2(limit)}*\n"
                f"\\[{escape_markdown_v2(bar)}\\] {escape_markdown_v2(f'{percent:.1f}')}\\%\n\n"
                f"Истекает: *{escape_markdown_v2(expiry_str)}*")
        keyboard = [[InlineKeyboardButton("🔙 Назад к ключам", callback_data=CALLBACK_MY_KEYS)]]
        await smart_edit_message(query, text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN_V2)
    except (json.JSONDecodeError, AttributeError, TypeError) as e:
        logger.error(f"Error parsing usage stats for {data['email']}: {e}")
        text = "Ошибка при обработке данных о трафике\\."
        await smart_edit_message(query, text, parse_mode=ParseMode.MARKDOWN_V2)

async def top_up_select_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed top_up_select")
    client_uuid = query.data.split(CALLBACK_TOP_UP_SELECT_PREFIX)[1]
    clients_db = load_clients_db()
    if client_uuid not in clients_db or clients_db[client_uuid].get('user_id') != user_id:
        await query.answer("Не ваш ключ\\.")
        return ConversationHandler.END
    context.user_data['top_up_uuid'] = client_uuid
    keyboard = [
        [InlineKeyboardButton(f"{gb} ГБ - {opt['price_rub']}₽ / {opt['price_kzt']}₸ / {opt['price_cny']}¥", callback_data=f"{CALLBACK_TOP_UP_AMOUNT_PREFIX}{gb}")]
        for gb, opt in config.DATA_TOP_UP_OPTIONS.items()
    ]
    keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data=CALLBACK_MY_KEYS)])
    await smart_edit_message(query, "Выберите объем дополнительного трафика:", reply_markup=InlineKeyboardMarkup(keyboard))
    return SELECTING_TOP_UP

async def top_up_amount_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    gb = int(query.data.split(CALLBACK_TOP_UP_AMOUNT_PREFIX)[1])
    client_uuid = context.user_data.get('top_up_uuid')
    if not client_uuid:
        text = "Ошибка: ключ не выбран\\."
        await smart_edit_message(query, text, parse_mode=ParseMode.MARKDOWN_V2)
        return ConversationHandler.END
    opt = config.DATA_TOP_UP_OPTIONS.get(gb)
    if not opt:
        text = "Ошибка: опция не найдена\\."
        await smart_edit_message(query, text, parse_mode=ParseMode.MARKDOWN_V2)
        return ConversationHandler.END
    user = update.effective_user
    request_id = f"{user.id}_{int(time.time())}_topup"
    pending_payments = load_pending_payments()
    pending_payments[request_id] = {
        "user_id": user.id,
        "chat_id": query.message.chat_id,
        "username": user.username,
        "first_name": user.first_name,
        "type": "top_up",
        "uuid": client_uuid,
        "add_gb": gb,
        "price_rub": opt["price_rub"],
        "price_kzt": opt["price_kzt"],
        "price_cny": opt["price_cny"],
        "request_time": int(time.time()),
    }
    save_pending_payments(pending_payments)
    admins_str = " или ".join([f"@{username}" for username in config.ADMIN_TELEGRAM_USERNAMES])
    text = (f"Ваш заказ на докупку: {gb} ГБ\n"
            f"Сумма: `{opt['price_rub']}₽ / {opt['price_kzt']}₸ / {opt['price_cny']}¥`\n\n"
            f"Для оплаты свяжитесь с одним из администраторов {admins_str} и сообщите ваш ID: `{user.id}`")
    admin_text = (f"⏳ Запрос на докупку трафика\n"
                  f"Пользователь: {escape_markdown_v2(user.first_name)} \\(@{escape_markdown_v2(user.username)}\\)\n"
                  f"ID: `{user.id}`\n"
                  f"ГБ: {gb}\n"
                  f"Сумма: `{opt['price_rub']}₽ / {opt['price_kzt']}₸ / {opt['price_cny']}¥`")
    admin_keyboard = [[InlineKeyboardButton("✅ Одобрить", callback_data=f"{CALLBACK_ADMIN_APPROVE}{request_id}"),
                       InlineKeyboardButton("❌ Отклонить", callback_data=f"{CALLBACK_ADMIN_REJECT}{request_id}")]]
    await smart_edit_message(query, text, parse_mode=ParseMode.MARKDOWN_V2)
    await notify_admin(context, admin_text, reply_markup=InlineKeyboardMarkup(admin_keyboard))
    return WAITING_PAYMENT_CONFIRMATION

async def renew_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user_id = update.effective_user.id
    logger.info(f"User {user_id} pressed renew")
    client_uuid = query.data.split(CALLBACK_RENEW_PREFIX)[1]
    clients_db = load_clients_db()
    if client_uuid not in clients_db or clients_db[client_uuid].get('user_id') != user_id:
        await query.answer("Не ваш ключ\\.")
        return ConversationHandler.END
    context.user_data['renew_uuid'] = client_uuid
    keyboard = [
        [InlineKeyboardButton(f"{i} месяц" if i == 1 else f"{i} месяца" if 1 < i < 5 else f"{i} месяцев", callback_data=f"{CALLBACK_RENEW_DURATION_PREFIX}{i}")]
        for i in range(1, 13)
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
    clients_db = load_clients_db()
    data = clients_db[client_uuid]
    tier_id = data.get('tier_id')
    tier_details = config.SUBSCRIPTION_TIERS.get(tier_id, {})
    price_rub = tier_details.get("price_rub_per_month", 0) * duration_months
    price_kzt = tier_details.get("price_kzt_per_month", 0) * duration_months
    price_cny = tier_details.get("price_cny_per_month", 0) * duration_months
    user = update.effective_user
    request_id = f"{user.id}_{int(time.time())}_renew"
    pending_payments = load_pending_payments()
    pending_payments[request_id] = {
        "user_id": user.id,
        "chat_id": query.message.chat_id,
        "username": user.username,
        "first_name": user.first_name,
        "type": "renew",
        "uuid": client_uuid,
        "duration_months": duration_months,
        "price_rub": price_rub,
        "price_kzt": price_kzt,
        "price_cny": price_cny,
        "request_time": int(time.time()),
    }
    save_pending_payments(pending_payments)
    admins_str = " или ".join([f"@{username}" for username in config.ADMIN_TELEGRAM_USERNAMES])
    text = (f"Ваш заказ на продление: {duration_months} мес\\.\n"
            f"Сумма: `{price_rub}₽ / {price_kzt}₸ / {price_cny}¥`\n\n"
            f"Для оплаты свяжитесь с одним из администраторов {admins_str} и сообщите ваш ID: `{user.id}`")
    admin_text = (f"⏳ Запрос на продление\n"
                  f"Пользователь: {escape_markdown_v2(user.first_name)} \\(@{escape_markdown_v2(user.username)}\\)\n"
                  f"ID: `{user.id}`\n"
                  f"Месяцев: {duration_months}\n"
                  f"Сумма: `{price_rub}₽ / {price_kzt}₸ / {price_cny}¥`")
    admin_keyboard = [[InlineKeyboardButton("✅ Одобрить", callback_data=f"{CALLBACK_ADMIN_APPROVE}{request_id}"),
                       InlineKeyboardButton("❌ Отклонить", callback_data=f"{CALLBACK_ADMIN_REJECT}{request_id}")]]
    await smart_edit_message(query, text, parse_mode=ParseMode.MARKDOWN_V2)
    await notify_admin(context, admin_text, reply_markup=InlineKeyboardMarkup(admin_keyboard))
    return WAITING_PAYMENT_CONFIRMATION

async def admin_approve_payment(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query.from_user.id not in config.ADMIN_TELEGRAM_IDS:
        await query.answer("Недостаточно прав\\.", show_alert=True)
        return
    
    request_id = query.data.split(CALLBACK_ADMIN_APPROVE)[1]
    pending_payments = load_pending_payments()
    
    if request_id not in pending_payments:
        await query.edit_message_text("Запрос не найден или уже обработан\\.")
        return
        
    payment_data = pending_payments.pop(request_id)
    save_pending_payments(pending_payments)

    user_id = payment_data['user_id']
    chat_id = payment_data['chat_id']
    username = payment_data.get('username')
    first_name = payment_data.get('first_name')
    username_str = f"@{username}" if username else f"ID {user_id}"
    
    if payment_data['type'] == 'subscription':
        user = query.from_user
        user_username = username if username else f"user{user_id}"
        client_uuid = str(uuid.uuid4())
        clients_db = load_clients_db()
        user_keys = [data for data in clients_db.values() if data.get('user_id') == user_id]
        num = len(user_keys) + 1
        email = f"{user_username}{num}"

        duration_months = payment_data['duration_months']
        tier_id = payment_data['tier_id']
        tier_details = config.SUBSCRIPTION_TIERS[tier_id]
        data_limit_gb = tier_details['data_limit_gb']
        
        expiry_date = datetime.now(timezone.utc) + relativedelta(months=duration_months)
        expiry_time_ms = int(expiry_date.timestamp() * 1000)
        
        response = api_client.add_client(config.INBOUND_ID, email, client_uuid, expiry_time_ms, data_limit_gb)
        
        if response and response.json().get("success"):
            clients_db = load_clients_db()
            clients_db[client_uuid] = {
                "user_id": user_id,
                "email": email,
                "is_active": True,
                "created_at": int(time.time()),
                "expiry_timestamp": int(expiry_date.timestamp()),
                "tier_id": tier_id,
                'reminders_sent': []
            }
            save_clients_db(clients_db)
            plan_label = f"{tier_details['label']} - {duration_months} мес."
            await send_key_to_user(context, chat_id, client_uuid, email, plan_label)
            await query.edit_message_text(f"✅ Запрос {request_id} одобрен. Ключ отправлен пользователю {username_str}.")
            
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
                    resp_traffic = api_client.get_client_traffics(email_ref)
                    if resp_traffic and resp_traffic.json().get('obj'):
                        stats = resp_traffic.json()['obj']
                        total_gb = stats['total'] // (1024 ** 3)
                        update_resp = api_client.update_client(config.INBOUND_ID, latest_uuid, email_ref, new_expiry_ms, total_gb)
                        if update_resp and update_resp.json().get("success"):
                            latest_data['expiry_timestamp'] = int(new_expiry.timestamp())
                            save_clients_db(clients_db)
                            await context.bot.send_message(referrer_id, f"🎉 Ваш друг совершил покупку! Вы получаете {config.REFERRAL_BONUS_DAYS} дней бонуса на подписку.")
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
        resp_traffic = api_client.get_client_traffics(email)
        if resp_traffic and resp_traffic.json().get('obj'):
            stats = resp_traffic.json()['obj']
            new_total_gb = (stats['total'] // (1024 ** 3)) + add_gb
            expiry_ms = stats['expiryTime']
            enable = stats['enable']
            update_resp = api_client.update_client(config.INBOUND_ID, client_uuid, email, expiry_ms, new_total_gb, enable)
            if update_resp and update_resp.json().get("success"):
                await context.bot.send_message(chat_id, f"✅ Ваш трафик увеличен на {add_gb} ГБ!")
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
        resp_traffic = api_client.get_client_traffics(email)
        if resp_traffic and resp_traffic.json().get('obj'):
            stats = resp_traffic.json()['obj']
            current_expiry_ms = stats['expiryTime']
            current_expiry_dt = datetime.fromtimestamp(current_expiry_ms / 1000, timezone.utc)
            new_expiry_dt = current_expiry_dt + relativedelta(months=duration_months)
            new_expiry_ms = int(new_expiry_dt.timestamp() * 1000)
            total_gb = stats['total'] // (1024 ** 3)
            enable = stats['enable']
            update_resp = api_client.update_client(config.INBOUND_ID, client_uuid, email, new_expiry_ms, total_gb, enable)
            if update_resp and update_resp.json().get("success"):
                data['expiry_timestamp'] = int(new_expiry_dt.timestamp())
                save_clients_db(clients_db)
                await context.bot.send_message(chat_id, f"✅ Ваша подписка продлена на {duration_months} месяцев!")
                await query.edit_message_text(f"✅ Renew approved for {username_str}.")
            else:
                await query.edit_message_text("❌ Ошибка продления подписки.")
        else:
            await query.edit_message_text("❌ Ошибка получения текущих данных.")

async def admin_reject_payment(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query.from_user.id not in config.ADMIN_TELEGRAM_IDS:
        await query.answer("Недостаточно прав.", show_alert=True)
        return
    request_id = query.data.split(CALLBACK_ADMIN_REJECT)[1]
    pending_payments = load_pending_payments()
    if request_id in pending_payments:
        payment_data = pending_payments.pop(request_id)
        save_pending_payments(pending_payments)
        username = payment_data.get('username')
        user_id = payment_data['user_id']
        username_str = f"@{username}" if username else f"ID {user_id}"
        await context.bot.send_message(payment_data['chat_id'], "❌ Ваш запрос на оплату отклонен.")
        await query.edit_message_text(f"❌ Запрос {request_id} отклонен для пользователя {username_str}.")
    else:
        await query.edit_message_text("Запрос не найден или уже обработан.")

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
            resp_traffic = api_client.get_client_traffics(email)
            if resp_traffic and resp_traffic.json().get('obj'):
                stats = resp_traffic.json()['obj']
                total_gb = stats['total'] // (1024 ** 3)
                expiry_ms = stats['expiryTime']
                api_client.update_client(config.INBOUND_ID, client_uuid, email, expiry_ms, total_gb, enable=False)
                data['is_active'] = False
                if 'expired_at' not in data:
                    data['expired_at'] = now_ts
                logger.info(f"Disabled expired key {client_uuid} for user {data['user_id']}")
            # Проверка на удаление через 3 дня после истечения
            expired_at = data.get('expired_at', 0)
            if now_ts > expired_at + (3 * 86400):  # 3 days in seconds
                response = api_client.delete_client(config.INBOUND_ID, client_uuid)
                if response and response.json().get("success"):
                    del clients_db[client_uuid]
                    logger.info(f"Automatically deleted expired key {client_uuid} for user {data['user_id']} after 3 days grace period")
            if data.get("is_test"):
                response = api_client.delete_client(config.INBOUND_ID, client_uuid)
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
                    await context.bot.send_message(user_id, message, reply_markup=InlineKeyboardMarkup(keyboard))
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
            SELECTING_TIER: [CallbackQueryHandler(select_tier, pattern=f"^{CALLBACK_TIER_PREFIX}")],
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
    application.add_handler(CallbackQueryHandler(referral_command, pattern="^referral$"))
    application.add_handler(CommandHandler("referral", referral_command))
    application.add_handler(CallbackQueryHandler(status_command, pattern="^status$"))
    application.add_handler(CommandHandler("status", status_command))
    application.add_handler(CallbackQueryHandler(instructions_command, pattern=f"^{CALLBACK_INSTRUCTIONS}$"))
    application.add_handler(CallbackQueryHandler(back_to_main_menu, pattern=f"^{CALLBACK_BACK_TO_MAIN}$"))
    application.add_handler(CallbackQueryHandler(admin_approve_payment, pattern=f"^{CALLBACK_ADMIN_APPROVE}"))
    application.add_handler(CallbackQueryHandler(admin_reject_payment, pattern=f"^{CALLBACK_ADMIN_REJECT}"))
    application.add_handler(CallbackQueryHandler(test_key_command, pattern=f"^{CALLBACK_TEST_PREFIX}$"))
    application.add_handler(CallbackQueryHandler(my_keys_command, pattern=f"^{CALLBACK_MY_KEYS}$"))
    application.add_handler(CallbackQueryHandler(show_key_command, pattern=f"^{CALLBACK_SHOW_KEY_PREFIX}"))
    application.add_handler(CallbackQueryHandler(key_usage_command, pattern=f"^{CALLBACK_USAGE_PREFIX}"))
    
    application.add_handler(conv_handler)
    
    application.add_error_handler(error_handler_telegram)
    
    if application.job_queue:
        application.job_queue.run_repeating(check_expiring_keys_job, interval=config.EXPIRED_CHECK_INTERVAL_SECONDS, first=10)
    else:
        logger.warning("JobQueue not available. Renewal reminders will not be sent. "
                       "Install 'python-telegram-bot[job-queue]' to enable this feature.")


    if os.getenv("RUN_API_SERVER", "").lower() in ("1", "true", "yes"):
        try:
            from api_server import app as api_app
            import uvicorn

            def _run_api():
                uvicorn.run(api_app, host=config.API_HOST, port=config.API_PORT, log_level="info")

            threading.Thread(target=_run_api, daemon=True).start()
            logger.info("Subscription API server started on %s:%s", config.API_HOST, config.API_PORT)
        except Exception as exc:
            logger.error("Failed to start API server: %s", exc)

    logger.info("Starting 3x-ui VPN Bot...")
    print("\n--- 3x-ui VPN Bot is running ---")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
