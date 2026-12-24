# IMT 출장·외근 정산 & SystemEver ERP 자동화

> **Python + Playwright(CDP) + FastAPI** 기반의 웹 자동화 및 단일 EXE 배포 애플리케이션입니다.  
> 출장·외근 정산서 작성, 증빙 PDF 병합, SystemEver ESS회계 전표입력·관리항목 바인딩·전표 저장·전자결재 PDF 첨부까지 자동화하며, **다른 엔터프라이즈 웹 시스템(ERP·그룹웨어·사내 포털)을 자동화할 때 그대로 참고할 수 있는 아키텍처 레퍼런스**를 겸합니다.

---

## 목차

1. [주요 기능 및 안전 원칙](#1-주요-기능-및-안전-원칙)
2. [시스템 아키텍처](#2-시스템-아키텍처)
3. [빠른 시작 (사용자 가이드)](#3-빠른-시작-사용자-가이드)
4. [기술 스택](#4-기술-스택)
5. [프로젝트 구조](#5-프로젝트-구조)
6. [웹 자동화 핵심 기술 레퍼런스 (타 사이트 적용 가이드)](#6-웹-자동화-핵심-기술-레퍼런스-타-사이트-적용-가이드)
7. [다른 웹사이트에 이 패턴을 적용하는 5단계 플레이북](#7-다른-웹사이트에-이-패턴을-적용하는-5단계-플레이북)
8. [실전 트러블슈팅 노트 (실제 해결 사례)](#8-실전-트러블슈팅-노트-실제-해결-사례)
9. [개발 · 테스트 · EXE 빌드](#9-개발--테스트--exe-빌드)
10. [보안 및 개인정보 설계](#10-보안-및-개인정보-설계)

---

## 1. 주요 기능 및 안전 원칙

### 핵심 기능
- **엑셀 없는 실시간 정산 계산**: `config/rules.json` 규정 단가 기반 유류대·식대·숙박비·활동비·차량감가상각비 자동 계산 및 2~4행 분개(`0001`~`0004`, 0원 쌍 자동 생략) 생성
- **기존 엑셀 불러오기 (전환기 지원)**: `외근정산서` / `출장정산서` `.xlsm` 파일 업로드 자동 파싱
- **A4 정산서 PDF 출력 및 증빙 병합**:
  - 파일명 규칙: `외근정산서_YYYY-MM-DD.pdf`, `출장정산서_YYYY-MM-DD.pdf`, `..._증빙통합.pdf`
  - 기본 저장 위치: 실행 파일 폴더(`.`), 읽기 전용/임시 압축 폴더 실행 시 `다운로드 → 문서 → AppData` 자동 폴백
  - 이미 실행 중인 Edge의 CDP `Page.printToPDF`를 1순위로 사용하여 ~0.3초 만에 깨짐 없는 한글 PDF 생성
- **자동 로그인 및 `전표입력` 자동 진입**:
  - Windows DPAPI 암호화로 계정을 로컬에만 저장
  - 즐겨찾기에 `전표입력`이 없는 계정도 `회계 → [ESS] 회계 → ProcessMenu(.programArea)` 경로로 자동 진입
- **2단계 안전한 ERP 자동화**:
  - **1단계 (`ERP 전표 + 관리항목 입력`)**: 회계일(다일 출장 마지막 날) → 메인 전표 붙여넣기(거래처 포함) → 행별 더블클릭 → 하단 `관리항목정보`(거래처·프로젝트번호) 코드도움 자동 선택 및 숨겨진 내부코드 바인딩 검증
  - **2단계 (`저장 → 결재상신 열기 + PDF 첨부`)**: 사전 차대 검증(`차변 == 대변 > 0`) → `저장` → 전표번호(`#txtSlipMstID_txt`) 발급 확인 → 전자결재 창 진입 → PDF 자동 첨부 → **최종 `[결재 상신]` 직전에서 자동 정지**
  - 스마트 이어하기(Resume-Safe): 이미 수동으로 저장했거나 전자결재 창이 열려 있어도 중복 저장 없이 다음 단계부터 실행

### 안전 불변 조건 (Human-in-the-Loop)
- **최종 `[결재 상신]` 버튼(`#btnLiteGWSave`)은 코드에서 절대 호출하지 않습니다.**
- 사용자가 오른쪽 실제 ERP 화면에서 `[수신(팀장)]` 지정 및 첨부파일·금액을 확인한 뒤 직접 `[결재 상신]`을 클릭합니다.
- 1단계에서 코드도움 검색 결과가 0건인 잘못된 코드(미등록 프로젝트/부서)가 감지되면 즉시 중단하고 해당 입력란을 표시합니다.

---

## 2. 시스템 아키텍처

대부분의 사내 ERP·금융·그룹웨어는 보안 헤더(`X-Frame-Options: SAMEORIGIN`, `CSP frame-ancestors`)로 외부 `<iframe>` 임베딩을 차단합니다. 따라서 보안 헤더를 우회하는 대신 **실제 Microsoft Edge 창 2개를 CDP로 좌/우 자동 분할 배치**합니다.

```mermaid
flowchart LR
    subgraph Left["좌측 Edge 창 (~500px)"]
        UI["로컬 정산 UI\n(HTML / CSS / JS)"]
    end

    subgraph Local["로컬 백엔드 (Python)"]
        API["FastAPI + Uvicorn\n127.0.0.1:8765~8794"]
        CORE["core/\n계산·PDF·DPAPI·설정"]
        WORKER["ErpBrowserManager\n전용 Playwright 스레드"]
        ENG["erp/\n전표 입력·결재 준비"]
    end

    subgraph Right["우측 Edge 창 (나머지 너비)"]
        ERP["실제 SystemEver ERP\n(로그인·iframe·SpreadJS·전자결재)"]
    end

    UI <-->|"HTTP / JSON"| API
    API --> CORE
    API --> WORKER
    WORKER --> ENG
    ENG <-->|"Playwright / CDP\n+ spread_bridge.js"| ERP
```

> **1,360px 미만 디스플레이**에서는 자동으로 **단일 최대화 2탭 모드**로 폴백합니다.

---

## 3. 빠른 시작 (사용자 가이드)

### 방법 A. 단일 EXE 실행 (일반 사용자 · 배포용)
1. [GitHub Releases](https://github.com/kjsu1994/erp-auto/releases)에서 **`출장외근정산자동화.exe`**를 내려받아 원하는 폴더에 저장합니다. (Python 설치 불필요, 소스코드 미노출)
2. 더블클릭해 실행하면 좌측 정산 패널과 우측 SystemEver ERP 창이 나란히 열립니다.
3. 상단 **`자동로그인`** 버튼에서 ERP ID/PW를 한 번 저장하면 다음 실행부터 로그인 → `전표입력` 화면까지 자동 연결됩니다.

### 방법 B. 배치 파일 실행 (개발 · 소스 수정용)
1. **`출장외근자동화.bat`** 더블클릭 (최초 1회 `%LOCALAPPDATA%\IMTPlus\erp_auto_venv` 가상환경 및 패키지 자동 설치)
2. 콘솔 창 없이 `pythonw.exe`로 백그라운드 실행되며, 좌측 UI 창을 닫으면 서버도 자동 종료됩니다.

### 업무 흐름
1. 정산 유형(`외근`/`출장`), 사이트(`세종 PMS`/`대전 MFG`), 기간·시간·프로젝트·거리·증빙 파일 입력
2. **`▶ 1단계: ERP 전표 + 관리항목 입력`** 클릭 → 오른쪽 ERP 전표·금액 검토
3. **`▶ 2단계: 저장 → 결재상신 열기 + PDF 첨부`** 클릭
4. 오른쪽 전자결재 화면에서 **`[수신(팀장)]`** 지정 및 첨부파일 확인 후 직접 **`[결재 상신]`** 클릭

---

## 4. 기술 스택

| 영역 | 기술 | 선정 이유 |
|---|---|---|
| 브라우저 자동화 | **Playwright (Python) + CDP** | `iframe` 중첩, 파일 선택창 없는 업로드, 네트워크/다이얼로그 제어, 속도 면에서 Selenium 대비 우수 |
| 대상 브라우저 | **시스템 Edge (`channel="msedge"`)** | Windows 기본 내장 → 배포 파일에 300MB 크로미움 바이너리 미포함 가능 |
| 로컬 백엔드 | **FastAPI + Uvicorn** | 경량 비동기 HTTP API, Pydantic 검증, 정적 파일 서빙 통합 |
| PDF 생성 · 병합 | **CDP `Page.printToPDF` + Jinja2 + pypdf + Pillow** | 한글 폰트 깨짐 없는 정확한 A4 렌더링 + PDF/이미지 원스톱 병합 |
| 보안 자격증명 | **Windows DPAPI (`ctypes` `CryptProtectData`)** | 별도 키 하드코딩 없이 현재 PC · 현재 Windows 계정으로만 복호화 |
| 엑셀 호환 | **openpyxl** | 기존 `.xlsm` 정산서 선택적 불러오기 |
| 배포 패키징 | **PyInstaller (`--onefile --noconsole`)** | 단일 EXE 배포, 콘솔 창 숨김, 아이콘/리소스 내장 |
| 테스트 | **pytest + Mock HTML Fixture** | 운영 서버 없이 `iframe` · SpreadJS · 결재 모달 흐름을 완전 자동 검증 |

---

## 5. 프로젝트 구조

```text
erp_auto/
├─ run.py                        # 앱 진입점 (포트 탐색, 백그라운드 로깅, Edge 실행, 자동 종료 감시)
├─ probe_erp.py                  # Phase 0 읽기 전용 DOM/iframe/SpreadJS 진단 도구
├─ build_dist.ps1                # PyInstaller 단일 EXE 빌드 스크립트 (AV 잠금 재시도 포함)
├─ 출장외근자동화.bat             # 순수 ASCII 개발자/로컬 원클릭 실행기
├─ requirements.txt              # Python 의존성
├─ logo.png                      # 원본 투명 배경 로고
├─ config/
│  └─ rules.json                 # 정산 규정 단가 (유류 연비, 식대, 숙박비, 감가상각비 등)
├─ core/
│  ├─ paths.py                   # 개발/PyInstaller(--onefile) 리소스·실행 경로 추상화
│  ├─ models.py                  # Pydantic 데이터 모델 (SettlementDraft, VoucherLine 등)
│  ├─ calculator.py              # 엑셀 산식 100% 이식 정산 계산 & 분개 생성
│  ├─ excel_importer.py          # 기존 .xlsm 불러오기
│  ├─ pdf_service.py             # Jinja2 A4 HTML 렌더링 + 이미지→PDF + 병합 + 파일명 규칙
│  ├─ preferences.py             # 사용자 설정 저장 + 쓰기 권한 테스트 기반 출력 폴더 폴백
│  └─ credentials.py             # Windows DPAPI 자격증명 암호화 저장/복호화
├─ erp/
│  ├─ browser_manager.py         # 전용 Playwright 워커 스레드, 2창 분할, 자동로그인, 3단계 PDF 엔진
│  ├─ spread_bridge.js           # 페이지 주입형 SpreadJS/DOM 읽기·좌표·코드도움 브리지
│  ├─ voucher_filler.py          # 1단계: 회계일, Win32 클립보드 붙여넣기, 내부코드 검증, 관리항목 입력
│  └─ approval_workflow.py       # 2단계: 차대 검증, 저장, 결재상신 진입, %TEMP% 스테이징 PDF 첨부
├─ web/
│  ├─ server.py                  # FastAPI 엔드포인트 (/api/calculate, /api/pdf/*, /api/erp/*)
│  ├─ templates/                 # A4 정산서 HTML 템플릿 (외근/출장)
│  └─ static/                    # 좌측 컴팩트 패널 UI (HTML/CSS/JS) 및 풀블리드 로고(png/ico)
└─ tests/
   ├─ fixture_systemever.html    # 중첩 iframe · 모의 SpreadJS · 모달 · 파일업로드 픽스처
   ├─ test_calculator.py         # 정산 산식 및 분개 테스트
   ├─ test_credentials.py        # DPAPI 왕복 및 평문 미노출 테스트
   ├─ test_pdf_service.py        # PDF 생성·병합·파일명·읽기 전용 폴백 테스트
   ├─ test_voucher_filler.py     # iframe SpreadJS 입력·다중매칭 최상단·다일 출장 회계일 테스트
   ├─ test_approval_workflow.py  # 저장 차단·결재 진입·PDF 첨부·중복 저장 방지 테스트
   ├─ test_server.py             # FastAPI API 테스트
   └─ test_full_e2e.py           # 실제 로컬 서버 + Edge 통합 E2E 테스트
```

---

## 6. 웹 자동화 핵심 기술 레퍼런스 (타 사이트 적용 가이드)

다른 웹사이트를 자동화할 때 재사용할 수 있는 **검증된 핵심 패턴**입니다.

### 6.1 Playwright 전용 워커 스레드 & 비차단 상태 조회
Playwright Python `sync_api` 객체는 **생성된 스레드에서만 호출**할 수 있습니다. FastAPI처럼 요청이 여러 스레드에서 들어오는 서버에서는 반드시 단일 워커 스레드와 `queue.Queue`로 직렬화해야 합니다. (`erp/browser_manager.py`)

```python
def execute(self, fn: Callable[[], T]) -> T:
    self._ensure_thread()
    resp_q: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)
    self._tasks.put((fn, resp_q))
    ok, payload = resp_q.get()
    if ok:
        return payload
    raise payload
```
- **팁**: `/api/preferences` 같은 가벼운 조회 API가 워커 스레드를 기다리다 데드락에 걸리지 않도록, 브라우저 상태(`status()`)는 **캐시된 딕셔너리(`_cached_status`)**를 반환하세요.

### 6.2 `iframe` 보안 우회 없는 2창 자동 배치 (CDP `Browser.setWindowBounds`)
`X-Frame-Options`가 걸린 사이트는 `iframe`에 넣지 말고, Edge 창 2개를 띄워 모니터 작업 영역(`screen.availWidth/Height`) 기준으로 자동 정렬합니다.
- **주의**: Playwright에서 브라우저 창 크기에 맞춰 뷰포트가 자연스럽게 늘어나게 하려면 **`new_context(no_viewport=True)`**를 써야 합니다 (`viewport=None`은 기본 `1280×720`으로 고정되는 함정이 있음).

### 6.3 중첩 `iframe` 탐색 & 좌표 변환
엔터프라이즈 웹앱은 메뉴·본문·결재창이 모두 별도 `<iframe>`입니다.
- `page.frames` 전체를 순회하며 URL·DOM 특징으로 대상 프레임을 동적 탐색합니다.
- 프레임 내부 좌표를 `page.mouse.click(x, y)`로 누르려면 부모 `iframe`의 `bounding_box()` 오프셋을 루트까지 누적 합산합니다 (`_frame_offset`).
- SpreadJS 같은 가상 스크롤/캔버스 그리드에서는 `getCellRect()`가 `NaN`이나 `width <= 0`을 반환할 수 있으므로 **반드시 `Number.isFinite()` / `math.isfinite()` 검증**을 거친 뒤 클릭하세요.

### 6.4 `<canvas>` 스프레드시트(SpreadJS / RealGrid / AG-Grid) 하이브리드 공략
일반 HTML `<table>`이 아닌 `<canvas>` 그리드는 DOM 셀이 존재하지 않습니다.
- **읽기 & 좌표 계산 → 주입형 JS 브리지 (`erp/spread_bridge.js`)**:
  - `GC.Spread.Sheets.findControl(host)` 등으로 컨트롤 인스턴스를 찾아 헤더 매핑, 셀 좌표(`getCellRect`), **화면엔 숨겨진 내부코드 컬럼(`*내부코드`)**을 읽어냅니다.
- **쓰기 → 실제 OS/사용자 이벤트**:
  - JS `setValue()`로 값만 강제 주입하면 서버 검증·내부코드 바인딩 이벤트가 타지 않습니다.
  - **Win32 클립보드(`CF_UNICODETEXT`, 줄바꿈 반드시 CRLF `\r\n`) + `Ctrl+V`**, **셀 더블클릭 → 코드도움 검색 → Enter/선택**을 조합해 사람이 입력한 것과 동일한 이벤트를 발생시킵니다.
  - 클립보드가 DLP/샌드박스에 막힐 때를 대비해 `ClipboardEvent('paste')` 폴백도 함께 둡니다.

### 6.5 한글/유니코드 IME 독립 입력
Windows에서 한영키 상태나 원격 환경에 따라 `page.keyboard.type("김진수")`가 깨지거나 무시될 수 있습니다.

```python
def _enter_text(page, text: str) -> None:
    if text.isascii():
        page.keyboard.type(text, delay=20)
    else:
        page.keyboard.insert_text(text)  # IME 조합 완료 텍스트 직접 주입
```

### 6.6 코드도움 팝업 다중 매칭 우선순위
동일 접두어가 여러 건 검색되는 코드(예: `PPP`) 때문에 무조건 오류 중단하면 실무성이 떨어집니다.
- 우선순위: **완전일치(`===`) → 토큰 일치(`_CODE_`, `(CODE)`) → 부분 일치(`includes`)** 순으로 **최상단 항목 자동 선택**
- **0건 일치(오타/미등록 코드)**만 Fail-Fast로 즉시 중단
- 다중 매칭 중 최상단을 선택한 경우 UI에 안내 경고(`후보 N건 중 최상단 자동 선택`)를 표시해 사용자가 눈으로 바로 검증할 수 있게 함

### 6.7 숨겨진 `<input type="file">` 업로드 + 보안 디스크 스테이징 + 초기화 대기
겉보기엔 `Drag & Drop` 영역이라도 대부분 내부에 `<input type="file" style="display:none">`이 숨겨져 있습니다. (`erp/approval_workflow.py`)
1. **초기화 완료 신호 대기**:
   - 로딩 스피너(`#divOpenPageLoading`) 숨김 확인
   - 프레임워크 이벤트 핸들러 실제 바인딩 확인 (`$._data(input, 'events').change`)
   - 컨트롤 필수 설정값 로딩 확인 (`ctrl.AttachFileConstSeq > 0`)
2. **순수 바이트 로컬 스테이징 (`read_bytes() → write_bytes()`)**:
   - `O:\` 같은 **가상 보안 디스크/네트워크 드라이브**의 파일을 Edge가 XHR로 직접 업로드하면 메타데이터/권한 차단 때문에 `status=0` (`서버 응답을 받지 못했습니다`)으로 실패할 수 있습니다.
   - `shutil.copy2`(메타데이터/보안속성까지 복사됨)가 아니라 **`staged.write_bytes(src.read_bytes())`**로 `%TEMP%`에 순수 바이트만 새로 기록해 넘기면 어느 폴더에서 실행해도 `200 OK`로 통과합니다.
3. **완료 검증**:
   - 단순히 파일명 텍스트가 보이는지뿐만 아니라, 서버 업로드 완료 후 생성되는 DOM 속성(`li[data-uploadidx]`, 파일 크기 `KB/MB`, `파일삭제` 버튼)과 오류 팝업 부재를 확인합니다.

### 6.8 고정 `sleep` 대신 상태 기반 폴링 & 이어하기(Idempotency)
- 클릭 후 무조건 기다리지 말고 **결과 신호**를 폴링합니다:
  - 붙여넣기 후 → 숨겨진 `내부코드 != 0`
  - 저장 후 → `#txtSlipMstID_txt` 전표번호 발급
  - 모달 닫힘 후 → 오버레이 `width == 0` 또는 `display: none`
- 액션 실행 전 현재 상태를 먼저 확인(예: 이미 전표번호가 있으면 저장 건너뛰기, 이미 결재창이 열려 있으면 첨부부터 실행)하여 사용자가 재실행해도 중복 데이터가 생기지 않게 합니다.

### 6.9 3단계 PDF 렌더링 & 쓰기 권한 폴백
별도 `headless` 브라우저를 매번 새로 띄우면 사내 EDR/보안 정책에 막히거나 느립니다. (`erp/browser_manager.py`, `core/preferences.py`)
1. **1순위**: 이미 떠 있는 UI/ERP Edge 컨텍스트의 **CDP `Page.printToPDF`** (~0.25~0.5초, 프로세스 추가 생성 없음)
2. **2순위**: Headless Edge (`channel="msedge"`)
3. **3순위**: Headless Chrome (`channel="chrome"`)
- 저장 전 임시 파일 생성/삭제로 **실제 쓰기 권한을 프로브**하고, 읽기 전용 폴더나 압축파일 임시 폴더에서 실행된 경우 `다운로드 → 문서 → AppData\pdfs`로 자동 폴백합니다.

### 6.10 PyInstaller `--onefile` 경로 분리 & 아이콘 처리
- **`core/paths.py`**로 두 경로를 엄격히 분리합니다:
  - `get_resource_root()`: 번들된 읽기 전용 리소스 (`sys._MEIPASS`, 정적 파일·템플릿·`rules.json`·JS 브리지)
  - `get_runtime_root()`: 사용자가 실행한 실제 쓰기 폴더 (`Path(sys.executable).parent`, PDF 저장·외부 설정 오버라이드)
- **아이콘이 작아 보이는 문제 방지**: 투명 PNG에 반투명 워터마크/여백이 남아 있으면 `getbbox()`가 과하게 잡힙니다. `alpha > 128` 마스크로 크롭해 정사각형 풀블리드 캔버스에 맞춘 뒤 `(16, 24, 32, 48, 64, 128, 256)` 멀티 사이즈 `.ico`를 생성하세요.

### 6.11 Windows 배치 파일 한글 깨짐 방지
`.bat` 파일은 UTF-8 한글 주석·문자열이 있으면 CP949 환경 `cmd.exe`에서 파싱 오류가 납니다. **`출장외근자동화.bat`처럼 100% ASCII + CRLF**로 작성하고 실제 UI/로그는 Python에서 처리합니다.

---

## 7. 다른 웹사이트에 이 패턴을 적용하는 5단계 플레이북

새로운 사이트를 자동화할 때 다음 순서를 그대로 따르세요.

1. **사이트 유형 분류 (F12 개발자도구, 5분)**
   - **유형 A (일반 HTML 폼)**: `<input>`, `<select>`, `<button>` → Playwright 기본 `locator().fill()` / `click()`만으로 해결
   - **유형 B (복잡한 ERP/그룹웨어)**: 중첩 `iframe`, `<canvas>` 그리드, 숨겨진 업로드, 레거시 팝업 → **본 프로젝트의 하이브리드 구조** 재사용
   - **유형 C (2차 인증/OTP/CAPTCHA 포함)**: 인증 구간은 사람이 직접 통과하고, 로그인 완료 이후 화면부터 반자동화(Human-in-the-Loop) 적용
2. **읽기 전용 진단 스크립트(`probe_*.py`) 먼저 작성**
   - 클릭·저장 코드보다 먼저 프레임 목록, 툴바 버튼 ID, 입력란 상태, 내부 스크립트(`XMLHttpRequest`/업로드 핸들러) 구조를 파악합니다.
3. **로컬 Mock HTML 픽스처(`tests/fixture_*.html`) 구축**
   - 운영 서버를 건드리지 않고도 수십 번 테스트할 수 있게 핵심 DOM·iframe·모달을 흉내 낸 단일 HTML을 만들어 `pytest`로 검증합니다.
4. **안전 게이트 & 원복 가능한 검증**
   - 되돌릴 수 없는 버튼(결재상신, 발주, 결제, 삭제)은 절대 자동 클릭하지 않습니다.
   - 부득이하게 저장 동작을 검증해야 한다면 테스트 데이터 식별자를 넣고 직후 자동 삭제 원복까지 한 스크립트로 묶어 실행합니다.
5. **배포 형태 결정**
   - 개인용: `Python + Playwright` 스크립트 그대로 사용
   - 팀 배포용: `FastAPI UI + PyInstaller --onefile --noconsole` 단일 EXE로 패키징 (가상환경·소스코드 미노출)

---

## 8. 실전 트러블슈팅 노트 (실제 해결 사례)

| 증상 | 근본 원인 | 해결 방법 |
|---|---|---|
| `ProcessSingleton Error code: 5` | 영구 프로필(`launch_persistent_context`) 잠금/권한 충돌 | 비영구 `chromium.launch(channel="msedge")` + `new_context(no_viewport=True)` 사용 |
| 창을 키워도 뷰포트가 1280×720으로 고정됨 | Playwright `viewport=None` 기본 동작 함정 | **`no_viewport=True`** 명시 |
| 붙여넣기 시 1행 마지막 열과 2행 첫 열이 합쳐짐 | SpreadJS에 LF(`\n`)로 붙여넣음 | TSV 줄바꿈을 **CRLF(`\r\n`)**로 생성 + Win32 `CF_UNICODETEXT` 사용 |
| `Mouse.dblclick: Out of range float: nan` | 화면 밖/미계산 SpreadJS 셀의 `getCellRect()`가 `NaN` 반환 | `Number.isFinite()` / `math.isfinite()` 방어 + `scrollIntoView` 후 재계산 |
| 즐겨찾기 없는 다른 계정에서 `전표입력` 진입 실패 | `ProcessMenu/Open` 내부 텍스트가 숨겨진 툴팁(`width=0`)임 | `<section>` 안의 실제 클릭 타깃(`.programArea`) 클릭으로 전환 |
| PDF 저장 시 타 PC에서 실패/지연 | 3번째 `headless` Edge 프로세스 신규 실행이 보안 정책에 차단 | 이미 열린 Edge의 **CDP `Page.printToPDF`** 1순위 + 폴백 체인 적용 |
| 전자결재 첨부 시 `서버 응답을 받지 못했습니다` | `O:\` 보안 디스크 파일(또는 `shutil.copy2` 메타데이터) XHR 차단 + 컨트롤 초기화 경합 | **`read_bytes() → write_bytes()`로 `%TEMP%` 순수 바이트 스테이징** + `AttachFileConstSeq > 0`·`change` 바인딩 대기 |
| EXE 아이콘이 작고 한쪽으로 쏠려 보임 | `logo.png` 우측 하단 반투명 워터마크(`✦`)가 `getbbox()`에 포함됨 | `alpha > 128` 마스크 크롭 + 풀블리드 멀티 사이즈 ICO + `ie4uinit.exe -show` 캐시 갱신 |
| PyInstaller 빌드 중 `OSError(22)` | 실시간 백신이 생성 중인 EXE를 일시 잠금 | `build_dist.ps1`에서 로컬 C: SSD 빌드 + 최대 3회 자동 재시도 후 `dist\` 복사 |
| GitHub Release 업로드 시 한글 파일명이 `default.exe`로 변경됨 | GitHub API의 비ASCII 파일명 처리 | `IMT_ERP_Expense_Auto_vX.Y.Z.exe#출장외근정산자동화.exe` (영문 파일명 + 한글 라벨)로 업로드 |

---

## 9. 개발 · 테스트 · EXE 빌드

### 개발 환경 실행 및 테스트
```powershell
# 가상환경 생성 및 의존성 설치 (로컬 C: 경로 권장)
python -m venv "$env:LOCALAPPDATA\IMTPlus\erp_auto_venv"
& "$env:LOCALAPPDATA\IMTPlus\erp_auto_venv\Scripts\pip.exe" install -r requirements.txt

# 읽기 전용 실화면 진단
& "$env:LOCALAPPDATA\IMTPlus\erp_auto_venv\Scripts\python.exe" probe_erp.py

# 전체 단위·통합 테스트 (로컬 Mock Fixture 포함, 운영 DB 변경 없음)
& "$env:LOCALAPPDATA\IMTPlus\erp_auto_venv\Scripts\python.exe" -m pytest -v
```

### 단일 EXE 빌드 및 배포
```powershell
# dist\출장외근정산자동화.exe 생성 + --check 자가 진단
powershell -NoProfile -ExecutionPolicy Bypass -File .\build_dist.ps1
```
- **참고**: `O:\` 같은 느리거나 암호화된 드라이브에서는 가상환경(`erp_auto_venv`)과 PyInstaller 작업 폴더(`erp_auto_pyinstaller_work`)를 `%LOCALAPPDATA%`에 두고 완성된 `.exe`만 `dist\`로 복사하는 구성이 훨씬 빠르고 안정적입니다.

---

## 10. 보안 및 개인정보 설계

- **계정 정보 비포함 배포**: 배포되는 `출장외근정산자동화.exe` 및 Git 저장소에는 어떤 ID/PW도 포함되지 않습니다.
- **OS 수준 암호화 저장**: 각 사용자가 저장한 계정은 `%LOCALAPPDATA%\IMTPlus\erp_auto\credentials.dpapi`에 Windows DPAPI로 암호화되며, **다른 PC나 다른 Windows 계정으로 파일을 복사해도 복호화할 수 없습니다.**
- **API 평문 미노출**: `/api/credentials` 및 `/api/preferences` 응답에는 저장 여부와 ID만 반환하며 비밀번호는 절대 내려보내지 않습니다.
- **보안 정책 준수**: 사이트의 `X-Frame-Options` / `CSP` 헤더를 우회하지 않으며, CAPTCHA·2차 인증·최종 결재 확정은 사용자가 직접 수행합니다.
