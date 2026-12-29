(() => {
  "use strict";

  const ALIASES = {
    lineNo: ["행번호", "행번", "순번", "no"],
    account: ["계정과목", "계정명", "계정코드", "계정"],
    costType: ["비용구분", "원가구분"],
    subAccount: ["계정세목", "세목"],
    debit: ["차변금액", "차변"],
    credit: ["대변금액", "대변"],
    description: ["적요", "내용"],
    evidence: ["증빙", "증빙구분"],
    department: ["귀속부서", "부서"],
    costCenter: ["코스트센터", "프로젝트코드", "원가부문"],
    vendor: ["거래처", "거래처명", "사원", "대상자"],
    mgmtItem: ["관리항목"],
    mgmtValue: ["관리항목값", "관리항목내용", "항목값"],
  };

  const normalize = (val) =>
    String(val ?? "")
      .normalize("NFKC")
      .replace(/[\s_()\[\]{}·.\-\/]/g, "")
      .toLowerCase();

  function cellText(sheet, row, col, area) {
    try {
      if (area !== undefined && typeof sheet.getText === "function") {
        return String(sheet.getText(row, col, area) ?? "");
      }
      if (typeof sheet.getText === "function") {
        const t = sheet.getText(row, col);
        if (t !== null && t !== undefined && String(t) !== "") return String(t);
      }
      if (typeof sheet.getValue === "function") {
        return String(sheet.getValue(row, col) ?? "");
      }
    } catch {
      // ignore
    }
    return "";
  }

  function isVisible(el) {
    if (!el || !(el instanceof Element)) return false;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden" || Number(style.opacity || 1) === 0) {
      return false;
    }
    const r = el.getBoundingClientRect();
    return r.width > 10 && r.height > 10;
  }

  function collectSpreadInstances() {
    const sheetsApi = window.GC?.Spread?.Sheets;
    if (!sheetsApi?.findControl) return [];

    const hostCandidates = new Set();
    document.querySelectorAll("canvas").forEach((canvas) => {
      let cur = canvas;
      for (let d = 0; cur && d < 7; d += 1) {
        hostCandidates.add(cur);
        cur = cur.parentElement;
      }
    });
    document
      .querySelectorAll("[id*='spread' i], [class*='spread' i], [id*='sheet' i], [class*='gc-' i], [gcuielement]")
      .forEach((el) => hostCandidates.add(el));

    const results = [];
    const seen = new Set();
    for (const host of hostCandidates) {
      try {
        const wb = sheetsApi.findControl(host);
        if (!wb || typeof wb.getActiveSheet !== "function" || seen.has(wb)) continue;
        seen.add(wb);
        const realHost = (typeof wb.getHost === "function" ? wb.getHost() : null) || host;
        if (!isVisible(realHost)) continue;
        results.push({ workbook: wb, host: realHost });
      } catch {
        // non-host element
      }
    }
    return results;
  }

  function mapHeaders(sheet) {
    const colHeaderArea = window.GC?.Spread?.Sheets?.SheetArea?.colHeader;
    const colCount = Math.min(Number(sheet.getColumnCount?.() || 0), 80);
    const rowCount = Math.min(Number(sheet.getRowCount?.() || 0), 500);

    const headerRowCandidates = [{ headerRow: -1, values: [] }];
    for (let c = 0; c < colCount; c += 1) {
      // Check multi-row column headers (last row of colHeader often holds leaf label)
      const chRows = Number(sheet.getRowCount?.(colHeaderArea) || 1);
      let label = "";
      for (let hr = chRows - 1; hr >= 0; hr -= 1) {
        const t = cellText(sheet, hr, c, colHeaderArea).trim();
        if (t) {
          label = t;
          break;
        }
      }
      headerRowCandidates[0].values.push(label);
    }

    for (let r = 0; r < Math.min(rowCount, 5); r += 1) {
      const vals = [];
      for (let c = 0; c < colCount; c += 1) vals.push(cellText(sheet, r, c).trim());
      headerRowCandidates.push({ headerRow: r, values: vals });
    }

    let best = { headerRow: -1, headers: [], map: {}, score: -1 };
    for (const cand of headerRowCandidates) {
      const map = {};
      for (let c = 0; c < cand.values.length; c += 1) {
        const norm = normalize(cand.values[c]);
        if (!norm) continue;
        for (const [key, list] of Object.entries(ALIASES)) {
          if (map[key] !== undefined) continue;
          if (list.some((alias) => norm === normalize(alias) || norm.includes(normalize(alias)))) {
            map[key] = c;
          }
        }
      }
      const score = Object.keys(map).length;
      if (score > best.score) {
        best = { headerRow: cand.headerRow, headers: cand.values, map, score };
      }
    }
    return { ...best, rowCount, colCount };
  }

  function classifyGrid(headerInfo, host) {
    const hostId = String(host?.id || "");
    if (hostId === "queryListArea_c") return "code_help";
    if (hostId === "SS_Rem_c") return "management";
    if (hostId === "SS_Row_c") return "main_voucher";

    const m = headerInfo.map;
    if (m.account !== undefined && m.debit !== undefined && m.credit !== undefined) {
      return "main_voucher";
    }
    const normHeaders = headerInfo.headers.map(normalize);
    if (normHeaders.some((h) => h === "관리항목코드" || h === "거래처코드" || h === "개인코드")) {
      return "code_help";
    }
    if (normHeaders.includes("관리항목") && normHeaders.includes("관리항목값")) {
      return "management";
    }
    const joined = normHeaders.join("|");
    if (joined.includes(normalize("프로젝트")) || joined.includes(normalize("거래처")) || joined.includes(normalize("코드"))) {
      return "code_help";
    }
    return "other";
  }

  function describeInstances() {
    const instances = collectSpreadInstances();
    return instances.map(({ workbook, host }, index) => {
      const sheet = workbook.getActiveSheet();
      const info = mapHeaders(sheet);
      const role = classifyGrid(info, host);
      const rect = host.getBoundingClientRect();
      const sampleRows = [];
      const startR = Math.max(info.headerRow + 1, 0);
      const maxR = Math.min(info.rowCount, startR + 12);
      for (let r = startR; r < maxR; r += 1) {
        const rowVals = [];
        for (let c = 0; c < Math.min(info.colCount, 20); c += 1) {
          rowVals.push(cellText(sheet, r, c).trim());
        }
        if (rowVals.some(Boolean)) {
          sampleRows.push({ row: r, cells: rowVals });
        }
      }
      return {
        index,
        role,
        sheetName: String(sheet.name?.() || ""),
        rowCount: info.rowCount,
        colCount: info.colCount,
        headerRow: info.headerRow,
        headers: info.headers,
        headerMap: info.map,
        hostId: host.id || "",
        hostRect: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
        sampleRows,
      };
    });
  }

  function getCellRectInFrame(gridIndex, row, col) {
    const instances = collectSpreadInstances();
    const target = instances[gridIndex];
    if (!target) return null;
    const { workbook, host } = target;
    const sheet = workbook.getActiveSheet();
    try {
      const VP = window.GC?.Spread?.Sheets?.VerticalPosition;
      const HP = window.GC?.Spread?.Sheets?.HorizontalPosition;
      if (typeof sheet.showCell === "function") {
        sheet.showCell(row, col, VP ? VP.nearest : 2, HP ? HP.nearest : 2);
      }
      if (typeof sheet.setActiveCell === "function") {
        sheet.setActiveCell(row, col);
      }
    } catch {
      // ignore scroll errors
    }
    try {
      host.scrollIntoView({ block: "nearest", inline: "nearest" });
    } catch {
      // ignore
    }
    const hostRect = host.getBoundingClientRect();
    let cellRect = null;
    try {
      cellRect = sheet.getCellRect(row, col);
      if (!cellRect || !Number.isFinite(cellRect.x) || !Number.isFinite(cellRect.y)) {
        cellRect = sheet.getCellRect(row, col, 1, 1) || sheet.getCellRect(row, col, 0, 1) || sheet.getCellRect(row, col, 1, 0);
      }
    } catch {
      cellRect = null;
    }
    if (
      !cellRect ||
      !Number.isFinite(cellRect.x) ||
      !Number.isFinite(cellRect.y) ||
      !Number.isFinite(cellRect.width) ||
      !Number.isFinite(cellRect.height) ||
      cellRect.width <= 0 ||
      cellRect.height <= 0
    ) {
      return null;
    }
    const cx = hostRect.left + cellRect.x + cellRect.width / 2;
    const cy = hostRect.top + cellRect.y + cellRect.height / 2;
    if (!Number.isFinite(cx) || !Number.isFinite(cy)) {
      return null;
    }
    return {
      x: hostRect.left + cellRect.x,
      y: hostRect.top + cellRect.y,
      width: cellRect.width,
      height: cellRect.height,
      centerX: cx,
      centerY: cy,
    };
  }

  function getRowHeaderRectInFrame(gridIndex, row) {
    const instances = collectSpreadInstances();
    const target = instances[gridIndex];
    if (!target) return null;
    const { workbook, host } = target;
    const sheet = workbook.getActiveSheet();
    try {
      const VP = window.GC?.Spread?.Sheets?.VerticalPosition;
      const HP = window.GC?.Spread?.Sheets?.HorizontalPosition;
      if (typeof sheet.showCell === "function") {
        sheet.showCell(row, 0, VP ? VP.nearest : 2, HP ? HP.nearest : 2);
      }
    } catch {
      // ignore scroll errors
    }
    try {
      host.scrollIntoView({ block: "nearest", inline: "nearest" });
    } catch {
      // ignore
    }
    const hostRect = host.getBoundingClientRect();
    const SheetArea = window.GC?.Spread?.Sheets?.SheetArea;
    const rowHeaderArea = SheetArea?.rowHeader;
    const colHeaderArea = SheetArea?.colHeader;

    let rhW = 0;
    try {
      const rhColCnt = Math.max(Number(sheet.getColumnCount?.(rowHeaderArea) || 1), 1);
      for (let c = 0; c < rhColCnt; c += 1) {
        const w = Number(sheet.getColumnWidth?.(c, rowHeaderArea) || 0);
        if (Number.isFinite(w) && w > 0) rhW += w;
      }
    } catch {
      rhW = 0;
    }
    if (!Number.isFinite(rhW) || rhW <= 0) rhW = 40;

    let cellRect = null;
    try {
      cellRect = sheet.getCellRect(row, 0);
      if (!cellRect || !Number.isFinite(cellRect.y) || !Number.isFinite(cellRect.height) || cellRect.height <= 0) {
        cellRect = sheet.getCellRect(row, 0, 1, 1) || sheet.getCellRect(row, 0, 0, 1) || sheet.getCellRect(row, 0, 1, 0);
      }
    } catch {
      cellRect = null;
    }

    let relY = null;
    let rowH = null;
    if (cellRect && Number.isFinite(cellRect.y) && Number.isFinite(cellRect.height) && cellRect.height > 0) {
      relY = cellRect.y;
      rowH = cellRect.height;
    } else {
      try {
        const chH = Number(sheet.getRowHeight?.(0, colHeaderArea) || 28);
        const h = Number(sheet.getRowHeight?.(row) || sheet.getRowHeight?.(0) || 26);
        if (Number.isFinite(chH) && Number.isFinite(h) && h > 0) {
          relY = chH + row * h;
          rowH = h;
        }
      } catch {
        // ignore
      }
    }
    if (!Number.isFinite(relY) || !Number.isFinite(rowH) || rowH <= 0) {
      return null;
    }
    const cx = hostRect.left + rhW / 2;
    const cy = hostRect.top + relY + rowH / 2;
    if (!Number.isFinite(cx) || !Number.isFinite(cy)) {
      return null;
    }
    return {
      x: hostRect.left,
      y: hostRect.top + relY,
      width: rhW,
      height: rowH,
      centerX: cx,
      centerY: cy,
    };
  }

  function findFilledRowRange(gridIndex, maxScanRows = 100) {
    const instances = collectSpreadInstances();
    const target = instances[gridIndex];
    if (!target) return { count: 0, firstRow: -1, lastRow: -1, rows: [] };
    const sheet = target.workbook.getActiveSheet();
    const info = mapHeaders(sheet);
    const startRow = Math.max(info.headerRow + 1, 0);
    const maxR = Math.min(info.rowCount, startRow + Math.max(Number(maxScanRows) || 100, 1));
    const m = info.map || {};
    const textCols = ["lineNo", "account", "costType", "subAccount", "description", "evidence", "department", "costCenter", "vendor"]
      .map((k) => m[k])
      .filter((c) => typeof c === "number");
    const numCols = ["debit", "credit"]
      .map((k) => m[k])
      .filter((c) => typeof c === "number");
    const fallbackCols = Math.min(info.colCount, 12);

    const filledRows = [];
    for (let r = startRow; r < maxR; r += 1) {
      let hasData = false;
      if (textCols.length > 0 || numCols.length > 0) {
        for (const c of textCols) {
          if (cellText(sheet, r, c).trim() !== "") {
            hasData = true;
            break;
          }
        }
        if (!hasData) {
          for (const c of numCols) {
            const raw = cellText(sheet, r, c).replace(/[,\s]/g, "").trim();
            if (raw !== "" && raw !== "0" && raw !== "0.0" && raw !== "0.00") {
              hasData = true;
              break;
            }
          }
        }
      } else {
        for (let c = 0; c < fallbackCols; c += 1) {
          const raw = cellText(sheet, r, c).replace(/[,\s]/g, "").trim();
          if (raw !== "" && raw !== "0") {
            hasData = true;
            break;
          }
        }
      }
      if (hasData) filledRows.push(r);
    }
    return {
      count: filledRows.length,
      firstRow: filledRows.length ? filledRows[0] : -1,
      lastRow: filledRows.length ? filledRows[filledRows.length - 1] : -1,
      rows: filledRows,
    };
  }

  function readRows(gridIndex, startRow, count) {
    const instances = collectSpreadInstances();
    const target = instances[gridIndex];
    if (!target) return [];
    const sheet = target.workbook.getActiveSheet();
    const colCount = Math.min(Number(sheet.getColumnCount?.() || 0), 30);
    const maxRows = Number(sheet.getRowCount?.() || 0);
    const out = [];
    for (let r = startRow; r < Math.min(startRow + count, maxRows); r += 1) {
      const cells = [];
      for (let c = 0; c < colCount; c += 1) {
        cells.push(cellText(sheet, r, c).trim());
      }
      out.push({ row: r, cells });
    }
    return out;
  }

  function readInternalCodes(gridIndex, startRow, count) {
    const instances = collectSpreadInstances();
    const target = instances[gridIndex];
    if (!target) return { hasInternalColumns: false, columnMap: {}, rows: [] };
    const sheet = target.workbook.getActiveSheet();
    const colHeaderArea = window.GC?.Spread?.Sheets?.SheetArea?.colHeader;
    const colCount = Math.min(Number(sheet.getColumnCount?.() || 0), 100);
    const maxRows = Number(sheet.getRowCount?.() || 0);

    const targets = {
      account: "계정과목내부코드",
      costType: "비용구분내부코드",
      subAccount: "계정세목내부코드",
      vendor: "거래처내부코드",
      evidence: "증빙내부코드",
      department: "귀속부서내부코드",
      costCenter: "코스트센터내부코드",
      mgmtValue: "관리항목값내부코드",
    };
    const columnMap = {};
    for (let c = 0; c < colCount; c += 1) {
      const h = normalize(cellText(sheet, 0, c, colHeaderArea));
      for (const [key, label] of Object.entries(targets)) {
        if (columnMap[key] === undefined && h === normalize(label)) {
          columnMap[key] = c;
        }
      }
    }
    const hasInternalColumns = Object.keys(columnMap).length > 0;
    const rows = [];
    if (hasInternalColumns) {
      for (let r = startRow; r < Math.min(startRow + count, maxRows); r += 1) {
        const codes = {};
        for (const [key, col] of Object.entries(columnMap)) {
          codes[key] = cellText(sheet, r, col).trim();
        }
        rows.push({ row: r, codes });
      }
    }
    return { hasInternalColumns, columnMap, rows };
  }

  function readIdentity() {
    let dept = "";
    let emp = "";
    const deptEl = document.querySelector(
      "#txtRegDeptName_txt, input[name='txtRegDeptName_txt'], [fieldname='RegDeptName'] input, #txtDeptName_txt, [fieldname='DeptName'] input"
    );
    const empEl = document.querySelector(
      "#txtRegEmpName_txt, input[name='txtRegEmpName_txt'], [fieldname='RegEmpName'] input, #txtEmpName_txt, [fieldname='EmpName'] input"
    );
    if (deptEl?.value) dept = String(deptEl.value).trim();
    if (empEl?.value) emp = String(empEl.value).trim();

    if (!dept || !emp) {
      const text = String(document.body?.innerText || "").replace(/\u00a0/g, " ");
      const deptMatch = text.match(/기표부서\s*[:：]\s*([^\s\n|]+)/);
      const empMatch = text.match(/기표자\s*[:：]\s*([^\s\n|]+)/);
      if (!dept && deptMatch) dept = deptMatch[1].trim();
      if (!emp && empMatch) emp = empMatch[1].trim();
    }
    return { departmentName: dept, employeeName: emp };
  }

  function findAccountingDateRect() {
    const isDateInput = (el) =>
      el &&
      el.matches?.("input:not([type=hidden]):not([type=password]):not([disabled])") &&
      isVisible(el);

    // 1) Explicit metadata or ID
    for (const sel of [
      "[caption*='회계일'] input",
      "[fieldname*='AccDate' i] input",
      "[fieldname*='SlipDate' i] input",
      "input[id*='AccDate' i]",
      "input[name*='AccDate' i]",
    ]) {
      const el = document.querySelector(sel);
      if (isDateInput(el)) {
        const r = el.getBoundingClientRect();
        return { found: true, value: el.value || "", centerX: r.left + r.width / 2, centerY: r.top + r.height / 2, id: el.id || "" };
      }
    }

    // 2) Label / nearby text "회계일"
    const nodes = [...document.querySelectorAll("label, th, td, span, div")];
    for (const node of nodes) {
      const own = [...node.childNodes]
        .filter((n) => n.nodeType === Node.TEXT_NODE)
        .map((n) => n.textContent)
        .join(" ")
        .trim();
      if (!own || !normalize(own).includes("회계일")) continue;
      if (!isVisible(node)) continue;
      const candidates = [
        node.nextElementSibling,
        node.nextElementSibling?.querySelector?.("input"),
        node.parentElement?.querySelector?.("input"),
        node.closest("tr, .row, .form-row, td, div")?.querySelector?.("input"),
      ].filter(Boolean);
      for (const c of candidates) {
        if (isDateInput(c)) {
          const r = c.getBoundingClientRect();
          return { found: true, value: c.value || "", centerX: r.left + r.width / 2, centerY: r.top + r.height / 2, id: c.id || "" };
        }
      }
    }
    return { found: false };
  }

  function findCodeHelpModal() {
    // Detect SystemEver code-help modal (e.g. "계정관리항목값", "거래처") with search input & optional "적용" button
    const buttons = [...document.querySelectorAll("button, a, input[type=button]")]
      .filter((el) => isVisible(el) && normalize(el.textContent || el.value) === "적용");

    for (const applyBtn of buttons) {
      let container = applyBtn.parentElement;
      for (let d = 0; container && d < 8; d += 1) {
        const textInputs = [...container.querySelectorAll("input[type=text], input:not([type])")]
          .filter((inp) => isVisible(inp) && !inp.readOnly && !inp.disabled);
        if (textInputs.length > 0) {
          const inp = textInputs[0];
          const ir = inp.getBoundingClientRect();
          const ar = applyBtn.getBoundingClientRect();
          // Also check for search icon button next to the input
          let searchRect = null;
          const srch = [...container.querySelectorAll("button, a")]
            .find((b) => isVisible(b) && b !== applyBtn && b.getBoundingClientRect().top <= ir.bottom + 15 && b.getBoundingClientRect().left >= ir.right - 5 && b.getBoundingClientRect().width <= 60);
          if (srch) {
            const sr = srch.getBoundingClientRect();
            searchRect = { centerX: sr.left + sr.width / 2, centerY: sr.top + sr.height / 2 };
          }
          const titleEl = container.querySelector("#codeHelpSheetTitle, .txtTitle, h1, h2, h3");
          const title = String(titleEl?.textContent || "").trim();
          return {
            found: true,
            title,
            inputValue: inp.value || "",
            inputRect: { centerX: ir.left + ir.width / 2, centerY: ir.top + ir.height / 2 },
            applyRect: { centerX: ar.left + ar.width / 2, centerY: ar.top + ar.height / 2 },
            searchRect,
          };
        }
        container = container.parentElement;
      }
    }
    return { found: false };
  }

  function isExactCodeMatch(rawText, rawQuery) {
    const t = String(rawText || "").trim().toLowerCase();
    const q = String(rawQuery || "").trim().toLowerCase();
    if (!t || !q) return false;
    if (t === q) return true;
    // Matches "..._CKS-26-002" or "(CKS-26-002)" or standalone token
    const escaped = q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return new RegExp(`(^|[\\s_(\\[\\/:])${escaped}($|[\\s_)\\]\\/:])`, "i").test(t);
  }

  function findCodeHelpTarget(queryText) {
    const normQ = normalize(queryText);
    if (!normQ) return null;

    // 1) Check visible SpreadJS code_help/other grids (often rendered inside modal/popup layer)
    const instances = collectSpreadInstances();
    for (let i = instances.length - 1; i >= 0; i -= 1) {
      const { workbook, host } = instances[i];
      const sheet = workbook.getActiveSheet();
      const info = mapHeaders(sheet);
      const role = classifyGrid(info, host);
      if (role === "main_voucher" || role === "management") continue;
      const startR = Math.max(info.headerRow + 1, 0);
      const maxR = Math.min(info.rowCount, startR + 100);
      const strictHits = [];
      const exactHits = [];
      const partialHits = [];
      const rawQLow = String(queryText || "").trim().toLowerCase();
      for (let r = startR; r < maxR; r += 1) {
        const rowTexts = [];
        let matchCol = -1;
        let isStrict = false;
        let isExact = false;
        const maxCols = Math.min(info.colCount, 12);
        for (let c = 0; c < maxCols; c += 1) {
          const txt = cellText(sheet, r, c).trim();
          rowTexts.push(txt);
          if (txt) {
            if (txt.toLowerCase() === rawQLow) {
              isStrict = true;
              isExact = true;
              matchCol = c;
            } else if (isExactCodeMatch(txt, queryText)) {
              isExact = true;
              if (matchCol < 0) matchCol = c;
            } else if (matchCol < 0 && normalize(txt).includes(normQ)) {
              matchCol = c;
            }
          }
        }
        const joined = normalize(rowTexts.join(" "));
        if (joined.includes(normQ)) {
          const display = (matchCol >= 0 ? rowTexts[matchCol] : "") || rowTexts.find(Boolean) || "";
          const cand = { row: r, matchCol, display, rowTexts, maxCols };
          if (isStrict) strictHits.push(cand);
          else if (isExact) exactHits.push(cand);
          else partialHits.push(cand);
        }
      }

      const allOrdered = [...strictHits, ...exactHits, ...partialHits];
      if (allOrdered.length >= 1) {
        const best = allOrdered[0];
        const colTryOrder = [];
        if (best.matchCol >= 0) colTryOrder.push(best.matchCol);
        for (let c = 0; c < best.maxCols; c += 1) {
          if (c !== best.matchCol) colTryOrder.push(c);
        }
        for (const c of colTryOrder) {
          const rect = getCellRectInFrame(i, best.row, c);
          if (rect && rect.width > 5 && rect.height > 5) {
            const display = best.rowTexts[c] || best.display || "";
            return {
              kind: "spread",
              gridIndex: i,
              row: best.row,
              col: c,
              display,
              rowTexts: best.rowTexts,
              centerX: rect.centerX,
              centerY: rect.centerY,
              ambiguous: false,
              multiMatch: allOrdered.length > 1,
              matchCount: allOrdered.length,
              candidates: allOrdered.slice(0, 6).map((h) => h.display),
            };
          }
        }
      }
    }

    // 2) Check visible HTML table / list popup items
    const containers = document.querySelectorAll(
      "[role=dialog], .ui-dialog, .modal, .popup, [class*='popup' i], [class*='dialog' i], [class*='layer' i], [class*='dropdown' i], [class*='autocomplete' i]"
    );
    for (const container of containers) {
      if (!isVisible(container)) continue;
      const rows = container.querySelectorAll("tr, li, [role=option], [role=row]");
      const exactHits = [];
      const partialHits = [];
      for (const row of rows) {
        if (!isVisible(row)) continue;
        const txt = String(row.textContent || "").trim();
        if (normalize(txt).includes(normQ)) {
          const r = row.getBoundingClientRect();
          const hitObj = {
            kind: "dom",
            display: txt.slice(0, 120),
            text: txt.slice(0, 120),
            centerX: r.left + r.width / 2,
            centerY: r.top + r.height / 2,
          };
          if (isExactCodeMatch(txt, queryText)) exactHits.push(hitObj);
          else partialHits.push(hitObj);
        }
      }
      if (exactHits.length >= 1) {
        return {
          ...exactHits[0],
          ambiguous: false,
          multiMatch: exactHits.length > 1,
          matchCount: exactHits.length,
          candidates: exactHits.slice(0, 6).map((h) => h.display),
        };
      }
      if (partialHits.length >= 1) {
        return {
          ...partialHits[0],
          ambiguous: false,
          multiMatch: partialHits.length > 1,
          matchCount: partialHits.length,
          candidates: partialHits.slice(0, 6).map((h) => h.display),
        };
      }
    }
    return null;
  }

  function copyTextViaTextarea(text) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    ta.style.top = "0";
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    }
    document.body.removeChild(ta);
    return ok;
  }

  function dispatchPasteEvent(gridIndex, text) {
    try {
      const dt = new DataTransfer();
      dt.setData("text/plain", text);
      const evt = new ClipboardEvent("paste", {
        bubbles: true,
        cancelable: true,
        clipboardData: dt,
      });
      const instances = collectSpreadInstances();
      const target = document.activeElement && document.activeElement !== document.body
        ? document.activeElement
        : instances[gridIndex]?.host || document.body;
      target.dispatchEvent(evt);
      return true;
    } catch {
      return false;
    }
  }

  function readVoucherSummary() {
    const pick = (sels) => {
      for (const s of sels) {
        const el = document.querySelector(s);
        if (el) return String(el.value ?? el.textContent ?? "").trim();
      }
      return "";
    };
    return {
      slipNo: pick(["#txtSlipMstID_txt", "input[name='txtSlipMstID_txt']"]),
      drAmt: pick(["#fltDrAmt_flt"]),
      crAmt: pick(["#fltCrAmt_flt"]),
      balance: pick(["#fltBalance_flt"]),
    };
  }

  window.__IMT_SPREAD__ = {
    describeInstances,
    getCellRectInFrame,
    getRowHeaderRectInFrame,
    findFilledRowRange,
    readRows,
    readInternalCodes,
    readIdentity,
    readVoucherSummary,
    findAccountingDateRect,
    findCodeHelpModal,
    findCodeHelpTarget,
    copyTextViaTextarea,
    dispatchPasteEvent,
  };
  return true;
})();
