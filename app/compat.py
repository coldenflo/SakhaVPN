from app.db import init_db, session_scope
from app.repositories import (
    add_ledger_entry,
    keys_to_legacy,
    ledger_entries_to_legacy,
    pending_payments_to_legacy,
    referrals_to_legacy,
    upsert_keys_from_legacy,
    upsert_pending_payments_from_legacy,
    upsert_referrals_from_legacy,
    upsert_users_from_legacy,
    users_to_legacy,
)
from app.settings import get_settings


def is_database_enabled() -> bool:
    return bool(get_settings().database_enabled)


def load_user_db() -> dict:
    init_db()
    with session_scope() as session:
        return users_to_legacy(session)


def save_user_db(data: dict) -> None:
    init_db()
    with session_scope() as session:
        upsert_users_from_legacy(session, data)


def load_clients_db() -> dict:
    init_db()
    with session_scope() as session:
        return keys_to_legacy(session)


def save_clients_db(data: dict) -> None:
    init_db()
    with session_scope() as session:
        upsert_keys_from_legacy(session, data)


def load_referrals_db() -> dict:
    init_db()
    with session_scope() as session:
        return referrals_to_legacy(session)


def save_referrals_db(data: dict) -> None:
    init_db()
    with session_scope() as session:
        upsert_referrals_from_legacy(session, data)


def load_pending_payments() -> dict:
    init_db()
    with session_scope() as session:
        return pending_payments_to_legacy(session)


def save_pending_payments(data: dict) -> None:
    init_db()
    with session_scope() as session:
        upsert_pending_payments_from_legacy(session, data)


def append_ledger_entry(payload: dict) -> None:
    init_db()
    with session_scope() as session:
        add_ledger_entry(session, payload)


def iter_ledger_entries() -> list[dict]:
    init_db()
    with session_scope() as session:
        return ledger_entries_to_legacy(session)

