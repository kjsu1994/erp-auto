"use strict";

const state = {
  kind: "field_work",
  erpSite: "pms",
  evidenceFiles: [],
  lastCalc: null,
  lastOutputPath: "",
  recentProjects: [],
  calcTimer: null,
  busy: false,
};

const $ = (id) => document.getElementById(id);

function todayIso() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

function fmtWon(n) {
  return `${Number(n || 0).toLocaleString("ko-KR")}원`;
}

function setSegmented(containerId, value) {
  const box = $(containerId);
  box.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.value === value);
  });
}

function applyKindUI() {
  const isTrip = state.kind === "business_trip";
  $("tripOnlySection").classList.toggle("hidden", !isTrip);
  $("fieldWorkMultiDayAccordion").classList.toggle("hidden", isTrip);
  $("lblDestination").childNodes[0].textContent = isTrip ? "출장지 *" : "외근지 *";
  $("lblResult").childNodes[0].textContent = isTrip ? "출장 결과 *" : "외근 결과 *";
}

function collectDraft() {
  const transits = [...document.querySelectorAll(".transit-row")]
    .map((row) => ({
      mode: row.querySelector(".transit-mode").value,
      amount: Number(row.querySelector(".transit-amount").value || 0),
    }))
    .filter((t) => t.mode || t.amount > 0);

  const laterTimes = [...document.querySelectorAll(".later-time")].map((el) => el.value || null);

  return {
    kind: state.kind,
    erp_site: state.erpSite,
    employee_name: $("employeeName").value.trim(),
    employee_type: $("employeeType").value,
    department_name: $("departmentName").value.trim(),
    account_class_mode: $("accountClassMode").value,
    start_date: $("startDate").value || todayIso(),
    end_date: $("endDate").value || $("startDate").value || todayIso(),
    departure_time: $("departureTime").value || null,
    arrival_time: $("arrivalTime").value || null,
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
  };
}

function applyDraftToForm(draft) {
  state.kind = draft.kind || "field_work";
  state.erpSite = draft.erp_site || state.erpSite;
  setSegmented("kindToggle", state.kind);
  setSegmented("siteToggle", state.erpSite);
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

  const rows = [...document.querySelectorAll(".transit-row")];
  rows.forEach((row, i) => {
    const t = (draft.transits || [])[i];
    row.querySelector(".transit-mode").value = t?.mode || "";
    row.querySelector(".transit-amount").value = t?.amount || "";
  });

  const laterInputs = [...document.querySelectorAll(".later-time")];
  laterInputs.forEach((inp, i) => {
    inp.value = ((draft.later_departure_times || [])[i] || "").slice(0, 5);
  });
}

function renderRecentProjects() {
  const wrap = $("recentProjects");
  wrap.innerHTML = "";
  (state.recentProjects || []).slice(0, 6).forEach((proj) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chip";
    btn.textContent = proj.name ? `${proj.code} · ${proj.name.slice(0, 14)}` : proj.code;
    btn.title = `${proj.code} ${proj.name || ""}`;
    btn.onclick = () => {
      $("projectCode").value = proj.code;
      if (proj.name) $("projectName").value = proj.name;
      scheduleCalculate();
    };
    wrap.appendChild(btn);
  });
}

function renderCalculation(calc) {
  state.lastCalc = calc;
  $("sumTotal").textContent = fmtWon(calc.total_amount);
  $("sumPersonalCard").textContent = fmtWon(calc.personal_card_credit);
  $("sumOtherCredit").textContent = fmtWon(calc.other_credit);
  $("previewAccDate").textContent = calc.accounting_date;

  const items = [
    ["유류대", calc.fuel_cost, calc.fuel_detail],
    ["교통비", calc.transit_cost, calc.transit_detail],
    ["식대", calc.meal_cost, calc.meal_detail],
    ["통행료", calc.toll_cost, calc.toll_detail],
    ["숙박비", calc.accommodation_cost, calc.accommodation_detail],
    ["활동비", calc.activity_cost, calc.activity_detail],
    ["감가상각", calc.depreciation_cost, calc.depreciation_detail],
    ["기타", calc.other_cost, calc.other_detail],
  ].filter(([, amt]) => amt > 0);

  const grid = $("breakdownGrid");
  grid.innerHTML = "";
  if (!items.length) {
    grid.innerHTML = `<span class="muted">주행거리·시간·금액을 입력하면 항목별 정산 금액이 실시간 계산됩니다.</span>`;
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

  const tbody = $("voucherTbody");
  tbody.innerHTML = "";
  const editableCols = ["account", "cost_type", "sub_account", "description", "evidence", "department", "cost_center", "vendor"];
  (calc.voucher_lines || []).forEach((line, idx) => {
    const tr = document.createElement("tr");
    tr.dataset.index = String(idx);
    const cols = [
      ["line_no", line.line_no, false, false],
      ["account", line.account, true, false],
      ["cost_type", line.cost_type, true, false],
      ["sub_account", line.sub_account, true, false],
      ["debit", line.debit ? line.debit.toLocaleString("ko-KR") : "0", false, true],
      ["credit", line.credit ? line.credit.toLocaleString("ko-KR") : "0", false, true],
      ["description", line.description, true, false],
      ["evidence", line.evidence, true, false],
      ["department", line.department, true, false],
      ["cost_center", line.cost_center, true, false],
      ["vendor", line.vendor, true, false],
    ];
    cols.forEach(([key, text, editable, isNum]) => {
      const td = document.createElement("td");
      td.dataset.key = key;
      td.textContent = text;
      if (isNum) td.className = "num";
      if (editable) {
        td.contentEditable = "true";
        td.title = "클릭하여 직접 수정 가능";
        td.addEventListener("input", () => {
          state.lastCalc.voucher_lines[idx][key] = td.textContent.trim();
        });
      }
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });

  $("mgmtVendorPreview").textContent = $("employeeName").value.trim() || "(미입력)";
  $("mgmtProjectPreview").textContent = $("projectCode").value.trim() || "(미입력)";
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
    const calc = await res.json();
    renderCalculation(calc);
  } catch (err) {
    console.error(err);
  }
}

function scheduleCalculate() {
  clearTimeout(state.calcTimer);
  state.calcTimer = setTimeout(runCalculate, 120);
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
}

function addEvidenceFiles(fileList) {
  for (const f of fileList) {
    state.evidenceFiles.push(f);
  }
  renderEvidenceFiles();
}

async function exportPdf(mode) {
  const draft = collectDraft();
  const statusEl = $("pdfStatus");
  statusEl.className = "status-note";
  statusEl.textContent = mode === "bundle" ? "통합 증빙 PDF를 생성하는 중..." : "정산서 PDF를 생성하는 중...";
  statusEl.classList.remove("hidden");

  const form = new FormData();
  form.append("draft_json", JSON.stringify(draft));
  form.append("mode", mode);
  form.append("output_dir", $("outputDir").value.trim());
  if (mode === "bundle") {
    state.evidenceFiles.forEach((f) => form.append("files", f, f.name));
  }

  try {
    const res = await fetch("/api/pdf/generate", { method: "POST", body: form });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "PDF 생성 실패");
    state.lastOutputPath = data.primary_path;
    $("btnOpenOutputFolder").classList.remove("hidden");
    statusEl.textContent = `저장 완료: ${data.primary_path}`;
    await loadPreferences();
  } catch (err) {
    statusEl.className = "status-note error";
    statusEl.textContent = `PDF 생성 실패: ${err.message}`;
  }
}

async function previewSettlementHtml() {
  const draft = collectDraft();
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
  b.className = `badge ${cls}`;
  b.textContent = text;
}

async function launchErp(navigate = false) {
  setErpBadge("pending", "ERP 탭 여는 중...");
  try {
    const res = await fetch("/api/erp/launch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ site: state.erpSite, navigate }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "실행 실패");
    setErpBadge("ok", "ERP 탭 열림 · 로그인하세요");
  } catch (err) {
    setErpBadge("error", "ERP 탭 열기 실패");
    showErpLog(err.message);
  }
}

async function inspectErp(saveDump = false, silent = false) {
  if (silent && state.busy) return;
  try {
    const res = await fetch(`/api/erp/inspect?save_dump=${saveDump ? "true" : "false"}`);
    const data = await res.json();
    if (!data.ok) {
      setErpBadge("pending", "ERP 탭 대기 중");
      if (!silent) showErpLog(data.error || "ERP 화면을 확인하지 못했습니다.");
      return;
    }
    if (data.identity?.employeeName && !$("employeeName").value.trim()) {
      $("employeeName").value = data.identity.employeeName;
    }
    if (data.identity?.departmentName && !$("departmentName").value.trim()) {
      $("departmentName").value = data.identity.departmentName;
    }
    if (data.identity?.employeeName || data.identity?.departmentName) {
      scheduleCalculate();
    }
    if (data.main_voucher_found) {
      setErpBadge("ok", data.management_grid_found ? "전표입력 + 관리항목 연결됨" : "전표입력 연결됨");
    } else {
      setErpBadge("pending", "ERP 열림 · 전표입력 탭을 여세요");
    }
    if (saveDump) {
      showErpLog(`진단 리포트 저장됨: ${data.dump_path}\n\n` + JSON.stringify({
        site: data.site,
        identity: data.identity,
        main_voucher_found: data.main_voucher_found,
        management_grid_found: data.management_grid_found,
        main_headers: data.main_voucher?.headers || [],
        main_map: data.main_voucher?.headerMap || {},
        mgmt_headers: data.management_grid?.headers || [],
      }, null, 2));
    }
  } catch (err) {
    if (!silent) {
      setErpBadge("error", "진단 오류");
      showErpLog(err.message);
    }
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
}

async function fillErp() {
  if (!state.lastCalc || !state.lastCalc.voucher_lines.length) {
    showErpLog("입력할 전표 행이 없습니다. 주행거리·금액 등 정산 내역을 먼저 입력하세요.");
    return;
  }
  const missing = [];
  if (!$("employeeName").value.trim()) missing.push("이름");
  if (!$("departmentName").value.trim()) missing.push("귀속부서");
  if (!$("projectCode").value.trim()) missing.push("프로젝트 코드");
  if (missing.length) {
    showErpLog(`필수 항목을 먼저 입력하세요: ${missing.join(", ")}`);
    return;
  }
  const btn = $("btnFillErp");
  state.busy = true;
  btn.disabled = true;
  btn.textContent = "ERP 전표 입력 중...";
  try {
    const payload = {
      accounting_date: state.lastCalc.accounting_date,
      employee_name: $("employeeName").value.trim(),
      project_code: $("projectCode").value.trim(),
      voucher_lines: state.lastCalc.voucher_lines,
      fill_management: $("chkFillManagement").checked,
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
    showErpLog(data.note + (data.warnings?.length ? `\n경고: ${data.warnings.join(" / ")}` : ""));
  } catch (err) {
    showErpLog(`ERP 입력 중단: ${err.message}`);
  } finally {
    state.busy = false;
    btn.disabled = false;
    btn.textContent = "▶ ERP 전표 + 관리항목 자동 입력";
  }
}

function applyCredentialStatus(cred) {
  const c = cred || { saved: false, user_id: "", auto_login: false };
  const btn = $("btnAutoLoginSettings");
  btn.textContent = c.saved && c.auto_login ? "자동 로그인 ON" : (c.saved ? "계정 저장됨" : "자동 로그인 설정");
  $("credUserId").value = c.user_id || "";
  $("credPassword").value = "";
  $("credAutoLogin").checked = c.saved ? Boolean(c.auto_login) : true;
  $("btnDeleteCred").classList.toggle("hidden", !c.saved);
  const info = $("credSavedInfo");
  if (c.saved) {
    info.className = "status-note";
    info.textContent = `현재 저장된 계정: ${c.user_id} (자동 로그인 ${c.auto_login ? "켜짐" : "꺼짐"})`;
    info.classList.remove("hidden");
  } else {
    info.classList.add("hidden");
  }
}

async function saveCredentials(loginNow) {
  const msg = $("credMsg");
  msg.className = "status-note";
  msg.textContent = loginNow ? "계정을 암호화 저장하고 ERP 자동 로그인 및 전표입력 화면을 여는 중..." : "계정을 암호화 저장하는 중...";
  msg.classList.remove("hidden");
  $("btnSaveAndLogin").disabled = true;
  $("btnSaveCredOnly").disabled = true;
  state.busy = true;
  try {
    const payload = {
      user_id: $("credUserId").value.trim(),
      password: $("credPassword").value || null,
      auto_login: $("credAutoLogin").checked,
      login_now: loginNow,
      site: state.erpSite,
    };
    const res = await fetch("/api/credentials", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "저장 실패");
    applyCredentialStatus(data.credentials);
    if (loginNow && data.login_result) {
      if (data.login_result.ok) {
        msg.textContent = data.login_result.message || "자동 로그인 및 전표입력 연결 완료!";
        await inspectErp(false, true);
        setTimeout(() => $("credModal").classList.add("hidden"), 900);
      } else {
        msg.className = "status-note error";
        msg.textContent = data.login_result.message || "자동 로그인을 완료하지 못했습니다.";
      }
    } else {
      msg.textContent = "DPAPI 암호화 저장 완료! 다음 실행부터 자동으로 로그인·전표입력까지 연결됩니다.";
    }
  } catch (err) {
    msg.className = "status-note error";
    msg.textContent = err.message;
  } finally {
    state.busy = false;
    $("btnSaveAndLogin").disabled = false;
    $("btnSaveCredOnly").disabled = false;
  }
}

async function deleteSavedCredentials() {
  const res = await fetch("/api/credentials", { method: "DELETE" });
  const data = await res.json();
  applyCredentialStatus(data.credentials);
  const msg = $("credMsg");
  msg.className = "status-note";
  msg.textContent = "저장된 ERP 계정을 완전히 삭제했습니다.";
  msg.classList.remove("hidden");
}

async function loadPreferences() {
  const res = await fetch("/api/preferences");
  const data = await res.json();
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
    state.erpSite = p.erp_site;
    setSegmented("siteToggle", state.erpSite);
  }
  if (data.browser?.open) {
    setErpBadge("ok", "ERP 브라우저 열림");
  }
}

function bindEvents() {
  $("kindToggle").addEventListener("click", (e) => {
    const btn = e.target.closest(".seg-btn");
    if (!btn) return;
    state.kind = btn.dataset.value;
    setSegmented("kindToggle", state.kind);
    applyKindUI();
    scheduleCalculate();
  });

  $("siteToggle").addEventListener("click", (e) => {
    const btn = e.target.closest(".seg-btn");
    if (!btn) return;
    state.erpSite = btn.dataset.value;
    setSegmented("siteToggle", state.erpSite);
    scheduleCalculate();
  });

  document.querySelectorAll(".col-left input, .col-left select, .col-left textarea").forEach((el) => {
    if (el.id === "excelFileInput") return;
    el.addEventListener("input", scheduleCalculate);
    el.addEventListener("change", scheduleCalculate);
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
    } catch (err) {
      alert(`엑셀 불러오기 오류: ${err.message}`);
    } finally {
      e.target.value = "";
    }
  });

  // Evidence dropzone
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

  $("btnCopyTsv").addEventListener("click", async () => {
    if (!state.lastCalc?.voucher_lines?.length) return;
    const tsv = state.lastCalc.voucher_lines
      .map((l) => [l.line_no, l.account, l.cost_type, l.sub_account, l.debit, l.credit, l.description, l.evidence, l.department, l.cost_center, l.vendor].join("\t"))
      .join("\n");
    await navigator.clipboard.writeText(tsv);
    $("btnCopyTsv").textContent = "복사 완료!";
    setTimeout(() => ($("btnCopyTsv").textContent = "TSV 복사 (수동 붙여넣기용)"), 1500);
  });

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

  $("btnAutoLoginSettings").addEventListener("click", () => {
    $("credMsg").classList.add("hidden");
    $("credModal").classList.remove("hidden");
  });
  $("btnCloseCredModal").addEventListener("click", () => $("credModal").classList.add("hidden"));
  $("credModal").addEventListener("click", (e) => {
    if (e.target === $("credModal")) $("credModal").classList.add("hidden");
  });
  $("btnSaveAndLogin").addEventListener("click", () => saveCredentials(true));
  $("btnSaveCredOnly").addEventListener("click", () => saveCredentials(false));
  $("btnDeleteCred").addEventListener("click", deleteSavedCredentials);
  $("btnLaunchErp").addEventListener("click", () => launchErp(false));
  $("btnInspectErp").addEventListener("click", () => inspectErp(false, false));
  $("btnSaveProbe").addEventListener("click", () => inspectErp(true, false));
  $("btnFillErp").addEventListener("click", fillErp);
  $("btnFullscreen").addEventListener("click", async () => {
    try {
      if (!document.fullscreenElement) {
        await document.documentElement.requestFullscreen();
      } else {
        await document.exitFullscreen();
      }
    } catch (err) {
      console.error(err);
    }
  });
  document.addEventListener("fullscreenchange", () => {
    $("btnFullscreen").textContent = document.fullscreenElement ? "전체화면 해제" : "전체화면";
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
  await inspectErp(false, true);
  setInterval(() => inspectErp(false, true), 5000);
}

init();
