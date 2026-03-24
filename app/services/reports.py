import json
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.db import init_db, session_scope
from app.models import LedgerEntry
from app.settings import get_settings


def accounting_reports_dir() -> str:
    settings = get_settings()
    path = os.path.join(os.getcwd(), settings.accounting_reports_dir)
    os.makedirs(path, exist_ok=True)
    return path


def build_monthly_admin_report(month_key: str, tz_name: str) -> tuple[str, dict]:
    init_db()
    with session_scope() as session:
        entries = session.scalars(select(LedgerEntry)).all()
    selected = []
    for entry in entries:
        dt = datetime.fromtimestamp(int(entry.ts or 0), tz=ZoneInfo(tz_name))
        if dt.strftime("%Y-%m") == month_key:
            selected.append(entry)
    totals = {"rub": 0, "kzt": 0, "cny": 0}
    by_server = {}
    by_type = {}
    for entry in selected:
        by_type[entry.type] = by_type.get(entry.type, 0) + 1
        sk = entry.server_key or "unknown"
        by_server.setdefault(sk, {"count": 0, "rub": 0, "kzt": 0, "cny": 0})
        by_server[sk]["count"] += 1
        by_server[sk]["rub"] += int(entry.amount_rub or 0)
        by_server[sk]["kzt"] += int(entry.amount_kzt or 0)
        by_server[sk]["cny"] += int(entry.amount_cny or 0)
        totals["rub"] += int(entry.amount_rub or 0)
        totals["kzt"] += int(entry.amount_kzt or 0)
        totals["cny"] += int(entry.amount_cny or 0)
    lines = [
        f"📊 Отчёт за {month_key} ({tz_name})",
        "",
        f"Транзакций: {len(selected)}",
        f"Итого: {totals['rub']}₽ / {totals['kzt']}₸ / {totals['cny']}¥",
        "",
        "По типам:",
    ]
    for key, value in sorted(by_type.items()):
        lines.append(f"- {key}: {value}")
    lines.append("")
    lines.append("По серверам:")
    for key, value in sorted(by_server.items()):
        lines.append(f"- {key}: {value['count']} покупок, {value['rub']}₽ / {value['kzt']}₸ / {value['cny']}¥")
    summary = {
        "month": month_key,
        "tz": tz_name,
        "count": len(selected),
        "totals": totals,
        "by_type": by_type,
        "by_server": by_server,
    }
    return "\n".join(lines), summary


def save_monthly_report(month_key: str, report_text: str, report_json: dict) -> tuple[str, str]:
    base_dir = accounting_reports_dir()
    txt_path = os.path.join(base_dir, f"accounting_{month_key}.txt")
    json_path = os.path.join(base_dir, f"stats_{month_key}.json")
    with open(txt_path, "w", encoding="utf-8") as handle:
        handle.write(report_text + "\n")
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(report_json, handle, ensure_ascii=False, indent=2)
    return txt_path, json_path

