from __future__ import annotations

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
