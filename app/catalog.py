from dataclasses import dataclass


PLAN_CODE = "vpn-unlimited"
PLAN_NAME = "VPN Unlimited"
PLAN_TIER_ID = "unlimited"
PLAN_PRICES_RUB = {
    1: 149,
    3: 422,
    6: 805,
    12: 1519,
}


@dataclass(frozen=True)
class PlanOption:
    duration_months: int
    price_rub: int
    label: str


def allowed_durations() -> list[int]:
    return list(PLAN_PRICES_RUB.keys())


def get_plan_option(duration_months: int) -> PlanOption:
    if duration_months not in PLAN_PRICES_RUB:
        raise ValueError(f"Unsupported duration: {duration_months}")
    label = f"{PLAN_NAME} • {duration_months} мес."
    return PlanOption(duration_months=duration_months, price_rub=PLAN_PRICES_RUB[duration_months], label=label)


def format_duration_label(duration_months: int) -> str:
    return "1 месяц" if duration_months == 1 else f"{duration_months} месяца" if duration_months in (2, 3, 4) else f"{duration_months} месяцев"

