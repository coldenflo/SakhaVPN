import base64
import ipaddress
import secrets

import requests

from app.settings import get_settings

YOOKASSA_NOTIFICATION_NETWORKS = [
    "185.71.76.0/27",
    "185.71.77.0/27",
    "77.75.153.0/25",
    "77.75.156.11/32",
    "77.75.156.35/32",
    "77.75.154.128/25",
    "2a02:5180::/32",
]


class YooKassaClient:
    def __init__(self):
        self.settings = get_settings()
        self.base_url = "https://api.yookassa.ru/v3"

    def _headers(self, idempotency_key: str) -> dict:
        token = f"{self.settings.yookassa_shop_id}:{self.settings.yookassa_secret_key}".encode("utf-8")
        auth = base64.b64encode(token).decode("ascii")
        return {
            "Authorization": f"Basic {auth}",
            "Idempotence-Key": idempotency_key,
            "Content-Type": "application/json",
        }

    def create_payment(self, amount_rub: int, description: str, metadata: dict) -> dict:
        idempotency_key = secrets.token_hex(16)
        payload = {
            "amount": {"value": f"{amount_rub:.2f}", "currency": "RUB"},
            "capture": True,
            "confirmation": {
                "type": "redirect",
                "return_url": self.settings.yookassa_return_url,
            },
            "description": description,
            "metadata": metadata,
        }
        response = requests.post(
            f"{self.base_url}/payments",
            json=payload,
            headers=self._headers(idempotency_key),
            timeout=30,
        )
        response.raise_for_status()
        return response.json()

    def fetch_payment(self, payment_id: str) -> dict:
        token = f"{self.settings.yookassa_shop_id}:{self.settings.yookassa_secret_key}".encode("utf-8")
        auth = base64.b64encode(token).decode("ascii")
        response = requests.get(
            f"{self.base_url}/payments/{payment_id}",
            headers={"Authorization": f"Basic {auth}"},
            timeout=30,
        )
        response.raise_for_status()
        return response.json()


def is_valid_notification_ip(ip_value: str | None) -> bool:
    if not ip_value:
        return False
    try:
        ip = ipaddress.ip_address(ip_value)
    except ValueError:
        return False
    for network in YOOKASSA_NOTIFICATION_NETWORKS:
        if ip in ipaddress.ip_network(network):
            return True
    return False

