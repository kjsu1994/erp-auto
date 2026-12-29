from __future__ import annotations

from datetime import date, time
from pathlib import Path

from core.calculator import calculate_settlement
from core.excel_importer import import_excel_file
from core.models import SettlementDraft, TransitItem


def test_fieldwork_matches_user_exact_example():
    draft = SettlementDraft(
        kind="field_work",
        erp_site="pms",
        employee_name="김진수",
        employee_type="일반",
        department_name="위성사업",
        start_date=date(2026, 12, 17),
        end_date=date(2026, 12, 17),
        departure_time=time(14, 0),
        arrival_time=time(18, 0),
        destination="한국항공우주연구원(대전)",
        project_name="위성간 라우팅 성능검증을 위한 시험장치",
        project_code="CKS-26-002",
        result="납품 및 산출물 검수",
        distance_km=60,
        fuel_type="휘발유·경유",
        fuel_unit_price=1852,
    )
    calc = calculate_settlement(draft)

    assert calc.fuel_cost == 12350
    assert calc.meal_cost == 0
    assert calc.depreciation_cost == 4200
    assert calc.total_amount == 16550
    assert calc.personal_card_credit == 12350
    assert calc.other_credit == 4200
    assert calc.balanced is True
    assert calc.accounting_date == "2026-12-17"
    assert calc.description == "김진수 외근비(12-17~12-17)_CKS-26-002"

    assert len(calc.voucher_lines) == 4
    expected = [
        ("0001", "(제)여비교통비_외근", "제조", "", 12350, 0, "김진수 외근비(12-17~12-17)_CKS-26-002", "신용카드-개인", "위성사업", "CKS-26-002", "김진수"),
        ("0002", "미지급비용_출장외개인카드", "", "김진수", 0, 12350, "김진수 외근비(12-17~12-17)_CKS-26-002", "신용카드-개인", "위성사업", "CKS-26-002", "김진수"),
        ("0003", "(제)여비교통비_외근", "제조", "", 4200, 0, "김진수 외근비(12-17~12-17)_CKS-26-002", "수취제외대상", "위성사업", "CKS-26-002", "김진수"),
        ("0004", "미지급비용_출장외근및식대외", "", "김진수", 0, 4200, "김진수 외근비(12-17~12-17)_CKS-26-002", "수취제외대상", "위성사업", "CKS-26-002", "김진수"),
    ]
    for line, exp in zip(calc.voucher_lines, expected):
        assert (
            line.line_no,
            line.account,
            line.cost_type,
            line.sub_account,
            line.debit,
            line.credit,
            line.description,
            line.evidence,
            line.department,
            line.cost_center,
            line.vendor,
        ) == exp


def test_business_trip_matches_manual_4day_example():
    draft = SettlementDraft(
        kind="business_trip",
        erp_site="pms",
        employee_name="김예진",
        employee_type="일반",
        department_name="인사총무팀",
        start_date=date(2026, 6, 15),
        end_date=date(2026, 6, 18),
        departure_time=time(7, 0),
        arrival_time=time(17, 0),
        destination="하남기술사무소",
        project_name="광학장비",
        project_code="DOS-25-001",
        result="업무 협의",
        accommodation_region="서울·경기",
        distance_km=362,
        fuel_type="휘발유·경유",
        fuel_unit_price=2010,
        toll_amount=14700,
        other_amount=2000,
    )
    calc = calculate_settlement(draft)
    assert calc.days == 4
    assert calc.nights == 3
    assert calc.accommodation_cost == 210000
    assert calc.activity_cost == 140000
    assert calc.depreciation_cost == 25340
    assert calc.account_class == "판"
    assert calc.voucher_lines[0].account == "(판)여비교통비_출장"
    assert calc.voucher_lines[0].cost_type == "판관"


def test_mfg_cost_center_and_zero_pair_skip():
    draft = SettlementDraft(
        kind="field_work",
        erp_site="mfg",
        employee_name="홍길동",
        department_name="광학팀",
        start_date=date(2026, 12, 10),
        end_date=date(2026, 12, 10),
        departure_time=time(9, 0),
        arrival_time=time(17, 0),
        project_code="OPT-26-001",
    )
    calc = calculate_settlement(draft)
    assert calc.meal_cost == 12000
    assert calc.personal_card_credit == 0
    assert calc.other_credit == 12000
    # Zero personal card pair skipped -> 2 rows renumbered 0001, 0002
    assert len(calc.voucher_lines) == 2
    assert [ln.line_no for ln in calc.voucher_lines] == ["0001", "0002"]
    assert calc.voucher_lines[0].cost_center == "광학팀"


def test_import_existing_trip_xlsm_if_present():
    sample = Path(__file__).resolve().parent.parent.parent / "출장정산서_re.xlsm"
    if not sample.exists():
        return
    draft = import_excel_file(sample)
    calc = calculate_settlement(draft)
    assert draft.kind == "business_trip"
    assert draft.project_code == "PPP"
    assert calc.activity_cost == 30000
    assert calc.total_amount == 30000


def test_business_trip_activity_time_rules():
    base = dict(
        kind="business_trip",
        erp_site="pms",
        employee_name="김진수",
        department_name="위성사업",
        start_date=date(2026, 12, 24),
        end_date=date(2026, 12, 24),
        project_code="CKS-26-002",
    )
    # 1) 출발 >= 12:00 -> 점심식대 12,000원 제외 (18,000원)
    c_noon = calculate_settlement(SettlementDraft(**base, departure_time=time(12, 0), arrival_time=time(18, 0)))
    assert c_noon.activity_cost == 18000
    assert "첫날 점심제외" in c_noon.activity_detail

    c_before_noon = calculate_settlement(SettlementDraft(**base, departure_time=time(11, 59), arrival_time=time(18, 0)))
    assert c_before_noon.activity_cost == 30000
    assert "첫날 점심제외" not in c_before_noon.activity_detail

    # 2) 출발 <= 07:00 -> 이른출발 +5,000원
    c_early = calculate_settlement(SettlementDraft(**base, departure_time=time(6, 30), arrival_time=time(18, 0)))
    assert c_early.activity_cost == 35000
    assert "이른출발" in c_early.activity_detail

    c_early_edge = calculate_settlement(SettlementDraft(**base, departure_time=time(7, 0), arrival_time=time(18, 0)))
    assert c_early_edge.activity_cost == 35000
    assert "이른출발" in c_early_edge.activity_detail

    c_not_early = calculate_settlement(SettlementDraft(**base, departure_time=time(7, 1), arrival_time=time(18, 0)))
    assert c_not_early.activity_cost == 30000

    # 3) 도착 < 07:00 (자정~새벽 06:59) -> 늦은도착 +5,000원
    c_late = calculate_settlement(SettlementDraft(**base, departure_time=time(9, 0), arrival_time=time(1, 30)))
    assert c_late.activity_cost == 35000
    assert "늦은도착" in c_late.activity_detail

    c_not_late = calculate_settlement(SettlementDraft(**base, departure_time=time(9, 0), arrival_time=time(7, 0)))
    assert c_not_late.activity_cost == 30000

    # 4) 점심제외(12:00) + 늦은도착(01:30) 동시 적용 -> 18,000 + 5,000 = 23,000원
    c_combo = calculate_settlement(SettlementDraft(**base, departure_time=time(12, 0), arrival_time=time(1, 30)))
    assert c_combo.activity_cost == 23000
    assert "첫날 점심제외" in c_combo.activity_detail
    assert "늦은도착" in c_combo.activity_detail
