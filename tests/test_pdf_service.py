from __future__ import annotations

from datetime import date, time
from io import BytesIO

from PIL import Image
from pypdf import PdfReader

from core.calculator import calculate_settlement
from core.models import SettlementDraft
from core.pdf_service import build_output_paths, html_to_pdf_bytes, merge_pdfs, render_settlement_html


def test_pdf_output_filenames(tmp_path):
    fw = SettlementDraft(kind="field_work", start_date=date(2026, 12, 17), end_date=date(2026, 12, 17))
    s_path, b_path = build_output_paths(fw, tmp_path)
    assert s_path.name == "외근정산서_2026-12-17.pdf"
    assert b_path.name == "필수첨부자료_2026-12-17.pdf"

    tr = SettlementDraft(kind="business_trip", start_date=date(2026, 12, 10), end_date=date(2026, 12, 10))
    ts_path, tb_path = build_output_paths(tr, tmp_path)
    assert ts_path.name == "출장정산서_2026-12-10.pdf"
    assert tb_path.name == "필수첨부자료_2026-12-10.pdf"


def test_generate_fieldwork_pdf_and_merge_bundle():
    draft = SettlementDraft(
        kind="field_work",
        employee_name="김진수",
        department_name="위성사업",
        start_date=date(2026, 12, 17),
        end_date=date(2026, 12, 17),
        departure_time=time(14, 0),
        arrival_time=time(18, 0),
        destination="한국항공우주연구원(대전)",
        project_name="위성간 라우팅 시험장치",
        project_code="CKS-26-002",
        result="납품 및 산출물 검수",
        distance_km=60,
        fuel_type="휘발유·경유",
        fuel_unit_price=1852,
    )
    calc = calculate_settlement(draft)
    html = render_settlement_html(draft, calc)
    assert "외근정산서" in html
    assert "16,550" in html
    assert "CKS-26-002" in html

    pdf_bytes = html_to_pdf_bytes(html)
    assert pdf_bytes.startswith(b"%PDF")
    reader = PdfReader(BytesIO(pdf_bytes))
    assert len(reader.pages) == 1

    # Create a tiny sample receipt PNG + second PDF attachment and merge
    img = Image.new("RGB", (400, 300), color=(240, 248, 255))
    img_buf = BytesIO()
    img.save(img_buf, format="PNG")

    merged = merge_pdfs(
        pdf_bytes,
        [
            ("외근계.pdf", pdf_bytes),
            ("영수증.png", img_buf.getvalue()),
        ],
    )
    merged_reader = PdfReader(BytesIO(merged))
    assert len(merged_reader.pages) == 3


def test_unwritable_output_dir_falls_back_gracefully(monkeypatch, tmp_path):
    from core import preferences

    blocked_dir = tmp_path / "readonly_exe_dir"
    blocked_dir.mkdir()
    fallback_dir = tmp_path / "fallback_downloads"

    real_writable = preferences._is_dir_writable

    def fake_writable(path):
        if path.resolve() == blocked_dir.resolve():
            return False
        return real_writable(path)

    monkeypatch.setattr(preferences, "get_browser_download_dir", lambda: blocked_dir)
    monkeypatch.setattr(preferences, "_is_dir_writable", fake_writable)
    monkeypatch.setattr(preferences, "_fallback_writable_dirs", lambda: [(fallback_dir, "다운로드 폴더")])

    resolved, notice = preferences.resolve_output_dir_with_fallback("")
    assert resolved == fallback_dir
    assert "다운로드 폴더" in notice


def test_default_output_dir_uses_browser_download_dir(monkeypatch, tmp_path):
    from core import preferences

    browser_dl = tmp_path / "EdgeDownloads"
    browser_dl.mkdir()
    monkeypatch.setattr(preferences, "get_browser_download_dir", lambda: browser_dl)

    resolved, notice = preferences.resolve_output_dir_with_fallback("")
    assert resolved == browser_dl
    assert notice == ""
