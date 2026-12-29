from __future__ import annotations

import re
from io import BytesIO
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from PIL import Image
from pypdf import PdfReader, PdfWriter

from core.models import SettlementCalculation, SettlementDraft
from core.paths import get_resource_root

TEMPLATES_DIR = get_resource_root() / "web" / "templates"
_jinja = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(["html"]),
)


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", name).strip().strip(".")
    return cleaned or "정산서"


def format_time_hhmm(val) -> str:
    if val is None:
        return ""
    return f"{val.hour:02d}:{val.minute:02d}"


def format_money(val: int) -> str:
    return "-" if val == 0 else f"{val:,}"


def _date_part_for_filename(draft: SettlementDraft) -> str:
    return (
        f"{draft.start_date:%Y-%m-%d}"
        if draft.start_date == draft.end_date
        else f"{draft.start_date:%Y-%m-%d}~{draft.end_date:%Y-%m-%d}"
    )


def build_pdf_base_name(draft: SettlementDraft) -> str:
    kind_kr = "출장정산서" if draft.kind == "business_trip" else "외근정산서"
    return sanitize_filename(f"{kind_kr}_{_date_part_for_filename(draft)}")


def build_bundle_base_name(draft: SettlementDraft) -> str:
    return sanitize_filename(f"필수첨부자료_{_date_part_for_filename(draft)}")


def render_settlement_html(draft: SettlementDraft, calc: SettlementCalculation) -> str:
    template_name = (
        "settlement_trip.html" if draft.kind == "business_trip" else "settlement_fieldwork.html"
    )
    template = _jinja.get_template(template_name)
    return template.render(
        draft=draft,
        calc=calc,
        pdf_title=build_pdf_base_name(draft),
        departure_str=format_time_hhmm(draft.departure_time),
        arrival_str=format_time_hhmm(draft.arrival_time),
        fmt_money=format_money,
    )


def html_to_pdf_bytes(html: str) -> bytes:
    """Render HTML to exact A4 PDF using locally installed Edge via Playwright headless."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        try:
            page = browser.new_page()
            page.set_content(html, wait_until="load")
            pdf_bytes = page.pdf(
                format="A4",
                print_background=True,
                margin={"top": "14mm", "right": "14mm", "bottom": "14mm", "left": "14mm"},
            )
            return pdf_bytes
        finally:
            browser.close()


def _image_bytes_to_pdf_bytes(raw: bytes) -> bytes:
    img = Image.open(BytesIO(raw))
    if img.mode in ("RGBA", "P", "LA"):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        if img.mode == "P":
            img = img.convert("RGBA")
        bg.paste(img, mask=img.split()[-1] if img.mode in ("RGBA", "LA") else None)
        img = bg
    elif img.mode != "RGB":
        img = img.convert("RGB")
    buf = BytesIO()
    img.save(buf, format="PDF", resolution=150.0)
    return buf.getvalue()


def merge_pdfs(
    settlement_pdf_bytes: bytes,
    attachments: list[tuple[str, bytes]],
) -> bytes:
    writer = PdfWriter()

    def append_pdf(pdf_raw: bytes) -> None:
        reader = PdfReader(BytesIO(pdf_raw))
        for page in reader.pages:
            writer.add_page(page)

    append_pdf(settlement_pdf_bytes)

    for filename, raw in attachments:
        ext = Path(filename).suffix.lower()
        if ext == ".pdf":
            append_pdf(raw)
        elif ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            append_pdf(_image_bytes_to_pdf_bytes(raw))
        else:
            raise ValueError(f"지원하지 않는 증빙 파일 형식입니다: {filename}")

    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def _unique_pdf_path(out_dir: Path, base_name: str) -> Path:
    candidate = out_dir / f"{base_name}.pdf"
    counter = 2
    while candidate.exists():
        candidate = out_dir / f"{base_name}_{counter}.pdf"
        counter += 1
    return candidate


def build_output_paths(
    draft: SettlementDraft,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    settlement_path = _unique_pdf_path(out_dir, build_pdf_base_name(draft))
    bundle_path = _unique_pdf_path(out_dir, build_bundle_base_name(draft))
    return settlement_path, bundle_path
