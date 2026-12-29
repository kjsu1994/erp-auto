from __future__ import annotations

import json
from datetime import time
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from core.models import SettlementCalculation, SettlementDraft, VoucherLine
from core.paths import get_resource_root, get_runtime_root

RULES_PATH = get_resource_root() / "config" / "rules.json"


def load_rules(path: Path | None = None) -> dict[str, Any]:
    if path is None:
        override = get_runtime_root() / "rules.json"
        path = override if override.exists() else RULES_PATH
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _fmt_km(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{value:g}"


def _roundup_to_10(value: Decimal) -> int:
    if value <= 0:
        return 0
    return int((value / Decimal(10)).to_integral_value(rounding=ROUND_CEILING) * 10)


def resolve_account_class(draft: SettlementDraft) -> str:
    if draft.account_class_mode == "pan":
        return "판"
    if draft.account_class_mode == "je":
        return "제"
    return "판" if draft.department_name.replace(" ", "") == "인사총무팀" else "제"


def calculate_settlement(
    draft: SettlementDraft,
    rules: dict[str, Any] | None = None,
) -> SettlementCalculation:
    cfg = rules or load_rules()
    warnings: list[str] = []

    if draft.end_date < draft.start_date:
        raise ValueError("복귀일은 출발일보다 빠를 수 없습니다.")

    days = (draft.end_date - draft.start_date).days + 1
    nights = (draft.end_date - draft.start_date).days

    if draft.kind == "business_trip":
        period_text = f"{draft.start_date:%Y-%m-%d} ~ {draft.end_date:%Y-%m-%d}  ({days}일 {nights}박)"
    else:
        period_text = f"{draft.start_date:%Y-%m-%d} ~ {draft.end_date:%Y-%m-%d}  ({days}일)"

    # 1) 유류대: ROUNDUP(주행거리 / 연비 * 유류단가, -1)
    fuel_eff_map = cfg["fuel_efficiency"]
    eff = Decimal(str(fuel_eff_map.get(draft.fuel_type, 9)))
    if draft.distance_km > 0 and draft.fuel_unit_price > 0:
        raw_fuel = (Decimal(str(draft.distance_km)) * Decimal(str(draft.fuel_unit_price))) / eff
        fuel_cost = _roundup_to_10(raw_fuel)
        fuel_detail = f"{_fmt_km(draft.distance_km)}km ÷ {int(eff)} × {draft.fuel_unit_price:,}원 (원단위 올림)"
    else:
        fuel_cost = 0
        fuel_detail = ""
        if draft.distance_km > 0 and draft.fuel_unit_price == 0:
            warnings.append("주행거리가 입력되었지만 유류단가가 0원입니다.")

    # 2) 교통비
    valid_transits = [t for t in draft.transits if t.amount > 0]
    transit_cost = sum(t.amount for t in valid_transits)
    transit_parts = [f"{t.mode} {t.amount:,}원" for t in valid_transits if t.mode]
    transit_detail = " + ".join(transit_parts)

    # 3) 통행료 / 기타
    toll_cost = draft.toll_amount
    toll_detail = draft.toll_detail.strip()
    other_cost = draft.other_amount
    other_detail = draft.other_detail.strip()

    # 4) 차량감가상각비
    depr_per_km = Decimal(str(cfg["depreciation_per_km"]))
    if draft.distance_km > 0:
        depreciation_cost = int(
            (Decimal(str(draft.distance_km)) * depr_per_km).to_integral_value(rounding=ROUND_HALF_UP)
        )
        depreciation_detail = f"{_fmt_km(draft.distance_km)}km × {int(depr_per_km)}원"
    else:
        depreciation_cost = 0
        depreciation_detail = ""

    is_fixed_meal = draft.employee_type in ("재택근무자", "식대정액 외부근무자")
    meal_cost = 0
    meal_detail = ""
    accommodation_cost = 0
    accommodation_detail = ""
    activity_cost = 0
    activity_detail = ""

    if draft.kind == "field_work":
        # 외근 식대: 일반 직원, 1~5일차 각 출발시간 13:00 미만 시 지급
        # 자정 넘어 다음날 새벽(07:00 이전) 도착한 연장 외근은 출발일 1일분만 판단
        fw_meal = int(cfg["fieldwork_meal"])
        if not is_fixed_meal:
            overnight_return = (
                days == 2
                and draft.arrival_time is not None
                and draft.arrival_time < time(7, 0)
                and not any(t is not None for t in draft.later_departure_times)
            )
            effective_days = 1 if overnight_return else min(days, 5)
            day_times: list[time | None] = [draft.departure_time]
            for idx in range(1, effective_days):
                t = draft.later_departure_times[idx - 1] if (idx - 1) < len(draft.later_departure_times) else None
                day_times.append(t)
            eligible_days = sum(1 for t in day_times if t is None or t < time(13, 0))
            meal_cost = eligible_days * fw_meal
            if meal_cost > 0:
                meal_detail = f"{eligible_days}일분 × {fw_meal:,}원"
        if days > 5:
            warnings.append("외근정산서 규정상 5일 초과 식대는 5일까지만 자동 계산됩니다. 필요 시 금액을 확인하세요.")
    else:
        # 출장 숙박비
        accomm_map = cfg["accommodation"]
        if draft.accommodation_region == "도서·특수지역":
            accommodation_cost = draft.special_accommodation_cost
            if accommodation_cost > 0:
                accommodation_detail = f"도서·특수 실비 {accommodation_cost:,}원"
        else:
            rate = int(accomm_map.get(draft.accommodation_region, 0))
            accommodation_cost = nights * rate
            if nights > 0 and rate > 0:
                accommodation_detail = f"{nights}박 × {rate:,}원"

        # 출장 활동비
        act_base = int(cfg["activity_base"])
        lunch = int(cfg["lunch_allowance"])
        extra = int(cfg["extra_support"])
        dep = draft.departure_time
        arr = draft.arrival_time

        day1_afternoon = dep is not None and dep.hour >= 12
        day1 = act_base if (is_fixed_meal or day1_afternoon) else (act_base + lunch)
        later_daily = act_base if is_fixed_meal else (act_base + lunch)
        later_days = max(days - 1, 0)

        early_dep = dep is not None and dep <= time(7, 0)
        late_arr = arr is not None and arr.hour < 7

        activity_cost = (
            day1
            + later_days * later_daily
            + later_days * extra
            + (extra if early_dep else 0)
            + (extra if late_arr else 0)
        )
        tags = [f"총 {days}일"]
        if day1_afternoon:
            tags.append("첫날 점심제외")
        if early_dep:
            tags.append("이른출발")
        if late_arr:
            tags.append("늦은도착")
        activity_detail = " · ".join(tags) + f" → {activity_cost:,}원"

    personal_card_credit = fuel_cost + transit_cost + toll_cost + other_cost
    other_credit = meal_cost + accommodation_cost + activity_cost + depreciation_cost
    total_amount = personal_card_credit + other_credit
    total_text = f"일금  {total_amount:,} 원정"

    account_class = resolve_account_class(draft)
    cost_type = "판관" if account_class == "판" else "제조"
    kind_label = "출장" if draft.kind == "business_trip" else "외근"
    debit_account = f"({account_class})여비교통비_{kind_label}"

    default_desc = (
        f"{draft.employee_name.strip()} {kind_label}비"
        f"({draft.start_date:%m-%d}~{draft.end_date:%m-%d})_{draft.project_code.strip()}"
    )
    description = (draft.description_override or "").strip() or default_desc
    cost_center = draft.department_name.strip() if draft.erp_site == "mfg" else draft.project_code.strip()

    lines: list[VoucherLine] = []
    seq = 1

    def add_pair(credit_account: str, evidence: str, amount: int) -> None:
        nonlocal seq
        lines.append(
            VoucherLine(
                line_no=f"{seq:04d}",
                account=debit_account,
                cost_type=cost_type,
                sub_account="",
                debit=amount,
                credit=0,
                description=description,
                evidence=evidence,
                department=draft.department_name.strip(),
                cost_center=cost_center,
                vendor=draft.employee_name.strip(),
            )
        )
        seq += 1
        lines.append(
            VoucherLine(
                line_no=f"{seq:04d}",
                account=credit_account,
                cost_type="",
                sub_account=draft.employee_name.strip(),
                debit=0,
                credit=amount,
                description=description,
                evidence=evidence,
                department=draft.department_name.strip(),
                cost_center=cost_center,
                vendor=draft.employee_name.strip(),
            )
        )
        seq += 1

    if personal_card_credit > 0 or draft.include_zero_pairs:
        add_pair("미지급비용_출장외개인카드", "신용카드-개인", personal_card_credit)
    if other_credit > 0 or draft.include_zero_pairs:
        add_pair("미지급비용_출장외근및식대외", "수취제외대상", other_credit)

    tsv_text = "\n".join("\t".join(line.to_tsv_cells()) for line in lines)

    return SettlementCalculation(
        kind=draft.kind,
        days=days,
        nights=nights,
        period_text=period_text,
        account_class=account_class,
        fuel_cost=fuel_cost,
        fuel_detail=fuel_detail,
        transit_cost=transit_cost,
        transit_detail=transit_detail,
        meal_cost=meal_cost,
        meal_detail=meal_detail,
        toll_cost=toll_cost,
        toll_detail=toll_detail,
        accommodation_cost=accommodation_cost,
        accommodation_detail=accommodation_detail,
        activity_cost=activity_cost,
        activity_detail=activity_detail,
        depreciation_cost=depreciation_cost,
        depreciation_detail=depreciation_detail,
        other_cost=other_cost,
        other_detail=other_detail,
        total_amount=total_amount,
        total_text=total_text,
        personal_card_credit=personal_card_credit,
        other_credit=other_credit,
        balanced=(total_amount == personal_card_credit + other_credit),
        accounting_date=f"{draft.end_date:%Y-%m-%d}",
        description=description,
        voucher_lines=lines,
        tsv_text=tsv_text,
        warnings=warnings,
    )
