from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.db import init_db, session_scope
from app.models import User, VpnKey
from app.services.orders import create_order, get_order, list_orders, retry_payment
from app.services.payments import handle_yookassa_webhook
from app.services.provisioning import disable_key, extend_key, migrate_key
from app.services.reports import build_monthly_admin_report
from app.services.subscriptions import (
    connect_subscription,
    get_catalog_locations_state,
    get_subscription_state,
    rebuild_provider_user,
    sync_remnawave_resources,
)
from app.settings import get_settings

settings = get_settings()
app = FastAPI(title="SakhaVPN API", version="3.0.0")


class OrderCreateRequest(BaseModel):
    user_id: int
    username: Optional[str] = None
    first_name: Optional[str] = None
    chat_id: int
    server_key: Optional[str] = None
    duration_months: int = Field(..., ge=1)
    order_type: str = "purchase"
    key_uuid: Optional[str] = None
    source: str = "api"
    access_bundle_code: Optional[str] = None
    provider_backend: Optional[str] = None
    device_limit: Optional[int] = Field(default=None, ge=1, le=32)


class ExtendRequest(BaseModel):
    days: int = Field(..., ge=1, le=3650)


class MigrateRequest(BaseModel):
    target_server_key: str


def _require_api_key(x_api_key: Optional[str] = Header(default=None)) -> None:
    if not settings.api_token:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="API token is not configured.")
    if x_api_key != settings.api_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key.")


@app.on_event("startup")
def on_startup() -> None:
    init_db()


@app.get("/health")
async def health(_: None = Depends(_require_api_key)):
    return {
        "ok": True,
        "database_url": settings.database_url,
        "redis_url": settings.redis_url,
        "provider_backend": settings.provider_backend,
        "remnawave_enabled": settings.remnawave_enabled,
    }


@app.get("/servers")
async def list_servers_endpoint(_: None = Depends(_require_api_key)):
    servers = []
    for key, conf in (settings.servers or {}).items():
        servers.append(
            {
                "key": key,
                "name": conf.get("name", key),
                "enabled": bool(conf.get("enabled", True)),
                "panel_url": conf.get("panel_url"),
            }
        )
    return {"servers": servers}


@app.get("/catalog/locations")
async def get_catalog_locations_endpoint(_: None = Depends(_require_api_key)):
    return {"locations": get_catalog_locations_state()}


@app.get("/subscriptions/{telegram_id}")
async def get_subscription_endpoint(telegram_id: int, _: None = Depends(_require_api_key)):
    state = get_subscription_state(telegram_id)
    if state is None:
        raise HTTPException(status_code=404, detail="User not found")
    return state


@app.post("/subscriptions/{telegram_id}/connect")
async def connect_subscription_endpoint(telegram_id: int, _: None = Depends(_require_api_key)):
    try:
        return connect_subscription(telegram_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/admin/remnawave/sync")
async def sync_remnawave_endpoint(_: None = Depends(_require_api_key)):
    return sync_remnawave_resources()


@app.post("/admin/remnawave/rebuild-user/{telegram_id}")
async def rebuild_provider_user_endpoint(telegram_id: int, _: None = Depends(_require_api_key)):
    try:
        return rebuild_provider_user(telegram_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/users/{telegram_id}")
async def get_user_endpoint(telegram_id: int, _: None = Depends(_require_api_key)):
    with session_scope() as session:
        user = session.query(User).filter(User.telegram_id == telegram_id).first()
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        return {
            "telegram_id": user.telegram_id,
            "username": user.username,
            "first_name": user.first_name,
            "selected_server_key": user.selected_server_key,
            "last_test_month": user.last_test_month,
        }


@app.get("/users/{telegram_id}/keys")
async def get_user_keys_endpoint(telegram_id: int, _: None = Depends(_require_api_key)):
    with session_scope() as session:
        user = session.query(User).filter(User.telegram_id == telegram_id).first()
        if user is None:
            return {"keys": []}
        keys = session.query(VpnKey).filter(VpnKey.user_id == user.id).order_by(VpnKey.created_at_ts.desc()).all()
        return {
            "keys": [
                {
                    "uuid": item.key_uuid,
                    "server_key": item.server_key,
                    "email": item.email,
                    "is_active": item.is_active,
                    "is_test": item.is_test,
                    "expiry_timestamp": item.expiry_timestamp,
                    "tier_id": item.tier_id,
                    "provider_backend": (item.extra_data or {}).get("provider_backend"),
                    "subscription_url": (item.extra_data or {}).get("subscription_url"),
                }
                for item in keys
            ]
        }


@app.get("/orders")
async def get_orders_endpoint(_: None = Depends(_require_api_key)):
    return {
        "orders": [
            {
                "id": item.id,
                "user_id": item.user_id,
                "status": item.status,
                "order_type": item.order_type,
                "duration_months": item.duration_months,
                "amount_rub": item.amount_rub,
                "payment_id": item.payment_id,
                "payment_url": item.payment_url,
                "provider_backend": item.provider_backend,
                "access_bundle_code": item.access_bundle_code,
                "device_limit": item.device_limit,
            }
            for item in list_orders()
        ]
    }


@app.get("/orders/{order_id}")
async def get_order_endpoint(order_id: str, _: None = Depends(_require_api_key)):
    item = get_order(order_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return {
        "id": item.id,
        "status": item.status,
        "payment_url": item.payment_url,
        "payment_id": item.payment_id,
        "provider_status": item.provider_status,
        "provider_backend": item.provider_backend,
        "access_bundle_code": item.access_bundle_code,
        "device_limit": item.device_limit,
        "metadata": item.metadata_json,
    }


@app.post("/orders")
async def create_order_endpoint(body: OrderCreateRequest, _: None = Depends(_require_api_key)):
    item = create_order(
        user_id=body.user_id,
        username=body.username,
        first_name=body.first_name,
        chat_id=body.chat_id,
        server_key=body.server_key,
        duration_months=body.duration_months,
        order_type=body.order_type,
        key_uuid=body.key_uuid,
        source=body.source,
        access_bundle_code=body.access_bundle_code,
        provider_backend=body.provider_backend,
        device_limit=body.device_limit,
    )
    return {
        "id": item.id,
        "status": item.status,
        "payment_url": item.payment_url,
        "payment_id": item.payment_id,
        "amount_rub": item.amount_rub,
        "provider_backend": item.provider_backend,
        "access_bundle_code": item.access_bundle_code,
        "device_limit": item.device_limit,
    }


@app.post("/orders/{order_id}/retry")
async def retry_order_endpoint(order_id: str, _: None = Depends(_require_api_key)):
    item = retry_payment(order_id)
    return {"id": item.id, "status": item.status, "payment_url": item.payment_url, "payment_id": item.payment_id}


@app.post("/payments/yookassa/webhook")
async def yookassa_webhook(request: Request):
    payload = await request.json()
    remote_ip = request.headers.get("x-forwarded-for", request.client.host if request.client else None)
    if remote_ip and "," in remote_ip:
        remote_ip = remote_ip.split(",", 1)[0].strip()
    try:
        result = handle_yookassa_webhook(payload, remote_ip)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return result


@app.post("/keys/{key_uuid}/disable")
async def disable_key_endpoint(key_uuid: str, _: None = Depends(_require_api_key)):
    return disable_key(key_uuid)


@app.post("/keys/{key_uuid}/extend")
async def extend_key_endpoint(key_uuid: str, body: ExtendRequest, _: None = Depends(_require_api_key)):
    return extend_key(key_uuid, body.days)


@app.post("/keys/{key_uuid}/migrate")
async def migrate_key_endpoint(key_uuid: str, body: MigrateRequest, _: None = Depends(_require_api_key)):
    return migrate_key(key_uuid, body.target_server_key)


@app.get("/reports/monthly/{month_key}")
async def monthly_report_endpoint(month_key: str, _: None = Depends(_require_api_key)):
    text, stats = build_monthly_admin_report(month_key, settings.monthly_report_tz)
    return {"month": month_key, "text": text, "stats": stats}
