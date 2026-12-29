"use strict";

const state = {
  kind: "field_work",
  erpSite: "pms",
  evidenceFiles: [],
  lastCalc: null,
  lastOutputPath: "",
  lastPdfSignature: "",
  recentProjects: [],
  calcTimer: null,
  busy: false,
  fixFieldId: "",
  credSaved: false,
  onboardingShown: false,
  userEditedIdentity: false,
  lastSyncedIdentity: { employeeName: "", departmentName: "" },
  updateUrl: "",
  lastPreviewUrl: "",
};

const DEFAULT_FOOTER_NOTE =
  "순서: ① 입력 후 [1단계] → ② 오른쪽 전표 확인 후 [2단계] → ③ 수신(팀장) 확인 후 [결재 상신]";

const $ = (id) => document.getElementById(id);

function parseTime24(raw, allowHourOnly = false) {
  const s = String(raw || "").trim();
  if (!s) return { valid: true, incomplete: false, value: null, formatted: "" };

  let h = -1;
  let m = -1;
  const colonMatch = s.match(/^(\d{1,2}):(\d{1,2})$/);
  if (colonMatch) {
    if (colonMatch[2].length === 1 && !allowHourOnly) {
      return { valid: true, incomplete: true, value: null, formatted: s };
    }
    h = Number(colonMatch[1]);
    m = Number(colonMatch[2]);
  } else if (/^\d{4}$/.test(s)) {
    h = Number(s.slice(0, 2));
    m = Number(s.slice(2, 4));
  } else if (/^\d{3}$/.test(s)) {
    if (!allowHourOnly) {
      return { valid: true, incomplete: true, value: null, formatted: s };
    }
    h = Number(s.slice(0, 1));
    m = Number(s.slice(1, 3));
  } else if (/^\d{1,2}$/.test(s)) {
    if (!allowHourOnly) {
      return { valid: true, incomplete: true, value: null, formatted: s };
    }
    h = Number(s);
    m = 0;
  } else if (/^\d{1,2}:$/.test(s)) {
    if (!allowHourOnly) {
      return { valid: true, incomplete: true, value: null, formatted: s };
    }
    h = Number(s.slice(0, -1));
    m = 0;
  } else {
    return { valid: false, incomplete: false, value: null, formatted: s };
  }

  if (h >= 0 && h <= 23 && m >= 0 && m <= 59) {
    const formatted = `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
    return { valid: true, incomplete: false, value: formatted, formatted };
  }
  return { valid: false, incomplete: false, value: null, formatted: s };
}

function updateTimeValidationHint() {
  const hint = $("timeValidationHint");
  if (!hint) return;
  const hasInvalid = [...document.querySelectorAll(".time-24")].some((el) =>
    el.classList.contains("field-error")
  );
  if (hasInvalid) {
    hint.textContent = "시간은 24시간 형식(00:00~23:59)으로 입력하세요. 예: 09:00, 14:30";
    hint.classList.remove("hidden");
  } else {
    hint.classList.add("hidden");
  }
}

function handleTime24Input(el) {
  const raw = String(el.value || "");
  if (/^\d{4}$/.test(raw.trim())) {
    const parsed = parseTime24(raw, true);
    if (parsed.valid && parsed.formatted) {
      el.value = parsed.formatted;
      el.classList.remove("field-error");
    } else {
      el.classList.add("field-error");
    }
  } else {
    const parsed = parseTime24(raw, false);
    el.classList.toggle("field-error", !parsed.valid);
  }
  updateTimeValidationHint();
}

function handleTime24Blur(el) {
  const parsed = parseTime24(el.value, true);
  if (!parsed.valid) {
    el.classList.add("field-error");
  } else {
    el.classList.remove("field-error");
    el.value = parsed.formatted;
  }
  updateTimeValidationHint();
  scheduleCalculate();
}

function setErpSite(site) {
  if (site !== "pms" && site !== "mfg") return;
  state.erpSite = site;
  setSegmented("siteToggle", site);
  if ($("modalSiteToggle")) setSegmented("modalSiteToggle", site);
}

function setStep2Highlight(ready) {
  const btn = $("btnPrepareApproval");
  if (!btn) return;
  btn.classList.toggle("next-step-ready", Boolean(ready));
}

function todayIso() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

function fmtWon(n) {
  return `${Number(n || 0).toLocaleString("ko-KR")}원`;
}

function parseMoneyInt(raw) {
  const digits = String(raw ?? "").replace(/[^\d]/g, "");
  return digits ? Number(digits) : 0;
}

function formatMoneyValue(num) {
  const n = Number(num || 0);
  if (!Number.isFinite(n) || n <= 0) return "";
  return Math.trunc(n).toLocaleString("ko-KR");
}

function handleMoneyInput(el) {
  const prev = String(el.value || "");
  const selStart = el.selectionStart ?? prev.length;
  const digitsBeforeCursor = prev.slice(0, selStart).replace(/[^\d]/g, "").length;
  const allDigits = prev.replace(/[^\d]/g, "").replace(/^0+(?=\d)/, "");
  const formatted = allDigits === "" || allDigits === "0" ? "" : Number(allDigits).toLocaleString("ko-KR");
  if (el.value !== formatted) {
    el.value = formatted;
    let seen = 0;
    let nextPos = formatted.length;
    for (let i = 0; i < formatted.length; i += 1) {
      if (/\d/.test(formatted[i])) seen += 1;
      if (seen >= digitsBeforeCursor) {
        nextPos = digitsBeforeCursor === 0 ? 0 : i + 1;
        break;
      }
    }
    try {
      el.setSelectionRange(nextPos, nextPos);
    } catch {
      // ignore
    }
  }
}

function parseDecimal(raw) {
  const cleaned = String(raw ?? "").replace(/,/g, "").trim();
  if (!cleaned) return 0;
  const n = Number(cleaned);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

function formatDecimalValue(num) {
  const n = Number(num || 0);
  if (!Number.isFinite(n) || n <= 0) return "";
  return String(n);
}

function handleDecimalInput(el) {
  let s = String(el.value || "").replace(/[^\d.]/g, "");
  const dotIdx = s.indexOf(".");
  if (dotIdx !== -1) {
    s = s.slice(0, dotIdx + 1) + s.slice(dotIdx + 1).replace(/\./g, "");
  }
  // Remove leading zeros like "060" -> "60", while keeping "0.5"
  s = s.replace(/^0+(?=\d)/, "");
  if (s === "0") s = "";
  if (el.value !== s) el.value = s;
}

function setSegmented(containerId, value) {
  $(containerId).querySelectorAll(".seg-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.value === value);
  });
}

function applyKindUI() {
  const isTrip = state.kind === "business_trip";
  $("tripOnlySection").classList.toggle("hidden", !isTrip);
  if (!isTrip && $("startDate").value && $("endDate").value !== $("startDate").value) {
    $("endDate").value = $("startDate").value;
  }
  $("lblDestination").childNodes[0].textContent = isTrip ? "출장지 *" : "외근지 *";
  $("lblResult").childNodes[0].textContent = isTrip ? "출장 결과 *" : "외근 결과 *";
}

function clearFieldErrors() {
  ["employeeName", "departmentName", "projectCode", "destination", "result"].forEach((id) => {
    $(id)?.classList.remove("field-error");
  });
  state.fixFieldId = "";
}

function highlightInvalidFields(fieldIds) {
  clearFieldErrors();
  const list = fieldIds || [];
  list.forEach((id) => $(id)?.classList.add("field-error"));
  if (list.length) state.fixFieldId = list[0];
}

function extractProjectCodeFromCandidate(text) {
  const match = String(text || "").match(/[A-Z0-9]{2,}(?:-[A-Z0-9]{2,}){1,4}/i);
  return match ? match[0] : String(text || "").trim();
}

function formatStepsForTechDetail(steps) {
  if (!Array.isArray(steps) || !steps.length) return "";
  return steps.map((s) => `${s.ok ? "✓" : "✕"} ${s.step} — ${s.detail}`).join("\n");
}

function humanizeError(rawInput, fallbackTitle = "작업을 완료하지 못했습니다") {
  const raw = String(rawInput?.message ?? rawInput ?? "").trim();
  const low = raw.toLowerCase();

  // 1) Local server / network / FormData fetch failure
  if (
    low.includes("failed to fetch") ||
    low.includes("networkerror") ||
    low.includes("load failed") ||
    low.includes("err_connection") ||
    low.includes("econnrefused") ||
    low.includes("서버 응답 오류")
  ) {
    return {
      title: "프로그램 내부 통신이 잠시 끊겼습니다",
      body: "첨부한 파일이 다른 프로그램에서 열려 있지 않은지 확인하고 다시 시도해 주세요. 계속되면 앱을 닫았다가 다시 실행해 주세요.",
      quickAction: null,
      techDetail: raw,
    };
  }

  // 2) Saved voucher overwrite guard
  if (raw.includes("이미 저장된 전표") || raw.includes("전표번호가 이미")) {
    return {
      title: "이미 저장된 전표가 열려 있습니다",
      body: "기존 전표가 덮어씌워지지 않도록 중단했습니다. 새 정산을 입력하려면 [새 정산 시작]을 눌러주세요.",
      quickAction: "new_voucher",
      techDetail: raw,
    };
  }

  // 3) ERP browser window closed / not open
  if (
    low.includes("target page") ||
    low.includes("browser has been closed") ||
    low.includes("context or browser") ||
    raw.includes("ERP 창이 열려 있지") ||
    raw.includes("열린 ERP")
  ) {
    return {
      title: "ERP 창이 닫혀 있습니다",
      body: "아래 [ERP 열기] 버튼을 눌러 전표입력 화면을 다시 연 뒤 시도해 주세요.",
      quickAction: "open_erp",
      techDetail: raw,
    };
  }

  // 4) ERP voucher screen not open
  if (
    raw.includes("전표입력 화면") ||
    raw.includes("전표 그리드") ||
    low.includes("main_voucher") ||
    raw.includes("전표입력 열기 필요")
  ) {
    return {
      title: "ERP [전표입력] 화면이 열려 있지 않습니다",
      body: "오른쪽 ERP에서 'ESS회계 > 전표입력' 화면을 연 뒤 다시 시도해 주세요.",
      quickAction: "open_erp",
      techDetail: raw,
    };
  }

  // 5) Timeout / ERP popup blocking / expired session
  if (low.includes("timeout") || low.includes("timed out") || raw.includes("시간 초과")) {
    return {
      title: "ERP 화면 응답이 지연되고 있습니다",
      body: "오른쪽 ERP 화면에 확인 팝업이 떠 있거나 로그인이 풀렸는지 확인한 뒤 다시 시도해 주세요.",
      quickAction: "open_erp",
      techDetail: raw,
    };
  }

  // 6) Login / credentials
  if (raw.includes("계정이 없습니다") || raw.includes("비밀번호") || raw.includes("자동 로그인") || raw.includes("로그인")) {
    return {
      title: "ERP 로그인을 확인해 주세요",
      body: "ERP 아이디·비밀번호가 맞는지 확인하거나 [자동 로그인 설정]에서 계정을 다시 저장해 주세요.",
      quickAction: "open_cred",
      techDetail: raw,
    };
  }

  // 7) File lock / permission / DLP
  if (
    low.includes("permissionerror") ||
    low.includes("winerror 5") ||
    low.includes("winerror 32") ||
    low.includes("oserror") ||
    raw.includes("액세스가 거부") ||
    raw.includes("다른 프로세스") ||
    raw.includes("파일을 읽지 못")
  ) {
    return {
      title: "파일에 접근할 수 없습니다",
      body: "선택한 파일이 엑셀·PDF 뷰어에서 열려 있다면 닫고 다시 시도해 주세요. 보안 디스크 파일은 다운로드 폴더로 복사 후 첨부해 보세요.",
      quickAction: null,
      techDetail: raw,
    };
  }

  // 8) Encrypted or corrupted PDF
  if (low.includes("pdfreaderror") || raw.includes("암호") || raw.includes("손상") || (low.includes("pypdf") && raw)) {
    return {
      title: "PDF 파일을 처리하지 못했습니다",
      body: "첨부한 PDF가 암호로 잠겨 있거나 손상된 파일일 수 있습니다. 해당 파일을 제외하고 다시 시도해 주세요.",
      quickAction: null,
      techDetail: raw,
    };
  }

  // 9) Approval modal / attachment failure
  if (raw.includes("파일 등록 실패") || raw.includes("결재상신") || raw.includes("결재 창") || raw.includes("그룹웨어")) {
    return {
      title: "전자결재 화면 처리를 확인해 주세요",
      body: "오른쪽 ERP 결재상신 창이 정상적으로 열려 있는지 확인한 뒤 다시 시도해 주세요.",
      quickAction: null,
      techDetail: raw,
    };
  }

  // 10) Input validation errors
  if (raw.includes("복귀일은 출발일보다") || raw.includes("입력할 금액") || raw.includes("필수 항목")) {
    return {
      title: "입력 내용을 확인해 주세요",
      body: raw,
      quickAction: null,
      techDetail: "",
    };
  }
  if (low.includes("validation error") || low.includes("json") || low.includes("unexpected token")) {
    return {
      title: "입력값 형식을 확인해 주세요",
      body: "날짜·시간·금액 입력값을 다시 확인한 뒤 시도해 주세요.",
      quickAction: null,
      techDetail: raw,
    };
  }

  // 11) Already clean Korean guidance without raw English stack/exception noise
  const hasKorean = /[가-힣]/.test(raw);
  const looksTechnical =
    /(traceback|exception|error:|errno|winerror|typeerror|valueerror|http\s*5\d\d|at\s+\w+\.js|locator\(|playwright)/i.test(raw);
  if (raw && hasKorean && !looksTechnical && raw.length <= 160) {
    return {
      title: fallbackTitle,
      body: raw,
      quickAction: null,
      techDetail: "",
    };
  }

  // 12) Generic fallback for any unknown English/technical error
  return {
    title: fallbackTitle,
    body: "오른쪽 ERP 화면 상태를 확인한 뒤 다시 시도해 주세요. 문제가 계속되면 아래 [기술 상세]를 복사해 전달해 주세요.",
    quickAction: null,
    techDetail: raw,
  };
}

function showErpAlert(title, body, invalidFields = [], candidates = [], options = {}) {
  const box = $("erpAlertBox");
  $("erpAlertTitle").textContent = title;
  $("erpAlertBody").textContent = body;
  highlightInvalidFields(invalidFields);

  const fixBtn = $("btnFixField");
  if (state.fixFieldId) {
    const labelMap = {
      projectCode: "프로젝트 코드 수정",
      departmentName: "귀속부서 수정",
      employeeName: "이름 수정",
    };
    fixBtn.textContent = labelMap[state.fixFieldId] || "해당 항목 수정";
    fixBtn.classList.remove("hidden");
  } else {
    fixBtn.classList.add("hidden");
  }

  const quickBtn = $("btnAlertQuickAction");
  const goErpBtn = $("btnGoErpCheck");
  const quickAction = options.quickAction || null;
  if (quickBtn) {
    if (quickAction === "open_erp") {
      quickBtn.textContent = "ERP 열기";
      quickBtn.dataset.action = "open_erp";
      quickBtn.classList.remove("hidden");
      if (goErpBtn) goErpBtn.classList.add("hidden");
    } else if (quickAction === "new_voucher") {
      quickBtn.textContent = "새 정산 시작";
      quickBtn.dataset.action = "new_voucher";
      quickBtn.classList.remove("hidden");
      if (goErpBtn) goErpBtn.classList.remove("hidden");
    } else if (quickAction === "open_cred") {
      quickBtn.textContent = "자동 로그인 설정";
      quickBtn.dataset.action = "open_cred";
      quickBtn.classList.remove("hidden");
      if (goErpBtn) goErpBtn.classList.remove("hidden");
    } else {
      quickBtn.classList.add("hidden");
      quickBtn.dataset.action = "";
      if (goErpBtn) goErpBtn.classList.remove("hidden");
    }
  }

  const techBox = $("erpAlertTechDetails");
  const techPre = $("erpAlertTechText");
  const techText = String(options.techDetail || "").trim();
  if (techBox && techPre) {
    if (techText) {
      techPre.textContent = techText;
      techBox.open = false;
      techBox.classList.remove("hidden");
    } else {
      techPre.textContent = "";
      techBox.open = false;
      techBox.classList.add("hidden");
    }
  }

  const chipsWrap = $("erpCandidateChips");
  chipsWrap.innerHTML = "";
  if (candidates && candidates.length) {
    candidates.forEach((cand) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip";
      btn.textContent = cand;
      btn.onclick = () => {
        $("projectCode").value = extractProjectCodeFromCandidate(cand);
        hideErpAlert();
        scheduleCalculate();
        $("projectCode").focus();
      };
      chipsWrap.appendChild(btn);
    });
    chipsWrap.classList.remove("hidden");
  } else {
    chipsWrap.classList.add("hidden");
  }
  box.classList.remove("hidden");
  box.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function hideErpAlert() {
  $("erpAlertBox").classList.add("hidden");
  const techBox = $("erpAlertTechDetails");
  if (techBox) {
    techBox.open = false;
    techBox.classList.add("hidden");
  }
  clearFieldErrors();
}

function collectDraft() {
  const transits = [...document.querySelectorAll(".transit-row")]
    .map((row) => ({
      mode: row.querySelector(".transit-mode").value,
      amount: parseMoneyInt(row.querySelector(".transit-amount").value),
    }))
    .filter((t) => t.mode || t.amount > 0);

  const descOverride = $("descriptionOverride").value.trim();

  return {
    kind: state.kind,
    erp_site: state.erpSite,
    employee_name: $("employeeName").value.trim(),
    employee_type: $("employeeType").value,
    department_name: $("departmentName").value.trim(),
    account_class_mode: $("accountClassMode").value,
    start_date: $("startDate").value || todayIso(),
    end_date: $("endDate").value || $("startDate").value || todayIso(),
    departure_time: parseTime24($("departureTime").value, false).value,
    arrival_time: parseTime24($("arrivalTime").value, false).value,
    later_departure_times: [],
    destination: $("destination").value.trim(),
    project_name: $("projectName").value.trim(),
    project_code: $("projectCode").value.trim(),
    result: $("result").value.trim(),
    accommodation_region: $("accommodationRegion").value,
    special_accommodation_cost: parseMoneyInt($("specialAccommodationCost").value),
    distance_km: parseDecimal($("distanceKm").value),
    fuel_type: $("fuelType").value,
    fuel_unit_price: parseMoneyInt($("fuelUnitPrice").value),
    toll_amount: parseMoneyInt($("tollAmount").value),
    toll_detail: $("tollDetail").value.trim(),
    other_amount: parseMoneyInt($("otherAmount").value),
    other_detail: $("otherDetail").value.trim(),
    transits,
    include_zero_pairs: $("includeZeroPairs").checked,
    description_override: descOverride || null,
  };
}

function applyDraftToForm(draft) {
  state.kind = draft.kind || "field_work";
  setErpSite(draft.erp_site || state.erpSite);
  setSegmented("kindToggle", state.kind);

  if (draft.employee_name) $("employeeName").value = draft.employee_name;
  if (draft.department_name) $("departmentName").value = draft.department_name;
  $("employeeType").value = draft.employee_type || "일반";
  $("accountClassMode").value = draft.account_class_mode || "auto";
  $("startDate").value = draft.start_date || todayIso();
  $("endDate").value = draft.end_date || draft.start_date || todayIso();
  applyKindUI();
  $("departureTime").value = (draft.departure_time || "").slice(0, 5);
  $("arrivalTime").value = (draft.arrival_time || "").slice(0, 5);
  $("destination").value = draft.destination || "";
  $("projectName").value = draft.project_name || "";
  $("projectCode").value = draft.project_code || "";
  $("result").value = draft.result || "";
  $("accommodationRegion").value = draft.accommodation_region || "서울·경기";
  $("specialAccommodationCost").value = formatMoneyValue(draft.special_accommodation_cost);
  $("distanceKm").value = formatDecimalValue(draft.distance_km);
  $("fuelType").value = draft.fuel_type || "휘발유·경유";
  $("fuelUnitPrice").value = formatMoneyValue(draft.fuel_unit_price);
  $("tollAmount").value = formatMoneyValue(draft.toll_amount);
  $("tollDetail").value = draft.toll_detail || "";
  $("otherAmount").value = formatMoneyValue(draft.other_amount);
  $("otherDetail").value = draft.other_detail || "";

  [...document.querySelectorAll(".transit-row")].forEach((row, i) => {
    const t = (draft.transits || [])[i];
    row.querySelector(".transit-mode").value = t?.mode || "";
    row.querySelector(".transit-amount").value = formatMoneyValue(t?.amount);
  });
}

async function removeRecentProject(code) {
  try {
    const res = await fetch(`/api/preferences/recent-projects?code=${encodeURIComponent(code)}`, {
      method: "DELETE",
    });
    if (!res.ok) return;
    const data = await res.json();
    state.recentProjects = data.preferences?.recent_projects || [];
    renderRecentProjects();
  } catch (err) {
    console.error(err);
  }
}

function renderRecentProjects() {
  const wrap = $("recentProjects");
  wrap.innerHTML = "";
  (state.recentProjects || []).slice(0, 3).forEach((proj) => {
    const pill = document.createElement("span");
    pill.className = "chip-pill";

    const selectBtn = document.createElement("button");
    selectBtn.type = "button";
    selectBtn.className = "chip-select";
    selectBtn.textContent = proj.name ? `${proj.code} · ${proj.name.slice(0, 12)}` : proj.code;
    selectBtn.title = `${proj.code} ${proj.name || ""}`.trim();
    selectBtn.onclick = () => {
      $("projectCode").value = proj.code;
      if (proj.name) $("projectName").value = proj.name;
      setStep2Highlight(false);
      scheduleCalculate();
    };

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "chip-remove";
    removeBtn.textContent = "×";
    removeBtn.title = `${proj.code} 이력에서 삭제`;
    removeBtn.setAttribute("aria-label", `${proj.code} 이력 삭제`);
    removeBtn.onclick = (e) => {
      e.stopPropagation();
      removeRecentProject(proj.code);
    };

    pill.appendChild(selectBtn);
    pill.appendChild(removeBtn);
    wrap.appendChild(pill);
  });
}

function renderCalculation(calc) {
  state.lastCalc = calc;
  $("sumTotal").textContent = fmtWon(calc.total_amount);
  $("sumPersonalCard").textContent = Number(calc.personal_card_credit || 0).toLocaleString("ko-KR");
  $("sumOtherCredit").textContent = Number(calc.other_credit || 0).toLocaleString("ko-KR");
  $("previewAccDate").textContent = calc.accounting_date;

  const extraSum = (calc.toll_cost || 0) + (calc.transit_cost || 0) + (calc.other_cost || 0);
  const extraBadge = $("extraCostBadge");
  if (extraSum > 0) {
    extraBadge.textContent = fmtWon(extraSum);
    extraBadge.classList.remove("hidden");
  } else {
    extraBadge.classList.add("hidden");
  }

  const items = [
    ["유류대", calc.fuel_cost, calc.fuel_detail],
    ["감가상각", calc.depreciation_cost, calc.depreciation_detail],
    ["식대", calc.meal_cost, calc.meal_detail],
    ["숙박비", calc.accommodation_cost, calc.accommodation_detail],
    ["활동비", calc.activity_cost, calc.activity_detail],
    ["교통비", calc.transit_cost, calc.transit_detail],
    ["통행료", calc.toll_cost, calc.toll_detail],
    ["기타", calc.other_cost, calc.other_detail],
  ].filter(([, amt]) => amt > 0);

  const grid = $("breakdownGrid");
  grid.innerHTML = "";
  if (!items.length) {
    grid.innerHTML = `<span class="muted">주행거리·시간을 입력하면 자동 계산됩니다.</span>`;
  } else {
    items.forEach(([label, amt, detail]) => {
      const div = document.createElement("div");
      div.className = "breakdown-chip";
      div.innerHTML = `${label}<strong>${fmtWon(amt)}</strong>${detail ? `<small>${detail}</small>` : ""}`;
      grid.appendChild(div);
    });
  }

  const warn = $("calcWarnings");
  if (calc.warnings && calc.warnings.length) {
    warn.textContent = calc.warnings.join(" / ");
    warn.classList.remove("hidden");
  } else {
    warn.classList.add("hidden");
  }
}

async function runCalculate() {
  const draft = collectDraft();
  try {
    const res = await fetch("/api/calculate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(draft),
    });
    if (!res.ok) {
      const err = await res.json();
      $("calcWarnings").textContent = err.detail || "계산 오류";
      $("calcWarnings").classList.remove("hidden");
      return;
    }
    renderCalculation(await res.json());
  } catch (err) {
    console.error(err);
  }
}

function scheduleCalculate() {
  clearTimeout(state.calcTimer);
  state.calcTimer = setTimeout(runCalculate, 100);
}

function renderEvidenceFiles() {
  const list = $("evidenceList");
  list.innerHTML = "";
  state.evidenceFiles.forEach((file, idx) => {
    const li = document.createElement("li");
    li.innerHTML = `<span>${idx + 1}. ${file.name}</span><button type="button" title="제거">×</button>`;
    li.querySelector("button").onclick = () => {
      state.evidenceFiles.splice(idx, 1);
      renderEvidenceFiles();
    };
    list.appendChild(li);
  });
  const badge = $("evidenceCountBadge");
  if (state.evidenceFiles.length) {
    badge.textContent = `${state.evidenceFiles.length}개`;
    badge.classList.remove("hidden");
  } else {
    badge.classList.add("hidden");
  }
}

async function addEvidenceFiles(fileList) {
  const failedNames = [];
  for (const f of fileList) {
    try {
      // Buffer into memory immediately so later Step 2 fetch() never fails with
      // ERR_UPLOAD_FILE_CHANGED / DLP lock on network or security disks.
      const buf = await f.arrayBuffer();
      const memFile = new File([buf], f.name, {
        type: f.type || "application/octet-stream",
        lastModified: f.lastModified || Date.now(),
      });
      state.evidenceFiles.push(memFile);
    } catch (_) {
      failedNames.push(f.name);
    }
  }
  renderEvidenceFiles();
  if (failedNames.length) {
    showErpAlert(
      "첨부 파일 읽기 실패",
      `파일을 읽지 못했습니다: ${failedNames.join(", ")} (다른 프로그램에서 열려 있거나 보안 디스크 접근이 제한된 파일일 수 있습니다. 바탕화면/다운로드로 복사 후 다시 첨부해 보세요.)`
    );
  }
}

function setFooterNote(cls, text) {
  const el = $("pdfStatus");
  el.className = `footer-note ${cls || ""}`.trim();
  el.textContent = text;
  el.title = text;
}

function currentDraftSignature(draft, mode = "settlement") {
  const fileSig = state.evidenceFiles.map((f) => `${f.name}:${f.size}`).join("|");
  return `${mode}||${JSON.stringify(draft)}||${fileSig}`;
}

async function exportPdf(mode) {
  if (state.busy) return;
  const draft = collectDraft();
  const btnS = $("btnExportSettlementPdf");
  const btnB = $("btnExportBundlePdf");
  state.busy = true;
  btnS.disabled = true;
  btnB.disabled = true;
  hideErpAlert();
  setFooterNote("", mode === "bundle" ? "통합 증빙 PDF 생성 중..." : "정산서 PDF 생성 중...");

  const form = new FormData();
  form.append("draft_json", JSON.stringify(draft));
  form.append("mode", mode);
  form.append("output_dir", "");
  form.append("prompt_save", window.pywebview ? "true" : "false");
  if (mode === "bundle") {
    state.evidenceFiles.forEach((f) => form.append("files", f, f.name));
  }

  try {
    const res = await fetch("/api/pdf/generate", { method: "POST", body: form });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "PDF 생성 실패");
    if (data.cancelled) {
      setFooterNote("", "PDF 저장을 취소했습니다.");
      return;
    }
    state.lastOutputPath = data.primary_path;
    state.lastPdfSignature = currentDraftSignature(draft, mode);
    $("btnOpenOutputFolder").classList.remove("hidden");
    $("btnCopyOutputPath").classList.remove("hidden");
    const msg = data.fallback_notice
      ? `PDF 저장 완료: ${data.primary_path} (${data.fallback_notice})`
      : `PDF 저장 완료: ${data.primary_path}`;
    setFooterNote("ok", msg);
    await loadPreferences();
  } catch (err) {
    const friendly = humanizeError(err, "PDF 저장에 실패했습니다");
    setFooterNote("error", friendly.title);
    showErpAlert(friendly.title, friendly.body, [], [], {
      quickAction: friendly.quickAction,
      techDetail: friendly.techDetail,
    });
  } finally {
    state.busy = false;
    btnS.disabled = false;
    btnB.disabled = false;
  }
}

function fitPreviewIframeScale() {
  const wrap = $("previewFrameWrap");
  const frame = $("previewFrame");
  if (!wrap || !frame) return;
  const availW = Math.max(wrap.clientWidth - 24, 300);
  const scale = Math.min(1, availW / 794);
  frame.style.transform = `scale(${scale.toFixed(4)})`;
  frame.style.marginBottom = `${Math.round((scale - 1) * 1123)}px`;
}

async function previewSettlementHtml() {
  const draft = collectDraft();
  const useNativePopup = Boolean(window.pywebview);
  try {
    const res = await fetch(`/api/pdf/preview-doc?native=${useNativePopup ? "true" : "false"}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(draft),
    });
    const data = await res.json();
    if (!res.ok || !data.html) throw new Error(data.detail || "미리보기 생성 실패");
    state.lastPreviewUrl = `${window.location.origin}${data.url}`;
    if (data.native_opened) {
      setFooterNote("ok", "정산서 양식 미리보기 창을 열었습니다.");
      return;
    }
    const frame = $("previewFrame");
    frame.srcdoc = data.html;
    $("previewModal").classList.remove("hidden");
    requestAnimationFrame(fitPreviewIframeScale);
  } catch (err) {
    const friendly = humanizeError(err, "미리보기를 열지 못했습니다");
    showErpAlert(friendly.title, friendly.body, [], [], {
      quickAction: friendly.quickAction,
      techDetail: friendly.techDetail,
    });
  }
}

function setErpBadge(cls, text) {
  const b = $("erpBadge");
  b.className = `badge clickable ${cls}`;
  b.textContent = `● ${text}`;
}

async function launchErp(navigate = false) {
  if (state.busy) return;
  const btn = $("btnLaunchErp");
  state.busy = true;
  if (btn) btn.disabled = true;
  setErpBadge("pending", state.credSaved ? "ERP 열기 · 자동 로그인 중..." : "ERP 창 여는 중...");
  try {
    const res = await fetch("/api/erp/launch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ site: state.erpSite, navigate, auto_login: true }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "실행 실패");
    if (data.auto_login_used && data.ok === false) {
      setFooterNote("error", data.message || "자동 로그인을 확인해 주세요.");
    } else if (data.auto_login_used && data.message) {
      setFooterNote("ok", data.message);
    }
    state.busy = false;
    await inspectErp(false, true);
  } catch (err) {
    setErpBadge("error", "ERP 열기 실패");
    const friendly = humanizeError(err, "ERP 창을 열지 못했습니다");
    setFooterNote("error", friendly.title);
    showErpAlert(friendly.title, friendly.body, [], [], {
      quickAction: friendly.quickAction,
      techDetail: friendly.techDetail,
    });
  } finally {
    state.busy = false;
    if (btn) btn.disabled = false;
  }
}

function setIdentitySyncBadge(synced, text) {
  const badge = $("identitySyncBadge");
  if (!badge) return;
  badge.classList.toggle("synced", Boolean(synced));
  badge.textContent = text;
}

async function inspectErp(saveDump = false, silent = false) {
  if (silent && state.busy) return null;
  try {
    const res = await fetch(`/api/erp/inspect?save_dump=${saveDump ? "true" : "false"}`);
    const data = await res.json();
    if (!data.ok) {
      setErpBadge("pending", "ERP 창 대기 중");
      if (!silent) {
        const friendly = humanizeError(data.error || "ERP 창이 열려 있지 않습니다", "ERP 연결을 확인해 주세요");
        showErpAlert(friendly.title, friendly.body, [], [], {
          quickAction: friendly.quickAction || "open_erp",
          techDetail: friendly.techDetail,
        });
      }
      return data;
    }

    const erpEmp = (data.identity?.employeeName || "").trim();
    const erpDept = (data.identity?.departmentName || "").trim();
    if (erpEmp || erpDept) {
      if (!state.userEditedIdentity) {
        let identityChanged = false;
        if (erpEmp && $("employeeName").value.trim() !== erpEmp) {
          $("employeeName").value = erpEmp;
          identityChanged = true;
        }
        if (erpDept && $("departmentName").value.trim() !== erpDept) {
          $("departmentName").value = erpDept;
          identityChanged = true;
        }
        setIdentitySyncBadge(true, "✓ ERP 자동 연동됨");
        if (identityChanged) {
          scheduleCalculate();
        }
        if (
          erpEmp !== state.lastSyncedIdentity.employeeName ||
          erpDept !== state.lastSyncedIdentity.departmentName
        ) {
          state.lastSyncedIdentity = { employeeName: erpEmp, departmentName: erpDept };
          fetch("/api/preferences", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              employee_name: erpEmp || null,
              department_name: erpDept || null,
            }),
          }).catch(() => {});
        }
      }
    }

    if (data.main_voucher_found) {
      setErpBadge("ok", data.management_grid_found ? "전표입력 + 관리항목 연결됨" : "전표입력 연결됨");
    } else {
      setErpBadge("pending", "ERP 열림 · 전표입력 열기 필요");
    }
    if (saveDump && $("probeResultMsg")) {
      const pEl = $("probeResultMsg");
      pEl.className = "status-note";
      pEl.textContent = `진단 리포트 저장 완료: ${data.dump_path}`;
      pEl.classList.remove("hidden");
    }
    return data;
  } catch (err) {
    if (!silent) {
      setErpBadge("error", "연결 확인 오류");
      const friendly = humanizeError(err, "ERP 연결을 확인하지 못했습니다");
      showErpAlert(friendly.title, friendly.body, [], [], {
        quickAction: friendly.quickAction || "open_erp",
        techDetail: friendly.techDetail,
      });
    }
    return null;
  }
}

async function fillErp() {
  hideErpAlert();
  clearTimeout(state.calcTimer);
  await runCalculate();
  if (!state.lastCalc || !state.lastCalc.voucher_lines.length) {
    showErpAlert("입력할 금액이 없습니다", "주행거리·유류단가 또는 금액 항목을 먼저 입력하세요.");
    return;
  }
  const missingIds = [];
  const missingLabels = [];
  if (!$("employeeName").value.trim()) { missingIds.push("employeeName"); missingLabels.push("이름"); }
  if (!$("departmentName").value.trim()) { missingIds.push("departmentName"); missingLabels.push("귀속부서"); }
  if (!$("projectCode").value.trim()) { missingIds.push("projectCode"); missingLabels.push("프로젝트 코드"); }
  if (missingIds.length) {
    showErpAlert("필수 항목을 입력하세요", `누락: ${missingLabels.join(", ")}`, missingIds);
    return;
  }

  // Validate 24h time inputs before running Step 1
  let invalidTimeEl = null;
  document.querySelectorAll(".time-24").forEach((el) => {
    const parsed = parseTime24(el.value, true);
    if (!parsed.valid) {
      el.classList.add("field-error");
      if (!invalidTimeEl) invalidTimeEl = el;
    } else if (parsed.formatted && el.value !== parsed.formatted) {
      el.value = parsed.formatted;
    }
  });
  updateTimeValidationHint();
  if (invalidTimeEl) {
    showErpAlert("시간 형식을 확인하세요", "출발·도착 시간은 24시간 형식(00:00~23:59)으로 입력하세요.");
    invalidTimeEl.focus();
    return;
  }

  const btn = $("btnFillErp");
  state.busy = true;
  btn.disabled = true;
  btn.textContent = "오른쪽 ERP에 입력 및 검증 중...";
  try {
    const payload = {
      accounting_date: state.lastCalc.accounting_date,
      employee_name: $("employeeName").value.trim(),
      project_code: $("projectCode").value.trim(),
      project_name: $("projectName").value.trim(),
      voucher_lines: state.lastCalc.voucher_lines,
      fill_management: $("chkFillManagement").checked,
      clear_existing_rows: $("chkClearExistingRows") ? $("chkClearExistingRows").checked : true,
      paste_mode: "auto",
    };
    const res = await fetch("/api/erp/fill", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    let data = null;
    try {
      data = await res.json();
    } catch (_) {
      throw new Error(`서버 응답 오류 (HTTP ${res.status})`);
    }
    if (!res.ok) throw new Error(data.detail || "ERP 입력 실패");
    if (data.success) {
      hideErpAlert();
      setStep2Highlight(true);
      await loadPreferences();
      const rowCnt = (state.lastCalc?.voucher_lines || []).length;
      const warnNote = (data.warnings || []).length ? ` (${data.warnings[0]})` : "";
      setFooterNote("ok", `✓ 전표 ${rowCnt}행 입력 완료${warnNote} — 오른쪽 ERP 확인 후 [2단계]를 눌러주세요.`);
    } else {
      setStep2Highlight(false);
      const rawSummary = data.error_summary || data.note || "일부 항목을 확인하세요.";
      const friendly = humanizeError(rawSummary, "ERP 입력을 확인해 주세요");
      const techText = formatStepsForTechDetail(data.steps);
      showErpAlert(
        friendly.title,
        friendly.body,
        data.invalid_fields || [],
        data.project_candidates || [],
        { quickAction: friendly.quickAction, techDetail: techText || friendly.techDetail }
      );
      setFooterNote("error", friendly.title);
    }
  } catch (err) {
    const friendly = humanizeError(err, "ERP 자동 입력을 중단했습니다");
    showErpAlert(friendly.title, friendly.body, [], [], {
      quickAction: friendly.quickAction,
      techDetail: friendly.techDetail,
    });
    setFooterNote("error", friendly.title);
  } finally {
    state.busy = false;
    btn.disabled = false;
    btn.textContent = "▶ 1단계: ERP 전표 + 관리항목 입력";
  }
}

async function prepareApproval() {
  if (state.busy) return;
  hideErpAlert();
  const draft = collectDraft();
  const btn = $("btnPrepareApproval");
  const btnFill = $("btnFillErp");
  state.busy = true;
  btn.disabled = true;
  btnFill.disabled = true;
  btn.textContent = "전표 저장 · 결재상신 화면 열기 · PDF 첨부 중...";
  setFooterNote("", "전표 저장 및 전자결재 PDF 첨부를 진행 중입니다...");

  const form = new FormData();
  form.append("draft_json", JSON.stringify(draft));
  form.append("output_dir", "");
  const expectedMode = state.evidenceFiles.length ? "bundle" : "settlement";
  const expectedSig = currentDraftSignature(draft, expectedMode);
  const canReusePdf =
    Boolean(state.lastOutputPath) && state.lastPdfSignature === expectedSig;
  form.append("existing_pdf_path", canReusePdf ? state.lastOutputPath : "");
  form.append("keep_pdf_in_output_dir", $("chkKeepStep2Pdf")?.checked ? "true" : "false");
  state.evidenceFiles.forEach((f) => form.append("files", f, f.name));

  try {
    const res = await fetch("/api/erp/prepare-approval", { method: "POST", body: form });
    let data = null;
    try {
      data = await res.json();
    } catch (_) {
      const txt = await res.text().catch(() => "");
      throw new Error(txt || `서버 응답 오류 (HTTP ${res.status})`);
    }
    if (!res.ok) throw new Error(data.detail || "결재상신 준비 실패");
    if (data.pdf_saved_locally && data.pdf_path) {
      state.lastOutputPath = data.pdf_path;
      state.lastPdfSignature = expectedSig;
      $("btnOpenOutputFolder").classList.remove("hidden");
      $("btnCopyOutputPath").classList.remove("hidden");
    }
    if (data.success) {
      hideErpAlert();
      setStep2Highlight(false);
      await loadPreferences();
      setFooterNote("ok", "✓ 저장 · PDF 첨부 완료 — 오른쪽 결재 창에서 [수신(팀장)] 확인 후 [결재 상신]을 눌러주세요.");
    } else {
      const rawSummary = data.note || "오른쪽 ERP 화면을 확인해 주세요.";
      const friendly = humanizeError(rawSummary, "결재상신 준비를 확인해 주세요");
      const techText = formatStepsForTechDetail(data.steps);
      showErpAlert(friendly.title, friendly.body, [], [], {
        quickAction: friendly.quickAction,
        techDetail: techText || friendly.techDetail,
      });
      setFooterNote("error", friendly.title);
    }
  } catch (err) {
    const friendly = humanizeError(err, "결재상신 준비를 중단했습니다");
    showErpAlert(friendly.title, friendly.body, [], [], {
      quickAction: friendly.quickAction,
      techDetail: friendly.techDetail,
    });
    setFooterNote("error", friendly.title);
  } finally {
    state.busy = false;
    btn.disabled = false;
    btnFill.disabled = false;
    btn.textContent = "▶ 2단계: 저장 → 결재상신 열기 + PDF 첨부";
  }
}

async function resetDraftFields() {
  const today = todayIso();
  $("startDate").value = today;
  $("endDate").value = today;
  $("departureTime").value = "";
  $("arrivalTime").value = "";
  $("destination").value = "";
  $("projectCode").value = "";
  $("projectName").value = "";
  $("result").value = "";
  $("descriptionOverride").value = "";
  $("distanceKm").value = "";
  $("tollAmount").value = "";
  $("tollDetail").value = "";
  $("otherAmount").value = "";
  $("otherDetail").value = "";
  $("specialAccommodationCost").value = "";
  document.querySelectorAll(".transit-mode").forEach((el) => (el.value = ""));
  document.querySelectorAll(".transit-amount").forEach((el) => (el.value = ""));
  $("departureTime").classList.remove("field-error");
  $("arrivalTime").classList.remove("field-error");
  updateTimeValidationHint();
  state.evidenceFiles = [];
  state.lastOutputPath = "";
  state.lastPdfSignature = "";
  $("btnOpenOutputFolder").classList.add("hidden");
  $("btnCopyOutputPath").classList.add("hidden");
  renderEvidenceFiles();
  setStep2Highlight(false);
  hideErpAlert();
  setFooterNote("", DEFAULT_FOOTER_NOTE);
  scheduleCalculate();

  if (state.busy) return;
  const resetBtn = $("btnResetDraft");
  if (resetBtn) resetBtn.disabled = true;
  try {
    const res = await fetch("/api/erp/new-voucher", { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      if (data.action === "clicked_new") {
        setFooterNote("ok", data.message);
      } else if (data.action === "approval_open" || data.ok === false) {
        setFooterNote("error", data.message);
      }
    }
  } catch (err) {
    console.error(err);
  } finally {
    if (resetBtn) resetBtn.disabled = false;
  }
}

async function checkForUpdates() {
  try {
    const res = await fetch("/api/app/update-check");
    if (!res.ok) return;
    const data = await res.json();
    if (data.current_version && $("appVersionTag")) {
      $("appVersionTag").textContent = `v${data.current_version}`;
    }
    if (data.update_available && data.latest_version) {
      state.updateUrl = data.release_url || data.download_url || "";
      $("updateBannerText").textContent = `새 버전 v${data.latest_version} 출시 (현재 v${data.current_version})`;
      $("updateBanner").classList.remove("hidden");
    }
  } catch {
    // ignore offline/firewall errors silently
  }
}

function updateCredPrimaryButton() {
  const btn = $("btnSaveAndLogin");
  if (!btn) return;
  btn.textContent = $("credAutoLogin").checked ? "저장 및 지금 로그인" : "설정 저장";
}

function openCredModal() {
  $("credMsg").classList.add("hidden");
  if ($("modalSiteToggle")) setSegmented("modalSiteToggle", state.erpSite);
  updateCredPrimaryButton();
  $("credModal").classList.remove("hidden");
  const focusTarget = $("credUserId").value.trim() ? $("credPassword") : $("credUserId");
  setTimeout(() => focusTarget?.focus(), 40);
}

function applyCredentialStatus(cred) {
  const c = cred || { saved: false, user_id: "", auto_login: false };
  state.credSaved = Boolean(c.saved);
  $("btnAutoLoginSettings").textContent = c.saved && c.auto_login ? "자동로그인 ON" : "자동로그인";
  $("credUserId").value = c.user_id || "";
  $("credPassword").value = "";
  $("credAutoLogin").checked = c.saved ? Boolean(c.auto_login) : true;
  updateCredPrimaryButton();
  $("btnDeleteCred").classList.toggle("hidden", !c.saved);
  const info = $("credSavedInfo");
  if (c.saved) {
    info.className = "status-note";
    info.textContent = `저장된 계정: ${c.user_id} (자동 로그인 ${c.auto_login ? "켜짐" : "꺼짐"})`;
    info.classList.remove("hidden");
  } else {
    info.classList.add("hidden");
  }
}

async function saveCredentials(loginNow) {
  const msg = $("credMsg");
  msg.className = "status-note";
  msg.textContent = loginNow ? "계정 저장 후 ERP 자동 로그인·전표입력 연결 중..." : "계정 암호화 저장 중...";
  msg.classList.remove("hidden");
  $("btnSaveAndLogin").disabled = true;
  if ($("btnSkipCredModal")) $("btnSkipCredModal").disabled = true;
  state.busy = true;
  try {
    const res = await fetch("/api/credentials", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        user_id: $("credUserId").value.trim(),
        password: $("credPassword").value || null,
        auto_login: $("credAutoLogin").checked,
        login_now: loginNow,
        site: state.erpSite,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "저장 실패");
    applyCredentialStatus(data.credentials);
    if (loginNow && data.login_result) {
      if (data.login_result.ok) {
        state.userEditedIdentity = false;
        msg.textContent = data.login_result.message || "자동 로그인 및 전표입력 연결 완료!";
        await inspectErp(false, true);
        setTimeout(() => $("credModal").classList.add("hidden"), 700);
      } else {
        msg.className = "status-note error";
        msg.textContent = data.login_result.message || "자동 로그인 실패";
      }
    } else {
      msg.textContent = "설정을 암호화해 저장했습니다.";
      setTimeout(() => $("credModal").classList.add("hidden"), 700);
    }
  } catch (err) {
    msg.className = "status-note error";
    const friendly = humanizeError(err, "로그인 설정 중 오류가 발생했습니다");
    msg.textContent = `${friendly.title} — ${friendly.body}`;
  } finally {
    state.busy = false;
    $("btnSaveAndLogin").disabled = false;
    if ($("btnSkipCredModal")) $("btnSkipCredModal").disabled = false;
  }
}

async function deleteSavedCredentials() {
  const res = await fetch("/api/credentials", { method: "DELETE" });
  const data = await res.json();
  applyCredentialStatus(data.credentials);
  const msg = $("credMsg");
  msg.className = "status-note";
  msg.textContent = "저장된 계정을 삭제했습니다.";
  msg.classList.remove("hidden");
}

async function loadPreferences() {
  const res = await fetch("/api/preferences");
  const data = await res.json();
  if (data.app_version && $("appVersionTag")) {
    $("appVersionTag").textContent = `v${data.app_version}`;
  }
  const p = data.preferences || {};
  applyCredentialStatus(data.credentials);
  state.recentProjects = p.recent_projects || [];
  renderRecentProjects();
  if (!$("employeeName").value && p.employee_name) $("employeeName").value = p.employee_name;
  if (!$("departmentName").value && p.department_name) $("departmentName").value = p.department_name;
  if (p.employee_type) $("employeeType").value = p.employee_type;
  if (p.account_class_mode) $("accountClassMode").value = p.account_class_mode;
  if (p.fuel_type) $("fuelType").value = p.fuel_type;
  if (parseMoneyInt($("fuelUnitPrice").value) === 0 && p.fuel_unit_price) {
    $("fuelUnitPrice").value = formatMoneyValue(p.fuel_unit_price);
  }
  if (p.erp_site) {
    setErpSite(p.erp_site);
  }
}

function bindEvents() {
  $("kindToggle").addEventListener("click", (e) => {
    const btn = e.target.closest(".seg-btn");
    if (!btn) return;
    state.kind = btn.dataset.value;
    setSegmented("kindToggle", state.kind);
    applyKindUI();
    setStep2Highlight(false);
    scheduleCalculate();
  });

  $("siteToggle").addEventListener("click", (e) => {
    const btn = e.target.closest(".seg-btn");
    if (!btn) return;
    setErpSite(btn.dataset.value);
    setStep2Highlight(false);
    scheduleCalculate();
  });

  if ($("modalSiteToggle")) {
    $("modalSiteToggle").addEventListener("click", (e) => {
      const btn = e.target.closest(".seg-btn");
      if (!btn) return;
      setErpSite(btn.dataset.value);
      scheduleCalculate();
    });
  }

  ["employeeName", "departmentName"].forEach((id) => {
    $(id).addEventListener("input", () => {
      state.userEditedIdentity = true;
      setIdentitySyncBadge(false, "직접 수정됨 · ERP 재동기화");
    });
  });

  if ($("identitySyncBadge")) {
    $("identitySyncBadge").addEventListener("click", async () => {
      state.userEditedIdentity = false;
      state.lastSyncedIdentity = { employeeName: "", departmentName: "" };
      await inspectErp(false, false);
    });
  }

  document.querySelectorAll(".time-24").forEach((el) => {
    el.addEventListener("input", () => handleTime24Input(el));
    el.addEventListener("blur", () => handleTime24Blur(el));
  });

  document.querySelectorAll(".money-input").forEach((el) => {
    el.addEventListener("input", () => handleMoneyInput(el));
  });

  document.querySelectorAll(".decimal-input").forEach((el) => {
    el.addEventListener("input", () => handleDecimalInput(el));
  });

  document.querySelectorAll(".panel-body input, .panel-body select, .panel-body textarea, #settingsModal input, #settingsModal select").forEach((el) => {
    el.addEventListener("input", () => {
      if (!el.classList.contains("time-24")) el.classList.remove("field-error");
      setStep2Highlight(false);
      scheduleCalculate();
    });
    el.addEventListener("change", () => {
      if (!el.classList.contains("time-24")) el.classList.remove("field-error");
      setStep2Highlight(false);
      scheduleCalculate();
    });
  });

  $("startDate").addEventListener("change", () => {
    if (
      state.kind === "field_work" ||
      !$("endDate").value ||
      $("endDate").value < $("startDate").value
    ) {
      $("endDate").value = $("startDate").value;
    }
    scheduleCalculate();
  });

  $("endDate").addEventListener("change", () => {
    scheduleCalculate();
  });

  $("excelFileInput").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const form = new FormData();
    form.append("file", file, file.name);
    try {
      const res = await fetch("/api/import-excel", { method: "POST", body: form });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "불러오기 실패");
      applyDraftToForm(data.draft);
      renderCalculation(data.calculation);
      setFooterNote("ok", `엑셀 불러오기 완료: ${file.name}`);
    } catch (err) {
      const friendly = humanizeError(err, "엑셀 파일을 불러오지 못했습니다");
      setFooterNote("error", friendly.title);
      showErpAlert(friendly.title, friendly.body, [], [], {
        quickAction: friendly.quickAction,
        techDetail: friendly.techDetail,
      });
    } finally {
      e.target.value = "";
    }
  });

  const dz = $("evidenceDropzone");
  const fi = $("evidenceFileInput");
  dz.addEventListener("click", () => fi.click());
  fi.addEventListener("change", (e) => {
    if (e.target.files?.length) addEvidenceFiles(e.target.files);
    e.target.value = "";
  });
  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("dragover");
    if (e.dataTransfer.files?.length) addEvidenceFiles(e.dataTransfer.files);
  });

  $("btnResetDraft").addEventListener("click", resetDraftFields);
  if ($("btnDownloadUpdate")) {
    $("btnDownloadUpdate").addEventListener("click", async () => {
      if (!state.updateUrl) return;
      await fetch("/api/app/open-url", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: state.updateUrl }),
      });
    });
  }
  if ($("btnDismissUpdate")) {
    $("btnDismissUpdate").addEventListener("click", () => $("updateBanner").classList.add("hidden"));
  }
  $("btnPreviewPdf").addEventListener("click", previewSettlementHtml);
  $("btnExportSettlementPdf").addEventListener("click", () => exportPdf("settlement"));
  $("btnExportBundlePdf").addEventListener("click", () => exportPdf("bundle"));
  $("btnOpenOutputFolder").addEventListener("click", async () => {
    await fetch("/api/open-folder", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: state.lastOutputPath || "" }),
    });
  });
  $("btnCopyOutputPath").addEventListener("click", async () => {
    if (!state.lastOutputPath) return;
    await navigator.clipboard.writeText(state.lastOutputPath);
    $("btnCopyOutputPath").textContent = "복사됨!";
    setTimeout(() => ($("btnCopyOutputPath").textContent = "경로복사"), 1400);
  });

  $("erpBadge").addEventListener("click", () => inspectErp(false, false));
  $("btnLaunchErp").addEventListener("click", () => launchErp(false));
  $("btnArrangeWindows").addEventListener("click", async () => {
    await fetch("/api/erp/arrange", { method: "POST" });
  });
  $("btnSaveProbe").addEventListener("click", () => inspectErp(true, false));
  $("btnFillErp").addEventListener("click", fillErp);
  $("btnPrepareApproval").addEventListener("click", prepareApproval);
  $("btnFixField").addEventListener("click", () => {
    const target = state.fixFieldId ? $(state.fixFieldId) : $("projectCode");
    if (target) {
      target.focus();
      target.select?.();
    }
  });
  $("btnGoErpCheck").addEventListener("click", () => launchErp(false));
  if ($("btnAlertQuickAction")) {
    $("btnAlertQuickAction").addEventListener("click", () => {
      const act = $("btnAlertQuickAction").dataset.action;
      hideErpAlert();
      if (act === "open_erp") launchErp(false);
      else if (act === "new_voucher") resetDraftFields();
      else if (act === "open_cred") openCredModal();
    });
  }
  if ($("btnCopyTechDetail")) {
    $("btnCopyTechDetail").addEventListener("click", async () => {
      const txt = $("erpAlertTechText")?.textContent || "";
      if (!txt) return;
      try {
        await navigator.clipboard.writeText(txt);
        $("btnCopyTechDetail").textContent = "복사됨!";
        setTimeout(() => ($("btnCopyTechDetail").textContent = "상세 내용 복사"), 1400);
      } catch (_) {}
    });
  }

  $("btnAutoLoginSettings").addEventListener("click", openCredModal);
  $("btnCloseCredModal").addEventListener("click", () => $("credModal").classList.add("hidden"));
  if ($("btnSkipCredModal")) {
    $("btnSkipCredModal").addEventListener("click", () => $("credModal").classList.add("hidden"));
  }
  $("credModal").addEventListener("click", (e) => {
    if (e.target === $("credModal")) $("credModal").classList.add("hidden");
  });
  $("credAutoLogin").addEventListener("change", updateCredPrimaryButton);
  $("btnSaveAndLogin").addEventListener("click", () => saveCredentials($("credAutoLogin").checked));
  ["credUserId", "credPassword"].forEach((id) => {
    $(id).addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        saveCredentials($("credAutoLogin").checked);
      }
    });
  });
  $("btnDeleteCred").addEventListener("click", deleteSavedCredentials);

  // Advanced Settings Modal
  if ($("btnAdvancedSettings")) {
    $("btnAdvancedSettings").addEventListener("click", () => $("settingsModal").classList.remove("hidden"));
  }
  [$("btnCloseSettingsModal"), $("btnDoneSettingsModal")].forEach((b) => {
    if (b) b.addEventListener("click", () => $("settingsModal").classList.add("hidden"));
  });
  if ($("settingsModal")) {
    $("settingsModal").addEventListener("click", (e) => {
      if (e.target === $("settingsModal")) $("settingsModal").classList.add("hidden");
    });
  }

  // In-app A4 Preview Modal
  if ($("btnClosePreviewModal")) {
    $("btnClosePreviewModal").addEventListener("click", () => $("previewModal").classList.add("hidden"));
  }
  if ($("previewModal")) {
    $("previewModal").addEventListener("click", (e) => {
      if (e.target === $("previewModal")) $("previewModal").classList.add("hidden");
    });
  }
  if ($("btnOpenPreviewExternal")) {
    $("btnOpenPreviewExternal").addEventListener("click", async () => {
      if (!state.lastPreviewUrl) return;
      await fetch("/api/app/open-url", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: state.lastPreviewUrl }),
      });
    });
  }
  window.addEventListener("resize", () => {
    if ($("previewModal") && !$("previewModal").classList.contains("hidden")) {
      fitPreviewIframeScale();
    }
  });
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      ["previewModal", "settingsModal", "credModal"].forEach((id) => {
        $(id)?.classList.add("hidden");
      });
    }
  });
}

async function init() {
  const today = todayIso();
  $("startDate").value = today;
  $("endDate").value = today;
  applyKindUI();
  bindEvents();
  await loadPreferences();
  await runCalculate();
  const insp = await inspectErp(false, true);
  if (!state.credSaved && !state.onboardingShown && !insp?.main_voucher_found) {
    state.onboardingShown = true;
    openCredModal();
  }
  checkForUpdates();
  setInterval(() => inspectErp(false, true), 5000);
}

init();
