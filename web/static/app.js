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

function setSegmented(containerId, value) {
  $(containerId).querySelectorAll(".seg-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.value === value);
  });
}

function applyKindUI() {
  const isTrip = state.kind === "business_trip";
  $("tripOnlySection").classList.toggle("hidden", !isTrip);
  $("fieldWorkMultiDayBox").classList.toggle("hidden", isTrip);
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

function showErpAlert(title, body, invalidFields = [], candidates = []) {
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
  clearFieldErrors();
}

function collectDraft() {
  const transits = [...document.querySelectorAll(".transit-row")]
    .map((row) => ({
      mode: row.querySelector(".transit-mode").value,
      amount: Number(row.querySelector(".transit-amount").value || 0),
    }))
    .filter((t) => t.mode || t.amount > 0);

  const laterTimes = [...document.querySelectorAll(".later-time")].map((el) => parseTime24(el.value, false).value);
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
    later_departure_times: laterTimes,
    destination: $("destination").value.trim(),
    project_name: $("projectName").value.trim(),
    project_code: $("projectCode").value.trim(),
    result: $("result").value.trim(),
    accommodation_region: $("accommodationRegion").value,
    special_accommodation_cost: Number($("specialAccommodationCost").value || 0),
    distance_km: Number($("distanceKm").value || 0),
    fuel_type: $("fuelType").value,
    fuel_unit_price: Number($("fuelUnitPrice").value || 0),
    toll_amount: Number($("tollAmount").value || 0),
    toll_detail: $("tollDetail").value.trim(),
    other_amount: Number($("otherAmount").value || 0),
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
  applyKindUI();

  if (draft.employee_name) $("employeeName").value = draft.employee_name;
  if (draft.department_name) $("departmentName").value = draft.department_name;
  $("employeeType").value = draft.employee_type || "일반";
  $("accountClassMode").value = draft.account_class_mode || "auto";
  $("startDate").value = draft.start_date || todayIso();
  $("endDate").value = draft.end_date || draft.start_date || todayIso();
  $("departureTime").value = (draft.departure_time || "").slice(0, 5);
  $("arrivalTime").value = (draft.arrival_time || "").slice(0, 5);
  $("destination").value = draft.destination || "";
  $("projectName").value = draft.project_name || "";
  $("projectCode").value = draft.project_code || "";
  $("result").value = draft.result || "";
  $("accommodationRegion").value = draft.accommodation_region || "서울·경기";
  $("specialAccommodationCost").value = draft.special_accommodation_cost || 0;
  $("distanceKm").value = draft.distance_km || 0;
  $("fuelType").value = draft.fuel_type || "휘발유·경유";
  $("fuelUnitPrice").value = draft.fuel_unit_price || 0;
  $("tollAmount").value = draft.toll_amount || 0;
  $("tollDetail").value = draft.toll_detail || "";
  $("otherAmount").value = draft.other_amount || 0;
  $("otherDetail").value = draft.other_detail || "";

  [...document.querySelectorAll(".transit-row")].forEach((row, i) => {
    const t = (draft.transits || [])[i];
    row.querySelector(".transit-mode").value = t?.mode || "";
    row.querySelector(".transit-amount").value = t?.amount || "";
  });
  [...document.querySelectorAll(".later-time")].forEach((inp, i) => {
    inp.value = ((draft.later_departure_times || [])[i] || "").slice(0, 5);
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

function addEvidenceFiles(fileList) {
  for (const f of fileList) state.evidenceFiles.push(f);
  renderEvidenceFiles();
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
  form.append("output_dir", $("outputDir").value.trim());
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
    setFooterNote("error", `PDF 생성 실패: ${err.message}`);
    showErpAlert("PDF 저장 실패", err.message);
  } finally {
    state.busy = false;
    btnS.disabled = false;
    btnB.disabled = false;
  }
}

async function previewSettlementHtml() {
  const draft = collectDraft();
  if (window.pywebview) {
    try {
      const r = await fetch("/api/pdf/preview-window", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(draft),
      });
      const data = await r.json();
      if (r.ok && data.ok) return;
    } catch (err) {
      console.error(err);
    }
  }
  const res = await fetch("/api/pdf/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(draft),
  });
  const html = await res.text();
  const win = window.open("", "_blank");
  if (win) {
    win.document.open();
    win.document.write(html);
    win.document.close();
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
    showErpLog(err.message);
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
      if (!silent) showErpLog(data.error || "ERP 화면을 확인하지 못했습니다.");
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
    if (saveDump) {
      showErpLog(`진단 리포트 저장: ${data.dump_path}`);
    }
    return data;
  } catch (err) {
    if (!silent) {
      setErpBadge("error", "진단 오류");
      showErpLog(err.message);
    }
    return null;
  }
}

function showErpLog(text) {
  const el = $("erpLog");
  el.textContent = typeof text === "string" ? text : JSON.stringify(text, null, 2);
  el.classList.remove("hidden");
}

function renderSteps(steps) {
  const box = $("erpStepList");
  box.innerHTML = "";
  (steps || []).forEach((s) => {
    const div = document.createElement("div");
    div.className = `step-item ${s.ok ? "ok" : "fail"}`;
    div.textContent = `${s.ok ? "✓" : "✕"} ${s.step} — ${s.detail}`;
    box.appendChild(div);
  });
  box.classList.remove("hidden");
  box.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

async function fillErp() {
  hideErpAlert();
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
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "ERP 입력 실패");
    renderSteps(data.steps);
    if (data.success) {
      hideErpAlert();
      $("erpLog").classList.add("hidden");
      setStep2Highlight(true);
      await loadPreferences();
      const warnNote = (data.warnings || []).length ? ` (${data.warnings[0]})` : "";
      setFooterNote("ok", `1단계 완료!${warnNote} 오른쪽 전표를 확인한 뒤 [2단계]를 클릭하세요.`);
    } else {
      setStep2Highlight(false);
      const summary = data.error_summary || data.note || "일부 항목을 확인하세요.";
      showErpAlert(
        "ERP 코드 검증 확인 필요",
        summary,
        data.invalid_fields || [],
        data.project_candidates || []
      );
      setFooterNote("error", summary);
    }
  } catch (err) {
    showErpAlert("ERP 자동 입력 중단", err.message);
    setFooterNote("error", err.message);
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
  form.append("output_dir", $("outputDir").value.trim());
  const expectedMode = state.evidenceFiles.length ? "bundle" : "settlement";
  const expectedSig = currentDraftSignature(draft, expectedMode);
  const canReusePdf =
    Boolean(state.lastOutputPath) && state.lastPdfSignature === expectedSig;
  form.append("existing_pdf_path", canReusePdf ? state.lastOutputPath : "");
  form.append("keep_pdf_in_output_dir", $("chkKeepStep2Pdf")?.checked ? "true" : "false");
  state.evidenceFiles.forEach((f) => form.append("files", f, f.name));

  try {
    const res = await fetch("/api/erp/prepare-approval", { method: "POST", body: form });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "결재상신 준비 실패");
    renderSteps(data.steps);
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
      setFooterNote("ok", data.note || "결재 준비 완료! 오른쪽 화면에서 [수신(팀장)] 확인 후 [결재 상신]을 클릭하세요.");
    } else {
      showErpAlert("결재상신 준비 확인 필요", data.note || "오른쪽 ERP 화면을 확인해 주세요.");
      setFooterNote("error", data.note || "결재상신 준비 확인 필요");
    }
  } catch (err) {
    showErpAlert("결재상신 준비 중단", err.message);
    setFooterNote("error", err.message);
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
  $("distanceKm").value = "0";
  $("tollAmount").value = "0";
  $("tollDetail").value = "";
  $("otherAmount").value = "0";
  $("otherDetail").value = "";
  $("specialAccommodationCost").value = "0";
  document.querySelectorAll(".transit-mode").forEach((el) => (el.value = ""));
  document.querySelectorAll(".transit-amount").forEach((el) => (el.value = ""));
  document.querySelectorAll(".later-time").forEach((el) => {
    el.value = "";
    el.classList.remove("field-error");
  });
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
  $("erpStepList").classList.add("hidden");
  $("erpLog").classList.add("hidden");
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
    msg.textContent = err.message;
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
  if (Number($("fuelUnitPrice").value || 0) === 0 && p.fuel_unit_price) {
    $("fuelUnitPrice").value = p.fuel_unit_price;
  }
  if (!$("outputDir").value && p.output_dir) $("outputDir").value = p.output_dir;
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

  document.querySelectorAll(".panel-body input, .panel-body select, .panel-body textarea").forEach((el) => {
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
    if (!$("endDate").value || $("endDate").value < $("startDate").value) {
      $("endDate").value = $("startDate").value;
    }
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
      setFooterNote("error", `엑셀 오류: ${err.message}`);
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
      body: JSON.stringify({ path: state.lastOutputPath || $("outputDir").value }),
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
