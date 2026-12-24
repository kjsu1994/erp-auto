from __future__ import annotations

from datetime import date, datetime, time, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

import openpyxl

from core.models import SettlementDraft, TransitItem


def _to_date(val: Any) -> date:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, (int, float)):
        return date(1899, 12, 30) + timedelta(days=int(val))
    if isinstance(val, str) and val.strip():
        return date.fromisoformat(val.strip()[:10])
    return date.today()


def _to_time(val: Any) -> time | None:
    if val is None or val == "":
        return None
    if isinstance(val, time):
        return val.replace(second=0, microsecond=0)
    if isinstance(val, datetime):
        return val.time().replace(second=0, microsecond=0)
    if isinstance(val, (int, float)):
        total_minutes = int(round(float(val) * 24 * 60)) % (24 * 60)
        return time(total_minutes // 60, total_minutes % 60)
    if isinstance(val, str) and ":" in val:
        parts = val.strip().split(":")
        return time(int(parts[0]), int(parts[1]))
    return None


def _to_int(val: Any) -> int:
    if val is None or val == "":
        return 0
    return int(round(float(val)))


def _to_float(val: Any) -> float:
    if val is None or val == "":
        return 0.0
    return float(val)


def _to_str(val: Any) -> str:
    return "" if val is None else str(val).strip()


def import_excel_bytes(raw_bytes: bytes, defaults: dict[str, Any] | None = None) -> SettlementDraft:
    wb = openpyxl.load_workbook(BytesIO(raw_bytes), data_only=True, read_only=True)
    try:
        sheet_names = wb.sheetnames
        if "외근정산서" in sheet_names:
            kind = "field_work"
            ws = wb["외근정산서"]
        elif "출장정산서" in sheet_names:
            kind = "business_trip"
            ws = wb["출장정산서"]
        else:
            raise ValueError("엑셀 파일에서 '외근정산서' 또는 '출장정산서' 시트를 찾지 못했습니다.")

        def cell(ref: str) -> Any:
            return ws[ref].value

        transits: list[TransitItem] = []
        for row in (16, 17, 18):
            mode = _to_str(cell(f"H{row}"))
            amount = _to_int(cell(f"I{row}"))
            if mode or amount:
                transits.append(TransitItem(mode=mode, amount=amount))

        later_times: list[time | None] = []
        if kind == "field_work":
            for row in (23, 24, 25, 26):
                later_times.append(_to_time(cell(f"I{row}")))

        emp_type = _to_str(cell("I4"))
        if emp_type not in ("일반", "재택근무자", "식대정액 외부근무자"):
            emp_type = "일반"

        fuel_type = _to_str(cell("I10"))
        if fuel_type not in ("휘발유·경유", "가스", "전기"):
            fuel_type = "휘발유·경유"

        accomm = _to_str(cell("I7")) if kind == "business_trip" else "서울·경기"
        if accomm not in ("서울·경기", "기타지역", "도서·특수지역"):
            accomm = "서울·경기"

        emp_name = (defaults or {}).get("employee_name", "")
        dept_name = (defaults or {}).get("department_name", "")
        for helper_sheet in ("실제입력화면", "자동"):
            if helper_sheet in sheet_names:
                hws = wb[helper_sheet]
                j2 = _to_str(hws["J2"].value)
                e3 = _to_str(hws["E3"].value)
                l2 = _to_str(hws["L2"].value)
                if not dept_name and j2:
                    dept_name = j2
                if not emp_name and (l2 or e3):
                    emp_name = l2 or e3
                break

        other_detail_cell = "E14" if kind == "field_work" else "E16"
        return SettlementDraft(
            kind=kind,
            erp_site=(defaults or {}).get("erp_site", "pms"),
            employee_name=emp_name,
            employee_type=emp_type,
            department_name=dept_name,
            start_date=_to_date(cell("I5")),
            end_date=_to_date(cell("I6")),
            departure_time=_to_time(cell("B7")),
            arrival_time=_to_time(cell("E7")),
            later_departure_times=later_times,
            destination=_to_str(cell("E4")),
            project_name=_to_str(cell("B5")),
            project_code=_to_str(cell("B6")),
            result=_to_str(cell("B8")),
            accommodation_region=accomm,
            special_accommodation_cost=_to_int(cell("I8")) if kind == "business_trip" else 0,
            distance_km=_to_float(cell("I9")),
            fuel_type=fuel_type,
            fuel_unit_price=_to_int(cell("I11")),
            toll_amount=_to_int(cell("I12")),
            toll_detail=_to_str(cell("E12")),
            other_amount=_to_int(cell("I13")),
            other_detail=_to_str(cell(other_detail_cell)),
            transits=transits,
        )
    finally:
        wb.close()


def import_excel_file(path: str | Path, defaults: dict[str, Any] | None = None) -> SettlementDraft:
    with open(path, "rb") as f:
        return import_excel_bytes(f.read(), defaults=defaults)
