from __future__ import annotations

from datetime import date, time
from typing import Literal
from pydantic import BaseModel, Field, field_validator


class TransitItem(BaseModel):
    mode: str = ""
    amount: int = Field(default=0, ge=0)


class SettlementDraft(BaseModel):
    kind: Literal["field_work", "business_trip"] = "field_work"
    erp_site: Literal["pms", "mfg"] = "pms"
    employee_name: str = ""
    employee_type: Literal["일반", "재택근무자", "식대정액 외부근무자"] = "일반"
    department_name: str = ""
    account_class_mode: Literal["auto", "pan", "je"] = "auto"

    start_date: date
    end_date: date
    departure_time: time | None = None
    arrival_time: time | None = None
    later_departure_times: list[time | None] = Field(default_factory=list)

    destination: str = ""
    project_name: str = ""
    project_code: str = ""
    result: str = ""

    accommodation_region: Literal["서울·경기", "기타지역", "도서·특수지역"] = "서울·경기"
    special_accommodation_cost: int = Field(default=0, ge=0)

    distance_km: float = Field(default=0.0, ge=0.0)
    fuel_type: Literal["휘발유·경유", "가스", "전기"] = "휘발유·경유"
    fuel_unit_price: int = Field(default=0, ge=0)

    toll_amount: int = Field(default=0, ge=0)
    toll_detail: str = ""
    other_amount: int = Field(default=0, ge=0)
    other_detail: str = ""
    transits: list[TransitItem] = Field(default_factory=list)

    include_zero_pairs: bool = False
    description_override: str | None = None

    @field_validator("departure_time", "arrival_time", mode="before")
    @classmethod
    def _empty_time_to_none(cls, v):
        if v is None or v == "":
            return None
        return v

    @field_validator("later_departure_times", mode="before")
    @classmethod
    def _clean_later_times(cls, v):
        if not v:
            return []
        return [None if (item is None or item == "") else item for item in v]


class VoucherLine(BaseModel):
    line_no: str
    account: str
    cost_type: str = ""
    sub_account: str = ""
    debit: int = 0
    credit: int = 0
    description: str = ""
    evidence: str = ""
    department: str = ""
    cost_center: str = ""
    vendor: str = ""

    def to_tsv_cells(self) -> list[str]:
        return [
            self.line_no,
            self.account,
            self.cost_type,
            self.sub_account,
            str(self.debit),
            str(self.credit),
            self.description,
            self.evidence,
            self.department,
            self.cost_center,
            self.vendor,
        ]


class SettlementCalculation(BaseModel):
    kind: Literal["field_work", "business_trip"]
    days: int
    nights: int
    period_text: str
    account_class: Literal["판", "제"]

    fuel_cost: int = 0
    fuel_detail: str = ""
    transit_cost: int = 0
    transit_detail: str = ""
    meal_cost: int = 0
    meal_detail: str = ""
    toll_cost: int = 0
    toll_detail: str = ""
    accommodation_cost: int = 0
    accommodation_detail: str = ""
    activity_cost: int = 0
    activity_detail: str = ""
    depreciation_cost: int = 0
    depreciation_detail: str = ""
    other_cost: int = 0
    other_detail: str = ""

    total_amount: int = 0
    total_text: str = ""
    personal_card_credit: int = 0
    other_credit: int = 0
    balanced: bool = True

    accounting_date: str = ""
    description: str = ""
    voucher_lines: list[VoucherLine] = Field(default_factory=list)
    tsv_text: str = ""
    warnings: list[str] = Field(default_factory=list)


class FillVoucherRequest(BaseModel):
    accounting_date: str
    employee_name: str
    project_code: str
    project_name: str = ""
    voucher_lines: list[VoucherLine]
    fill_management: bool = True
    clear_existing_rows: bool = True
    paste_mode: Literal["auto", "tsv_paste", "cell_by_cell"] = "auto"
