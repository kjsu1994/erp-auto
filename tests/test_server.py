from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from web.server import app

client = TestClient(app)


def test_index_and_calculate_api():
    r_home = client.get("/")
    assert r_home.status_code == 200
    assert "출장·외근 정산 자동화" in r_home.text

    r_calc = client.post(
        "/api/calculate",
        json={
            "kind": "field_work",
            "erp_site": "pms",
            "employee_name": "김진수",
            "department_name": "위성사업",
            "start_date": "2026-12-17",
            "end_date": "2026-12-17",
            "departure_time": "14:00",
            "arrival_time": "18:00",
            "destination": "한국항공우주연구원(대전)",
            "project_name": "위성간 라우팅 시험장치",
            "project_code": "CKS-26-002",
            "result": "납품 및 검수",
            "distance_km": 60,
            "fuel_type": "휘발유·경유",
            "fuel_unit_price": 1852,
        },
    )
    assert r_calc.status_code == 200
    body = r_calc.json()
    assert body["total_amount"] == 16550
    assert len(body["voucher_lines"]) == 4


def test_pdf_preview_api():
    r = client.post(
        "/api/pdf/preview",
        json={
            "kind": "field_work",
            "employee_name": "김진수",
            "department_name": "위성사업",
            "start_date": "2026-12-17",
            "end_date": "2026-12-17",
            "departure_time": "14:00",
            "arrival_time": "18:00",
            "project_code": "CKS-26-002",
            "distance_km": 60,
            "fuel_unit_price": 1852,
        },
    )
    assert r.status_code == 200
    assert "외근정산서" in r.text
    assert "16,550" in r.text


def test_recent_projects_max_three_and_delete_api(tmp_path, monkeypatch):
    import core.preferences as prefs_mod

    monkeypatch.setattr(prefs_mod, "PREFS_PATH", tmp_path / "prefs.json")

    for i in range(1, 5):
        r = client.post(
            "/api/preferences",
            json={"project_code": f"PJT-00{i}", "project_name": f"프로젝트 {i}"},
        )
        assert r.status_code == 200

    recents = client.get("/api/preferences").json()["preferences"]["recent_projects"]
    assert [p["code"] for p in recents] == ["PJT-004", "PJT-003", "PJT-002"]

    r_del = client.delete("/api/preferences/recent-projects", params={"code": "PJT-003"})
    assert r_del.status_code == 200
    recents_after = r_del.json()["preferences"]["recent_projects"]
    assert [p["code"] for p in recents_after] == ["PJT-004", "PJT-002"]

    # Reload from disk to verify persistence
    recents_reloaded = client.get("/api/preferences").json()["preferences"]["recent_projects"]
    assert [p["code"] for p in recents_reloaded] == ["PJT-004", "PJT-002"]


def test_erp_launch_uses_auto_login_when_credentials_saved(monkeypatch):
    import web.server as srv

    called = {}

    monkeypatch.setattr(
        srv,
        "load_credentials",
        lambda: {"user_id": "tester@imtplus.com", "password": "secret", "auto_login": True},
    )

    def _fake_auto_login(site, user_id, password, focus_ui_after=True):
        called["mode"] = "auto_login"
        called["site"] = site
        called["user_id"] = user_id
        called["focus_ui_after"] = focus_ui_after
        return {"ok": True, "logged_in": True, "voucher_ready": True, "message": "자동 로그인 및 전표입력 화면 연결 완료!"}

    monkeypatch.setattr(srv.browser_mgr, "auto_login_and_open_voucher", _fake_auto_login)
    r = client.post("/api/erp/launch", json={"site": "pms", "navigate": False})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["auto_login_used"] is True
    assert called == {"mode": "auto_login", "site": "pms", "user_id": "tester@imtplus.com", "focus_ui_after": False}


def test_erp_launch_falls_back_when_no_credentials(monkeypatch):
    import web.server as srv

    called = {}
    monkeypatch.setattr(srv, "load_credentials", lambda: None)

    def _fake_launch(site, navigate_if_different=False):
        called["mode"] = "plain_launch"
        called["site"] = site
        return {"launched": True, "url": "https://pms.systemevererp.com/", "page_count": 1}

    monkeypatch.setattr(srv.browser_mgr, "launch_or_focus_erp", _fake_launch)
    r = client.post("/api/erp/launch", json={"site": "mfg", "navigate": False})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["auto_login_used"] is False
    assert called == {"mode": "plain_launch", "site": "mfg"}


def test_bundle_pdf_writes_single_file_and_step2_default_leaves_zero_files(tmp_path, monkeypatch):
    import json
    from io import BytesIO
    from PIL import Image
    import core.preferences as prefs_mod
    import web.server as srv
    from erp.approval_workflow import TEMP_AUTO_PDF_DIR

    monkeypatch.setattr(prefs_mod, "PREFS_PATH", tmp_path / "prefs.json")

    # Minimal valid 1-page PDF stub returned by render_pdf_bytes
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    pdf_buf = BytesIO()
    w.write(pdf_buf)
    stub_pdf = pdf_buf.getvalue()

    monkeypatch.setattr(srv.browser_mgr, "render_pdf_bytes", lambda _html: stub_pdf)

    img_buf = BytesIO()
    Image.new("RGB", (120, 80), color=(240, 240, 255)).save(img_buf, format="PNG")
    png_bytes = img_buf.getvalue()

    draft_json = json.dumps(
        {
            "kind": "field_work",
            "employee_name": "김진수",
            "department_name": "위성사업",
            "start_date": "2026-12-24",
            "end_date": "2026-12-24",
            "project_code": "CKS-26-002",
        },
        ensure_ascii=False,
    )

    # 1) Bundle mode MUST write ONLY 1 file (*_증빙통합.pdf), NOT an extra standalone PDF!
    bundle_dir = tmp_path / "bundle_out"
    step2_dir = tmp_path / "step2_out"
    monkeypatch.setattr(
        srv,
        "resolve_output_dir_with_fallback",
        lambda raw: (Path(raw), ""),
    )
    bundle_dir.mkdir(parents=True, exist_ok=True)
    r_b = client.post(
        "/api/pdf/generate",
        data={"draft_json": draft_json, "mode": "bundle", "output_dir": str(bundle_dir)},
        files=[("files", ("영수증.png", png_bytes, "image/png"))],
    )
    assert r_b.status_code == 200, r_b.text
    pdfs_in_bundle_dir = list(bundle_dir.glob("*.pdf"))
    assert len(pdfs_in_bundle_dir) == 1
    assert pdfs_in_bundle_dir[0].name == "필수첨부자료_2026-12-24.pdf"
    assert r_b.json()["settlement_path"] == ""

    # 2) Step 2 default (keep_pdf_in_output_dir=false) MUST leave 0 files in output_dir AND 0 in TEMP_AUTO_PDF_DIR!
    seen_attached = {}

    def _fake_execute(fn):
        return fn()

    def _fake_save_and_prepare(_ctx, pdf_path):
        seen_attached["existed_during_upload"] = pdf_path.is_file()
        seen_attached["name"] = pdf_path.name
        return {
            "success": True,
            "steps": [],
            "slip_no": "20261224-00001",
            "pdf_path": str(pdf_path),
            "attached_file": pdf_path.name,
            "final_approval_submitted": False,
        }

    monkeypatch.setattr(srv.browser_mgr, "execute", _fake_execute)
    monkeypatch.setattr(srv.browser_mgr, "get_context_unlocked", lambda: None)
    monkeypatch.setattr(srv, "save_and_prepare_approval", _fake_save_and_prepare)

    r_s2 = client.post(
        "/api/erp/prepare-approval",
        data={
            "draft_json": draft_json,
            "output_dir": str(step2_dir),
            "existing_pdf_path": "",
            "keep_pdf_in_output_dir": "false",
        },
        files=[("files", ("영수증.png", png_bytes, "image/png"))],
    )
    assert r_s2.status_code == 200, r_s2.text
    body = r_s2.json()
    assert body["pdf_saved_locally"] is False
    assert body["pdf_path"] == ""
    assert seen_attached["existed_during_upload"] is True
    assert seen_attached["name"] == "필수첨부자료_2026-12-24.pdf"
    assert not step2_dir.exists() or len(list(step2_dir.glob("*.pdf"))) == 0
    assert not (TEMP_AUTO_PDF_DIR / seen_attached["name"]).exists()

    # 3) Step 2 with keep_pdf_in_output_dir=true saves ONLY 1 file in output_dir!
    step2_dir.mkdir(parents=True, exist_ok=True)
    r_s2_keep = client.post(
        "/api/erp/prepare-approval",
        data={
            "draft_json": draft_json,
            "output_dir": str(step2_dir),
            "existing_pdf_path": "",
            "keep_pdf_in_output_dir": "true",
        },
        files=[("files", ("영수증.png", png_bytes, "image/png"))],
    )
    assert r_s2_keep.status_code == 200, r_s2_keep.text
    assert r_s2_keep.json()["pdf_saved_locally"] is True
    kept_pdfs = list(step2_dir.glob("*.pdf"))
    assert len(kept_pdfs) == 1 and kept_pdfs[0].name == "필수첨부자료_2026-12-24.pdf"

    # 4) Native Save-As dialog (prompt_save=true): chosen path writes directly & cancel writes nothing
    custom_save = tmp_path / "picked" / "직접지정_정산서.pdf"
    monkeypatch.setattr(srv.browser_mgr, "prompt_save_pdf_path", lambda _d, _fn: (True, custom_save))
    r_picked = client.post(
        "/api/pdf/generate",
        data={"draft_json": draft_json, "mode": "settlement", "output_dir": "", "prompt_save": "true"},
    )
    assert r_picked.status_code == 200 and r_picked.json()["cancelled"] is False
    assert custom_save.is_file()

    monkeypatch.setattr(srv.browser_mgr, "prompt_save_pdf_path", lambda _d, _fn: (True, None))
    r_cancel = client.post(
        "/api/pdf/generate",
        data={"draft_json": draft_json, "mode": "settlement", "output_dir": "", "prompt_save": "true"},
    )
    assert r_cancel.status_code == 200 and r_cancel.json()["cancelled"] is True
    assert r_cancel.json()["primary_path"] == ""


def test_pdf_preview_doc_and_open_url_allowlist(monkeypatch):
    import webbrowser

    r = client.post(
        "/api/pdf/preview-doc",
        json={
            "kind": "field_work",
            "employee_name": "김진수",
            "department_name": "위성사업",
            "start_date": "2026-12-24",
            "end_date": "2026-12-24",
            "departure_time": "09:00",
            "arrival_time": "18:00",
            "project_code": "CKS-26-002",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["token"]
    assert body["url"].startswith("/api/pdf/preview-doc/")
    assert "외근정산서" in body["html"]

    r_doc = client.get(body["url"])
    assert r_doc.status_code == 200
    assert "text/html" in r_doc.headers.get("content-type", "")
    assert "외근정산서" in r_doc.text

    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda u: opened.append(u) or True)
    local_preview_url = f"http://127.0.0.1:8765{body['url']}"
    r_open_ok = client.post("/api/app/open-url", json={"url": local_preview_url})
    assert r_open_ok.status_code == 200
    assert opened == [local_preview_url]

    r_open_bad = client.post("/api/app/open-url", json={"url": "http://127.0.0.1:8765/api/credentials"})
    assert r_open_bad.status_code == 400


def test_open_folder_resolves_file_with_spaces_commas_and_missing_file_parent(tmp_path, monkeypatch):
    import web.server as srv

    called = []
    monkeypatch.setattr(srv, "_open_path_in_explorer", lambda p: called.append(p))

    tricky_dir = tmp_path / "저장 폴더 (외근, 출장)"
    tricky_dir.mkdir(parents=True)
    tricky_pdf = tricky_dir / "외근정산서_2026-12-29.pdf"
    tricky_pdf.write_bytes(b"%PDF-1.4")

    r1 = client.post("/api/open-folder", json={"path": str(tricky_pdf)})
    assert r1.status_code == 200
    assert called[-1] == tricky_pdf

    # If file was moved/deleted later, still opens its parent directory instead of falling back to C:\
    tricky_pdf.unlink()
    r2 = client.post("/api/open-folder", json={"path": str(tricky_pdf)})
    assert r2.status_code == 200
    assert called[-1] == tricky_dir
