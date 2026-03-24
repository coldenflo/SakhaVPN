import html
import io
import logging

import qrcode
from telegram import Bot

from app.integrations.xui import construct_vless_link, get_api_client, get_server_conf
from app.settings import get_settings

logger = logging.getLogger(__name__)


def get_bot() -> Bot | None:
    token = get_settings().telegram_bot_token
    if not token:
        return None
    return Bot(token=token)


async def send_text(chat_id: int, text: str) -> None:
    bot = get_bot()
    if bot is None:
        return
    await bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML")


async def send_key_message(chat_id: int, server_key: str, client_uuid: str, email: str, plan_label: str) -> str | None:
    bot = get_bot()
    if bot is None:
        return None
    conf = get_server_conf(server_key)
    inbound_id = int(conf.get("inbound_id") or 1)
    client = get_api_client(server_key)
    response = client.get_inbound(inbound_id)
    if not response or response.status_code != 200:
        return None
    try:
        inbound_data = response.json().get("obj") or {}
    except Exception:
        return None
    vless_link = construct_vless_link(client_uuid, email, inbound_data, conf)
    if not vless_link:
        return None
    text = (
        f"✅ Ваш VPN ключ для тарифа <b>{html.escape(plan_label)}</b> создан!\n\n"
        f"<code>{html.escape(vless_link)}</code>"
    )
    await bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML")
    return vless_link


async def send_subscription_message(chat_id: int, subscription_url: str, plan_label: str, locations: list[str] | None = None) -> str | None:
    bot = get_bot()
    if bot is None or not subscription_url:
        return None
    locations = locations or []
    text = (
        f"✅ Ваша подписка <b>{html.escape(plan_label)}</b> активирована.\n\n"
        f"<b>Subscription URL:</b>\n<code>{html.escape(subscription_url)}</code>"
    )
    if locations:
        text += "\n\n<b>Доступные локации:</b>\n" + "\n".join(f"• {html.escape(item)}" for item in locations)

    qr = qrcode.QRCode(box_size=8, border=2)
    qr.add_data(subscription_url)
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    buf.seek(0)
    await bot.send_photo(chat_id=chat_id, photo=buf, caption=text, parse_mode="HTML")
    return subscription_url
