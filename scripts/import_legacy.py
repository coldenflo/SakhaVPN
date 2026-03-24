#!/usr/bin/env python3

import json
import os

from app.compat import save_clients_db, save_pending_payments, save_referrals_db, save_user_db
from app.db import init_db, session_scope
from app.repositories import add_ledger_entry
from app.settings import get_settings


def _load_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _load_jsonl(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8", errors="ignore") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            out.append(json.loads(line))
    return out


def main() -> None:
    settings = get_settings()
    init_db()
    save_clients_db(_load_json(settings.clients_db_file, {}))
    save_pending_payments(_load_json(settings.pending_payments_file, {}))
    save_referrals_db(_load_json(settings.referrals_db_file, {}))
    save_user_db(_load_json(settings.user_db_file, {}))
    entries = _load_jsonl(settings.accounting_ledger_file)
    with session_scope() as session:
        for entry in entries:
            add_ledger_entry(session, entry)
    print(f"Imported clients/referrals/users/payments and {len(entries)} ledger entries.")


if __name__ == "__main__":
    main()

