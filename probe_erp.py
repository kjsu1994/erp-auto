"""
Phase 0 읽기 전용 실화면 진단 스크립트.
SystemEver 로그인 후 [회계 -> ESS회계 -> 전표입력] 화면을 열어둔 상태에서
엔터를 누르면 iframe / SpreadJS / 관리항목정보 / 회계일 구조를 JSON으로 진단합니다.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from erp.browser_manager import ErpBrowserManager
from erp.voucher_filler import inspect_context, save_probe_report


def main() -> None:
    site = "mfg" if (len(sys.argv) > 1 and sys.argv[1].lower() == "mfg") else "pms"
    mgr = ErpBrowserManager()
    print(f"[Phase 0 진단] Edge 브라우저로 SystemEver({site.upper()})를 엽니다...")
    mgr.launch_or_focus_erp(site)
    print()
    print("1. 열린 Edge 창에서 SystemEver에 로그인하세요.")
    print("2. [회계 -> ESS회계 -> 전표입력] 화면으로 이동하세요.")
    print("3. 준비가 되면 이 콘솔에서 Enter 키를 누르세요 (값 변경/저장 없음, 읽기 전용).")
    input("\n>>> 전표입력 화면이 보이면 Enter: ")

    report = mgr.execute(lambda: inspect_context(mgr.get_context_unlocked()))
    out_path = save_probe_report(report)

    print("\n=== 진단 요약 ===")
    print(f"- 사이트: {report['site']}")
    print(f"- 기표자/부서: {report['identity']}")
    print(f"- 메인 전표 그리드 감지: {report['main_voucher_found']}")
    if report["main_voucher"]:
        mv = report["main_voucher"]
        print(f"  · 시트명: {mv['sheetName']}, 행={mv['rowCount']}, 열={mv['colCount']}")
        print(f"  · 헤더: {mv['headers']}")
        print(f"  · 매핑: {mv['headerMap']}")
    print(f"- 하단 관리항목정보 그리드 감지: {report['management_grid_found']}")
    if report["management_grid"]:
        mg = report["management_grid"]
        print(f"  · 시트명: {mg['sheetName']}, 헤더: {mg['headers']}, 샘플행: {mg['sampleRows'][:4]}")
    print(f"\n상세 진단 JSON 저장됨: {out_path}")
    input("\n종료하려면 Enter를 누르세요 (Edge 창도 함께 닫힙니다)...")
    mgr.close()


if __name__ == "__main__":
    main()
