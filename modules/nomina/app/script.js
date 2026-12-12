"use strict";
/* =====================================================================
   KIT UI DEL ERP — copia este archivo en el script.js de tu modulo.
   Componentes: api+carga, toast, sheets con arrastre, dialogos
   (confirmar/prompt), calendario, tab-bar dinamico y helpers de fecha.
   La sesion es la del nucleo ERP (misma cookie en este origen).
   ===================================================================== */
const $ = (s, r) => (r || document).querySelector(s);
const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const API = "/api/modules/nomina";

/* ---------- fechas ---------- */
function todayISO() { const d = new Date(); return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); }
function parseISO(iso) { const p = String(iso || "").split("-").map(Number); return p.length === 3 && p.every((n) => !isNaN(n)) ? new Date(p[0], p[1] - 1, p[2]) : null; }
function fmtDate(iso, withYear) {
  const d = parseISO(iso); if (!d) return iso || "";
  const opts = {weekday: "short", day: "numeric", month: "short"};
  if (withYear) opts.year = "numeric";
  return d.toLocaleDateString("es", opts);
}

/* ---------- indicadores de carga ----------
   - Barra superior indeterminada en cada llamada a la API.
   - Overlay con spinner si la llamada tarda mas de 350 ms. */
let _apiInFlight = 0, _loaderTimer = null;
function loadingStart() {
  _apiInFlight++;
  const bar = $("#loadingBar"); if (bar) bar.classList.remove("hidden");
  clearTimeout(_loaderTimer);
  _loaderTimer = setTimeout(() => { const p = $("#pageLoader"); if (p) p.classList.remove("hidden"); }, 350);
}
function loadingEnd() {
  _apiInFlight = Math.max(0, _apiInFlight - 1);
  if (_apiInFlight > 0) return;
  clearTimeout(_loaderTimer);
  const bar = $("#loadingBar"); if (bar) bar.classList.add("hidden");
  const p = $("#pageLoader"); if (p) p.classList.add("hidden");
}

/* ---------- api (con indicadores) ---------- */
async function api(path, opts) {
  opts = opts || {};
  loadingStart();
  try {
    const res = await fetch(path, {
      method: opts.method || "GET",
      headers: opts.body !== undefined ? {"Content-Type": "application/json"} : undefined,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      credentials: "same-origin",
    });
    let data = null;
    try { data = await res.json(); } catch (e) { /* sin cuerpo */ }
    if (!res.ok) { const err = new Error((data && data.error) || ("Error " + res.status)); err.status = res.status; err.data = data; throw err; }
    return data;
  } finally {
    loadingEnd();
  }
}

/* ---------- toast (con accion opcional estilo Deshacer) ----------
   toast("Guardado") | toast("Error", true) |
   toast("Gasto eliminado", {actionLabel:"Deshacer", onAction:fn, ms:6000}) */
function toast(msg, optsOrErr, onAction) {
  const isErr = optsOrErr === true;
  const opts = (optsOrErr && typeof optsOrErr === "object") ? optsOrErr : {};
  const action = opts.onAction || onAction || null;
  const t = $("#toast");
  t.innerHTML = '<span class="toast-msg">' + esc(msg) + "</span>" +
    (action ? '<button type="button" class="toast-undo">' + esc(opts.actionLabel || "Deshacer") + "</button>" : "") +
    (isErr ? "" : '<span class="toast-bar"></span>');
  t.className = "toast" + (isErr ? " err" : "");
  clearTimeout(toast._timer);
  const hide = () => t.classList.add("hidden");
  toast._timer = setTimeout(hide, opts.ms || 3200);
  if (action) {
    const btn = t.querySelector(".toast-undo");
    if (btn) btn.addEventListener("click", () => { clearTimeout(toast._timer); hide(); action(); });
  }
}
function showErr(id, err) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = err ? err.message : "";
  el.classList.toggle("hidden", !err);
}

/* ---------- sheets (modales inferiores con arrastre para cerrar) ----------
   Convencion HTML:
     <div class="sheet-backdrop hidden" id="miSheet">
       <div class="sheet"><div class="sheet-grip"></div><h3>Titulo</h3>…</div>
     </div>
   La manija es la agarradera y el titulo. */
function resetSheetTransform(backdrop) {
  const sheet = backdrop.querySelector(".sheet");
  if (!sheet) return;
  sheet.style.transition = ""; sheet.style.transform = "";
  sheet.classList.remove("dragging");
}
function openSheet(id) {
  const bd = document.getElementById(id);
  if (!bd) return;
  resetSheetTransform(bd);
  bd.classList.remove("hidden");
  const f = bd.querySelector("input:not([type=hidden]), select, textarea");
  if (f) setTimeout(() => { try { f.focus(); } catch (e) {} }, 60);
}
function closeSheet(id) {
  const bd = document.getElementById(id);
  if (!bd) return;
  resetSheetTransform(bd);
  bd.classList.add("hidden");
}
function setupSheetDrag() {
  document.querySelectorAll(".sheet-backdrop").forEach((backdrop) => {
    const sheet = backdrop.querySelector(".sheet");
    if (!sheet) return;
    let startY = 0, startT = 0, lastY = 0, dragging = false, pointerId = null;
    function endDrag(commit) {
      if (!dragging) return;
      dragging = false;
      sheet.classList.remove("dragging");
      const dy = lastY - startY;
      const velocity = dy / Math.max(1, performance.now() - startT); // px/ms
      if (commit && (dy > 100 || (dy > 45 && velocity > 0.45))) {
        sheet.style.transition = "transform .22s ease-in";
        sheet.style.transform = "translateY(105%)";
        setTimeout(() => { backdrop.classList.add("hidden"); resetSheetTransform(backdrop); }, 210);
      } else {
        sheet.style.transition = "transform .25s ease-out";
        sheet.style.transform = "translateY(0)";
        setTimeout(() => resetSheetTransform(backdrop), 260);
      }
    }
    sheet.querySelectorAll(".sheet-grip, h3").forEach((handle) => {
      handle.addEventListener("pointerdown", (e) => {
        if (e.button > 0 || dragging) return;
        dragging = true; pointerId = e.pointerId;
        startY = lastY = e.clientY; startT = performance.now();
        sheet.classList.add("dragging");
        sheet.style.transition = "none";
        try { handle.setPointerCapture(e.pointerId); } catch (err) { /* noop */ }
        e.preventDefault();
      });
      handle.addEventListener("pointermove", (e) => {
        if (!dragging || e.pointerId !== pointerId) return;
        lastY = e.clientY;
        const dy = lastY - startY;
        sheet.style.transform = "translateY(" + (dy < 0 ? dy * 0.3 : dy) + "px)";
      });
      handle.addEventListener("pointerup", (e) => { if (e.pointerId === pointerId) endDrag(true); });
      handle.addEventListener("pointercancel", (e) => { if (e.pointerId === pointerId) endDrag(false); });
    });
  });
}

/* ---------- dialogos centrados (confirmar / prompt) ----------
   Requieren <div id="dialogRoot"></div> en tu HTML.
   const ok = await confirmDialog({title:"Eliminar", message:"…", danger:true});
   const txt = await promptDialog({title:"Clave", label:"Nueva clave", password:true}); */
function _dialog(html, onMount) {
  const root = $("#dialogRoot");
  if (!root) return Promise.resolve(null);
  return new Promise((resolve) => {
    root.innerHTML = '<div class="dialog-backdrop"><div class="dialog" role="dialog" aria-modal="true">' + html + "</div></div>";
    const bd = root.firstElementChild;
    const close = (v) => { root.innerHTML = ""; document.removeEventListener("keydown", onKey); resolve(v); };
    const onKey = (e) => { if (e.key === "Escape") close(null); };
    document.addEventListener("keydown", onKey);
    bd.addEventListener("click", (e) => { if (e.target === bd) close(null); });
    root._close = close;
    if (onMount) onMount(root.querySelector(".dialog"), close);
  });
}
function confirmDialog(opts) {
  opts = opts || {};
  return _dialog(
    "<h3>" + esc(opts.title || "Confirmar") + "</h3>" +
    (opts.message ? '<p class="dialog-msg">' + esc(opts.message) + "</p>" : "") +
    '<div class="dialog-actions">' +
    '<button type="button" class="btn-ghost" data-dlg="cancel">' + esc(opts.cancelText || "Cancelar") + "</button>" +
    '<button type="button" class="' + (opts.danger ? "btn-danger" : "btn-primary") + '" data-dlg="ok">' + esc(opts.confirmText || "Aceptar") + "</button></div>",
    (dlg, close) => {
      dlg.querySelector('[data-dlg="ok"]').addEventListener("click", () => close(true));
      dlg.querySelector('[data-dlg="cancel"]').addEventListener("click", () => close(false));
    });
}
function promptDialog(opts) {
  opts = opts || {};
  return _dialog(
    "<h3>" + esc(opts.title || "Escribir") + "</h3>" +
    "<form><label>" + esc(opts.label || "Texto") +
    '<input data-dlg-input type="' + (opts.password ? "password" : "text") + '" value="' + esc(opts.value || "") + '" placeholder="' + esc(opts.placeholder || "") + '" ' + (opts.required ? "required" : "") + "></label>" +
    '<p class="form-err hidden" data-dlg-err></p>' +
    '<div class="dialog-actions">' +
    '<button type="button" class="btn-ghost" data-dlg="cancel">' + esc(opts.cancelText || "Cancelar") + "</button>" +
    '<button type="submit" class="btn-primary">' + esc(opts.confirmText || "Guardar") + "</button></div></form>",
    (dlg, close) => {
      const input = dlg.querySelector("[data-dlg-input]");
      dlg.querySelector('[data-dlg="cancel"]').addEventListener("click", () => close(null));
      dlg.querySelector("form").addEventListener("submit", (e) => {
        e.preventDefault();
        const v = input.value.trim();
        if (opts.required && !v) { const er = dlg.querySelector("[data-dlg-err]"); er.textContent = "Este campo es obligatorio."; er.classList.remove("hidden"); return; }
        close(v === "" ? null : v);
      });
      setTimeout(() => { try { input.select(); } catch (e) { input.focus(); } }, 60);
    });
}

/* ---------- accion destructiva con Deshacer (global) ----------
   Flujo: confirmar -> optimista (fuera de la UI) -> toast Deshacer 6 s ->
   al vencer se ejecuta `execute`. Si toca Deshacer se cancela y corre
   `restore`. Patron para TODO borrado del sistema (gasto, reporte, pago,
   usuario, modulo...): el toast es unico, asi que hay un Deshacer activo
   a la vez. */
async function undoableDelete(opts) {
  opts = opts || {};
  const ok = await confirmDialog({
    title: opts.title || "Eliminar",
    message: opts.message || "Esta acción se puede deshacer durante unos segundos.",
    confirmText: opts.confirmText || "Eliminar",
    cancelText: opts.cancelText || "Cancelar",
    danger: true,
  });
  if (!ok) return false;
  let cancelled = false;
  if (opts.optimistic) opts.optimistic();
  toast(opts.doneText || "Eliminado", {
    actionLabel: opts.undoLabel || "Deshacer", ms: opts.undoWindowMs || 6000,
    onAction: () => { cancelled = true; if (opts.restore) opts.restore(); },
  });
  await new Promise((r) => setTimeout(r, opts.undoWindowMs || 6000));
  if (cancelled) return false;
  try {
    if (opts.execute) await opts.execute();
    if (opts.onDone) opts.onDone();
    return true;
  } catch (e) {
    if (opts.restore) opts.restore();
    toast(e.message, true);
    return false;
  }
}

/* ---------- calendario reutilizable ----------
   Uso: attachCalendars() enlaza todo input[data-calendar] (click abre el
   calendario anclado; el valor queda en ISO yyyy-mm-dd y se dispara
   "change"). O directo: openCalendar(anchorEl, {value, min, max, onPick}).
   Requiere <div id="calendarRoot"></div>. */
const CAL_DOW = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"];
function openCalendar(anchor, opts) {
  opts = opts || {};
  closeCalendar();
  const root = $("#calendarRoot");
  if (!root || !anchor) return;
  const today = todayISO();
  let cursor = parseISO(opts.value) || parseISO(today);
  let selected = opts.value || "";
  function render() {
    const y = cursor.getFullYear(), mo = cursor.getMonth();
    const first = new Date(y, mo, 1);
    const offset = (first.getDay() + 6) % 7; // lunes primero
    const days = new Date(y, mo + 1, 0).getDate();
    const title = first.toLocaleDateString("es", {month: "long", year: "numeric"});
    let cells = CAL_DOW.map((d) => '<span class="cal-dow">' + d + "</span>").join("");
    for (let i = 0; i < offset; i++) cells += '<button type="button" class="cal-day empty" disabled></button>';
    for (let day = 1; day <= days; day++) {
      const iso = y + "-" + String(mo + 1).padStart(2, "0") + "-" + String(day).padStart(2, "0");
      const dis = (opts.min && iso < opts.min) || (opts.max && iso > opts.max);
      cells += '<button type="button" class="cal-day' + (iso === today ? " today" : "") + (iso === selected ? " selected" : "") + '" data-day="' + iso + '"' + (dis ? " disabled" : "") + ">" + day + "</button>";
    }
    root.innerHTML = '<div class="cal-pop" role="dialog" aria-label="Calendario">' +
      '<div class="cal-head"><button type="button" class="cal-nav" data-cal="prev" aria-label="Mes anterior">‹</button>' +
      '<span class="cal-title">' + esc(title) + "</span>" +
      '<button type="button" class="cal-nav" data-cal="next" aria-label="Mes siguiente">›</button></div>' +
      '<div class="cal-grid">' + cells + "</div>" +
      '<div class="cal-foot"><button type="button" class="btn-ghost btn-sm" data-cal="today">Hoy</button>' +
      '<button type="button" class="btn-ghost btn-sm" data-cal="cancel">Cerrar</button></div></div>';
    const pop = root.firstElementChild;
    const r = anchor.getBoundingClientRect();
    const w = Math.min(320, window.innerWidth * 0.94);
    let left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8));
    let top = r.bottom + 6;
    if (top + pop.offsetHeight > window.innerHeight - 8) top = Math.max(8, r.top - pop.offsetHeight - 6);
    pop.style.left = left + "px"; pop.style.top = top + "px";
    pop.querySelectorAll("[data-day]").forEach((b) => b.addEventListener("click", () => { closeCalendar(); if (opts.onPick) opts.onPick(b.dataset.day); }));
    pop.querySelector('[data-cal="prev"]').addEventListener("click", () => { cursor = new Date(y, mo - 1, 1); render(); });
    pop.querySelector('[data-cal="next"]').addEventListener("click", () => { cursor = new Date(y, mo + 1, 1); render(); });
    pop.querySelector('[data-cal="today"]').addEventListener("click", () => { closeCalendar(); if (opts.onPick) opts.onPick(today); });
    pop.querySelector('[data-cal="cancel"]').addEventListener("click", closeCalendar);
  }
  render();
  openCalendar._outside = (e) => { if (!root.contains(e.target) && e.target !== anchor) closeCalendar(); };
  setTimeout(() => document.addEventListener("pointerdown", openCalendar._outside, true), 0);
}
function closeCalendar() {
  const root = $("#calendarRoot");
  if (root) root.innerHTML = "";
  if (openCalendar._outside) { document.removeEventListener("pointerdown", openCalendar._outside, true); openCalendar._outside = null; }
}
function attachCalendars(rootEl) {
  (rootEl || document).querySelectorAll("input[data-calendar]").forEach((input) => {
    input.addEventListener("click", () => {
      openCalendar(input, {
        value: input.value, min: input.dataset.min || "", max: input.dataset.max || "",
        onPick: (iso) => { input.value = iso; input.dispatchEvent(new Event("change", {bubbles: true})); },
      });
    });
  });
}

/* ---------- tab-bar dinamico del modulo ----------
   Declaras MODULE_TABS = [{id,label,icon,go?}...]; las secciones llevan
   data-tab-panel="<id>" y el control de escritorio, botones
   [data-tab-seg="<id>"]. En movil manda el tab-bar inferior; en
   escritorio, el segmentado. Ambos comparten setActiveTab(). */
let activeTabId = null, moduleTabsCfg = [], tabsOnTab = null;
function renderModuleTabbar() {
  const bar = $("#moduleTabbar");
  if (!bar) return;
  bar.classList.toggle("hidden", !moduleTabsCfg.length);
  bar.innerHTML = moduleTabsCfg.map((t) =>
    '<button type="button" class="nav-btn' + (t.id === activeTabId ? " active" : "") + '" data-mtab="' + esc(t.id) + '">' +
    '<span class="nav-ico">' + t.icon + "</span><span>" + esc(t.label) + "</span></button>").join("");
}
function setActiveTab(id) {
  activeTabId = id;
  $$("[data-tab-panel]").forEach((p) => p.classList.toggle("hidden", p.dataset.tabPanel !== id));
  $$("[data-tab-seg]").forEach((b) => b.classList.toggle("active", b.dataset.tabSeg === id));
  renderModuleTabbar();
  if (tabsOnTab) tabsOnTab(id);
}
function initModuleTabs(cfg) {
  moduleTabsCfg = cfg.tabs; tabsOnTab = cfg.onTab || null;
  $("#moduleTabbar").addEventListener("click", (e) => {
    const b = e.target.closest("[data-mtab]");
    if (!b) return;
    const t = moduleTabsCfg.find((x) => x.id === b.dataset.mtab);
    if (t && t.go) t.go(); else setActiveTab(b.dataset.mtab);
  });
  $$("[data-tab-seg]").forEach((b) => b.addEventListener("click", () => setActiveTab(b.dataset.tabSeg)));
  setActiveTab(cfg.tabs[0].id);
}


/* ================= NOMINA (modulo independiente) ================= */
let me = null, currency = "RD$";
let employeesCache = [], periodsCache = [], periodDetail = null, holidaysCache = [];
let editingEmployee = null, entryEmpId = null, detailOpen = false;
const pendingEmployees = new Set(), pendingPeriods = new Set(), pendingEntries = new Set(), pendingDeductions = new Set();
const MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
function fmtC(cents) { return currency + " " + (Number(cents || 0) / 100).toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2}); }
function fmtMoney(cents) { return fmtC(cents); }
function dmy(iso) { if (!iso) return ""; const p = String(iso).slice(0, 10).split("-"); return p.length === 3 ? p[2] + "/" + p[1] + "/" + p[0] : String(iso); }
function periodLabel(p) { return (p.half === 1 ? "1ra quincena" : "2da quincena") + " · " + MESES[p.month - 1] + " " + p.year; }
function periodRange(p) {
  const last = new Date(p.year, p.month, 0).getDate();
  const pad = (n) => String(n).padStart(2, "0");
  return p.half === 1 ? {from: p.year + "-" + pad(p.month) + "-01", to: p.year + "-" + pad(p.month) + "-15"}
                       : {from: p.year + "-" + pad(p.month) + "-16", to: p.year + "-" + pad(p.month) + "-" + pad(last)};
}
function isSunday(iso) { const p = String(iso || "").split("-"); if (p.length !== 3) return false; return new Date(+p[0], +p[1] - 1, +p[2]).getDay() === 0; }
function isDouble(iso) { return isSunday(iso) || holidaysCache.some((h) => h.fecha === iso); }
function download(url) {
  const a = document.createElement("a");
  a.href = url; a.download = ""; document.body.appendChild(a); a.click(); a.remove();
}

/* ---------- ajustes y feriados ---------- */
async function loadSettingsIntoNomina() {
  try {
    const r = await api(API + "/settings");
    const p = r.pay || {};
    if ($("#payDias")) $("#payDias").value = (p.dias_mes == null ? "" : p.dias_mes);
    if ($("#payHoras")) $("#payHoras").value = (p.horas_jornada == null ? "" : p.horas_jornada);
    if ($("#payRecExtra")) $("#payRecExtra").value = (p.rec_extra == null ? "" : p.rec_extra);
    if ($("#payRec100")) $("#payRec100").value = (p.rec_100 == null ? "" : p.rec_100);
    if ($("#payRecNoct")) $("#payRecNoct").value = (p.rec_noct == null ? "" : p.rec_noct);
  } catch (e) {}
}
$("#btnSavePaySettings").addEventListener("click", async () => {
  try {
    await api(API + "/settings", {method: "POST", body: {
      dias_mes: $("#payDias").value, horas_jornada: $("#payHoras").value,
      rec_extra: $("#payRecExtra").value, rec_100: $("#payRec100").value, rec_noct: $("#payRecNoct").value}});
    toast("Tasas guardadas."); if (periodDetail) openPeriod(periodDetail.id, true);
  } catch (e) { toast(e.message, true); }
});
async function loadHolidays() {
  try {
    const r = await api(API + "/holidays");
    holidaysCache = r.holidays;
    $("#holidayList").innerHTML = r.holidays.length ? r.holidays.map((h) =>
      '<div class="user-row"><div class="user-main"><div class="user-name">' + esc(h.nombre || "Feriado") + '</div><div class="user-meta">' + esc(dmy(h.fecha)) + "</div></div>" +
      '<button type="button" class="btn-mini danger" data-holdel="' + esc(h.id) + '">Quitar</button></div>').join("")
      : '<p class="hint">Sin feriados registrados (los domingos ya se pagan al 100%).</p>';
    $$("#holidayList [data-holdel]").forEach((b) => b.addEventListener("click", async () => {
      const row = b.closest(".user-row");
      await undoableDelete({
        title: "Quitar feriado", message: "Ese día dejará de pagarse al 100%.", confirmText: "Quitar", doneText: "Feriado quitado",
        optimistic: () => { if (row) row.remove(); },
        restore: () => loadHolidays(),
        execute: async () => { await api(API + "/holidays/" + b.dataset.holdel, {method: "DELETE"}); },
        onDone: () => loadHolidays(),
      });
    }));
  } catch (e) { toast(e.message, true); }
}
$("#btnAddHoliday").addEventListener("click", async () => {
  if (!$("#holFecha").value) return toast("Elige la fecha del feriado.", true);
  try {
    await api(API + "/holidays", {method: "POST", body: {fecha: $("#holFecha").value, nombre: $("#holNombre").value.trim()}});
    $("#holFecha").value = ""; $("#holNombre").value = ""; loadHolidays(); toast("Feriado agregado.");
  } catch (e) { toast(e.message, true); }
});

/* ---------- quincenas ---------- */
function renderPeriodsList(list) {
  const pend = list.filter((p) => !p.pagada), pag = list.filter((p) => p.pagada);
  const activeEmps = employeesCache.filter((e) => e.estado === "activo").length;
  $("#nomSummary").innerHTML =
    '<div class="sum-card"><span class="sum-label">Pendientes</span><span class="sum-amount">' + pend.length + '</span><span class="sum-sub">quincenas abiertas</span></div>' +
    '<div class="sum-card ok"><span class="sum-label">Pagadas</span><span class="sum-amount">' + pag.length + "</span></div>" +
    '<div class="sum-card"><span class="sum-label">Empleados</span><span class="sum-amount">' + activeEmps + '</span><span class="sum-sub">activos</span></div>' +
    '<div class="sum-card"><span class="sum-label">Total pendientes</span><span class="sum-amount">' + esc(fmtC(pend.reduce((s, p) => s + (p.total_cents || 0), 0))) + "</span></div>";
  $("#periodList").innerHTML = list.map((p) =>
    '<article class="report-card"><div class="rc-top"><div><div class="report-title">' + esc(periodLabel(p)) + '</div><div class="report-period">' +
    (p.employees == null ? "" : p.employees) + (p.pagada ? " · pagada el " + esc(dmy(p.fecha_pago)) : " · pendiente") + "</div></div>" +
    '<span class="badge ' + (p.pagada ? "badge-paid" : "badge-submitted") + '">' + (p.pagada ? "Pagada ✓" : "Pendiente") + "</span></div>" +
    '<div class="report-total">' + esc(fmtC(p.total_cents || 0)) + "</div>" +
    '<div class="report-actions"><button type="button" class="btn-primary btn-sm" data-open-period="' + p.id + '">Ver detalle</button></div></article>'
  ).join("");
  $("#periodEmpty").classList.toggle("hidden", list.length > 0);
  $$("#periodList [data-open-period]").forEach((el) => el.addEventListener("click", () => openPeriod(el.dataset.openPeriod)));
}
async function loadPeriods() {
  try {
    const r = await api(API + "/periods");
    periodsCache = r.periods.filter((p) => !pendingPeriods.has(p.id));
    renderPeriodsList(periodsCache);
  } catch (e) { toast(e.message, true); }
}
function openPeriodSheet() {
  const d = new Date();
  $("#perYear").value = d.getFullYear();
  $("#perMonth").innerHTML = MESES.map((m, i) => '<option value="' + (i + 1) + '"' + (i === d.getMonth() ? " selected" : "") + ">" + m + "</option>").join("");
  $("#perHalf").value = d.getDate() <= 15 ? "1" : "2";
  showErr("perErr", null); openSheet("periodSheet");
}
$("#btnNewPeriod").addEventListener("click", openPeriodSheet);
$("#btnCancelPeriod").addEventListener("click", () => closeSheet("periodSheet"));
$("#periodForm").addEventListener("submit", async (e) => {
  e.preventDefault(); showErr("perErr", null);
  try {
    const r = await api(API + "/periods", {method: "POST", body: {year: +$("#perYear").value, month: +$("#perMonth").value, half: +$("#perHalf").value}});
    closeSheet("periodSheet"); toast("Quincena creada."); loadPeriods(); openPeriod(r.period.id);
  } catch (err) { showErr("perErr", err); }
});
function showDetailView() {
  detailOpen = true;
  $("#view-nomina").classList.add("hidden");
  $("#view-nomina-period").classList.remove("hidden");
  renderModuleTabbar(); updateFab();
  window.scrollTo({top: 0});
}
function showListView() {
  detailOpen = false;
  $("#view-nomina-period").classList.add("hidden");
  $("#view-nomina").classList.remove("hidden");
  renderModuleTabbar(); updateFab();
}
async function openPeriod(id, keep) {
  try {
    const r = await api(API + "/periods/" + id);
    periodDetail = r.period;
    r.entries = (r.entries || []).filter((en) => !pendingEntries.has(en.id));
    r.deductions = (r.deductions || []).filter((dd) => !pendingDeductions.has(dd.id));
    if (!keep) showDetailView();
    const p = r.period, locked = p.pagada;
    const totExtraH = r.lines.reduce((s, l) => s + l.horas.e35 + l.horas.e100, 0);
    const rg = periodRange(p);
    $("#periodDetail").innerHTML =
      '<article class="report-card"><div class="rc-top"><div><div class="report-title">' + esc(periodLabel(p)) + (locked ? " ✓" : "") + '</div><div class="report-period">' +
      (locked ? "Pagada el " + esc(dmy(p.fecha_pago)) + " · solo lectura" : "Pendiente · rango " + esc(dmy(rg.from)) + " – " + esc(dmy(rg.to))) + "</div></div>" +
      '<span class="badge ' + (locked ? "badge-paid" : "badge-submitted") + '">' + (locked ? "Pagada" : "Pendiente") + "</span></div>" +
      '<div class="report-total">' + esc(fmtC(p.total_cents || 0)) + '</div><div class="report-sub">' + r.lines.length + " empleado(s) · horas extra/100%: " + totExtraH.toFixed(2) + "h</div></article>" +
      '<div class="detail-actions">' +
      (!locked ? '<button type="button" class="btn-primary" id="btnMarkPaid">Marcar pagada</button><button type="button" class="btn-ghost" id="btnAddDed">＋ Descuento manual</button>' :
                  '<button type="button" class="btn-ghost" id="btnReopen">Reabrir quincena</button>') +
      '<button type="button" class="btn-ghost" id="btnPeriodCsv">⬇ CSV</button>' +
      '<button type="button" class="btn-ghost" id="btnPeriodBhd">⬇ Nómina BHD (TXT)</button>' +
      (!locked ? '<button type="button" class="btn-danger-ghost" id="btnDeletePeriod">Eliminar</button>' : "") +
      "</div>" +
      '<div class="table-wrap"><table class="data"><thead><tr><th>Empleado</th><th class="num">Sueldo fijo</th><th class="num">H. extra</th><th class="num">H. 100%</th><th class="num">Noct.</th><th class="num">Aus.</th><th class="num">Desc.</th><th class="num">Total</th>' + (!locked ? "<th></th>" : "") + "</tr></thead><tbody>" +
      (r.lines.length ? r.lines.map((l) => {
        const emp = l.empleado;
        const cell = (h, m) => h ? esc(h.toFixed(2)) + "h · " + esc(fmtC(m)) : "—";
        return '<tr><td data-label="Empleado"><strong>' + esc(emp.nombre) + (emp.puesto ? '</strong><br><span class="user-meta">' + esc(emp.puesto) + "</span>" : "</strong>") + "</td>" +
          '<td class="num" data-label="Sueldo fijo">' + esc(fmtC(l.fijo_cents)) + "</td>" +
          '<td class="num" data-label="H. extra">' + cell(l.horas.e35, l.m_extra_cents) + "</td>" +
          '<td class="num" data-label="H. 100%">' + cell(l.horas.e100, l.m100_cents) + "</td>" +
          '<td class="num" data-label="Noct.">' + cell(l.horas.noct, l.m_noct_cents) + "</td>" +
          '<td class="num" data-label="Aus.">' + (l.horas.aus ? esc(l.horas.aus.toFixed(2)) + "h · " + esc(fmtC(l.m_aus_cents)) : "—") + "</td>" +
          '<td class="num" data-label="Desc.">' + (l.otros_desc_cents ? esc(fmtC(l.otros_desc_cents)) : "—") + "</td>" +
          '<td class="num total-cell" data-label="Total">' + esc(fmtC(l.total_cents)) + "</td>" +
          (!locked ? '<td class="row-actions"><button type="button" class="btn-mini" data-hours="' + emp.id + '">Horas</button></td>' : "") + "</tr>";
      }).join("") : '<tr><td data-label="">Sin empleados activos. Agrégalos en la pestaña Empleados.</td></tr>') +
      "</tbody></table></div>" +
      "<h3>Registros de horas</h3>" +
      (r.entries.length ? '<div class="payment-list">' + r.entries.map((en) => {
        const emp = r.lines.find((l) => l.empleado.id === en.empleado_id);
        const parts = [];
        if (en.extra35) parts.push(en.extra35 + "h extra");
        if (en.extra100) parts.push(en.extra100 + "h al 100%");
        if (en.noct) parts.push(en.noct + "h noct.");
        if (en.aus_horas) parts.push(en.aus_horas + "h aus." + (en.aus_pagadas ? " (pagadas)" : ""));
        return '<div class="payment-item"><span class="payment-main"><strong>' + esc(dmy(en.fecha)) + "</strong> · " + esc(emp ? emp.empleado.nombre : en.empleado_id) +
          (isDouble(en.fecha) ? ' <span class="badge badge-submitted">100%</span>' : "") + "<br>" + esc(parts.join(" · ") || "sin horas") + (en.nota ? " · " + esc(en.nota) : "") + "</span>" +
          (locked ? "" : '<button type="button" class="btn-mini" data-enedit="' + en.id + '">Editar</button><button type="button" class="remove-btn" data-endel="' + en.id + '" aria-label="Quitar registro">✕</button>') + "</div>";
      }).join("") + "</div>" : '<p class="hint">Sin registros todavía. Toca «Horas» en un empleado para registrar horas extra, nocturnas o ausencias.</p>') +
      (r.deductions.length ? "<h3>Descuentos manuales</h3>" + '<div class="payment-list">' + r.deductions.map((dd) => {
          const emp = r.lines.find((l) => l.empleado.id === dd.empleado_id);
          return '<div class="payment-item"><span class="payment-main"><strong>' + esc(fmtC(dd.monto_cents)) + "</strong> · " + esc(emp ? emp.empleado.nombre : "") + (dd.nota ? " · " + esc(dd.nota) : "") + "</span>" +
            (locked ? "" : '<button type="button" class="remove-btn" data-deddel="' + dd.id + '" aria-label="Quitar descuento">✕</button>') + "</div>";
        }).join("") + "</div>" : "");
    const on = (sel, fn) => { const el = $(sel); if (el) el.addEventListener("click", fn); };
    on("#btnMarkPaid", async () => {
      if (!(await confirmDialog({title: "Marcar pagada", message: "¿Cerrar y marcar pagada la quincena? Quedará en solo lectura (puedes reabrirla).", confirmText: "Marcar pagada"}))) return;
      try { await api(API + "/periods/" + p.id, {method: "PATCH", body: {pagada: true, fecha_pago: todayISO()}}); toast("Quincena pagada."); openPeriod(p.id, true); loadPeriods(); }
      catch (e) { toast(e.message, true); }
    });
    on("#btnReopen", async () => {
      try { await api(API + "/periods/" + p.id, {method: "PATCH", body: {pagada: false}}); toast("Quincena reabierta."); openPeriod(p.id, true); loadPeriods(); }
      catch (e) { toast(e.message, true); }
    });
    on("#btnAddDed", () => {
      $("#dedEmp").innerHTML = r.lines.map((l) => '<option value="' + l.empleado.id + '">' + esc(l.empleado.nombre) + "</option>").join("");
      $("#dedMonto").value = ""; $("#dedNota").value = ""; showErr("dedErr", null); openSheet("dedSheet");
    });
    on("#btnPeriodCsv", () => download(API + "/periods/" + p.id + "/csv"));
    on("#btnPeriodBhd", () => download(API + "/periods/" + p.id + "/bhd"));
    on("#btnDeletePeriod", async () => {
      await undoableDelete({
        title: "Eliminar quincena", message: "Se eliminará la quincena y todos sus registros.", confirmText: "Eliminar", doneText: "Quincena eliminada",
        optimistic: () => {
          pendingPeriods.add(p.id);
          periodsCache = periodsCache.filter((x) => x.id !== p.id);
          showListView(); setActiveTab("quincenas");
          renderPeriodsList(periodsCache);
        },
        restore: () => { pendingPeriods.delete(p.id); loadPeriods(); },
        execute: async () => { await api(API + "/periods/" + p.id, {method: "DELETE"}); },
        onDone: () => { pendingPeriods.delete(p.id); loadPeriods(); },
      });
    });
    $$("#periodDetail [data-hours]").forEach((b) => b.addEventListener("click", () => openEntrySheet(b.dataset.hours)));
    $$("#periodDetail [data-enedit]").forEach((b) => b.addEventListener("click", () => {
      const en = r.entries.find((x) => x.id === b.dataset.enedit);
      if (en) openEntrySheet(en.empleado_id, en);
    }));
    $$("#periodDetail [data-endel]").forEach((b) => b.addEventListener("click", async () => {
      const enId = b.dataset.endel;
      await undoableDelete({
        title: "Quitar registro", message: "Se quitará este registro de horas de la quincena.", confirmText: "Quitar", doneText: "Registro quitado",
        optimistic: () => { pendingEntries.add(enId); const row = b.closest(".payment-item"); if (row) row.remove(); },
        restore: () => { pendingEntries.delete(enId); openPeriod(p.id, true); },
        execute: async () => { await api(API + "/entries/" + enId, {method: "DELETE"}); },
        onDone: () => { pendingEntries.delete(enId); openPeriod(p.id, true); loadPeriods(); },
      });
    }));
    $$("#periodDetail [data-deddel]").forEach((b) => b.addEventListener("click", async () => {
      const ddId = b.dataset.deddel;
      await undoableDelete({
        title: "Quitar descuento", message: "Se quitará este descuento de la quincena.", confirmText: "Quitar", doneText: "Descuento quitado",
        optimistic: () => { pendingDeductions.add(ddId); const row = b.closest(".payment-item"); if (row) row.remove(); },
        restore: () => { pendingDeductions.delete(ddId); openPeriod(p.id, true); },
        execute: async () => { await api(API + "/deductions/" + ddId, {method: "DELETE"}); },
        onDone: () => { pendingDeductions.delete(ddId); openPeriod(p.id, true); loadPeriods(); },
      });
    }));
  } catch (e) { toast(e.message, true); }
}
$("#btnBackPeriods").addEventListener("click", () => { showListView(); setActiveTab("quincenas"); loadPeriods(); });
function openEntrySheet(empId, existing) {
  entryEmpId = empId;
  const emp = employeesCache.find((e) => e.id === empId);
  $("#entryTitle").textContent = "Horas — " + (emp ? emp.nombre : "");
  const rg = periodDetail ? periodRange(periodDetail) : {from: todayISO(), to: todayISO()};
  $("#enFecha").value = existing ? existing.fecha : rg.from;
  $("#enE35").value = existing ? existing.extra35 : "";
  $("#enE100").value = existing ? existing.extra100 : "";
  $("#enNoct").value = existing ? existing.noct : "";
  $("#enAus").value = existing ? existing.aus_horas : "";
  $("#enAusPag").checked = existing ? !!existing.aus_pagadas : false;
  $("#enNota").value = existing ? existing.nota : "";
  const updHint = () => {
    const f = $("#enFecha").value;
    $("#enDoubleHint").textContent = f && isDouble(f) ? "☀ Día al 100% (domingo/feriado): toda hora trabajada se paga al 100%." : "";
  };
  $("#enFecha").onchange = updHint; updHint();
  showErr("enErr", null);
  openSheet("entrySheet");
}
$("#btnCancelEntry").addEventListener("click", () => closeSheet("entrySheet"));
$("#entryForm").addEventListener("submit", async (e) => {
  e.preventDefault(); showErr("enErr", null);
  try {
    await api(API + "/periods/" + periodDetail.id + "/entries", {method: "POST", body: {
      empleado_id: entryEmpId, fecha: $("#enFecha").value,
      extra35: parseFloat($("#enE35").value) || 0, extra100: parseFloat($("#enE100").value) || 0,
      noct: parseFloat($("#enNoct").value) || 0, aus_horas: parseFloat($("#enAus").value) || 0,
      aus_pagadas: $("#enAusPag").checked, nota: $("#enNota").value.trim()}});
    closeSheet("entrySheet"); toast("Horas guardadas."); openPeriod(periodDetail.id, true);
  } catch (err) { showErr("enErr", err); }
});
$("#btnCancelDed").addEventListener("click", () => closeSheet("dedSheet"));
$("#dedForm").addEventListener("submit", async (e) => {
  e.preventDefault(); showErr("dedErr", null);
  try {
    await api(API + "/periods/" + periodDetail.id + "/deductions", {method: "POST", body: {empleado_id: $("#dedEmp").value, monto: parseFloat($("#dedMonto").value), nota: $("#dedNota").value.trim()}});
    closeSheet("dedSheet"); toast("Descuento agregado."); openPeriod(periodDetail.id, true);
  } catch (err) { showErr("dedErr", err); }
});

/* ---------- empleados ---------- */
function renderEmployeesList(list) {
  const box = $("#employeeList");
  box.innerHTML = list.map((e) => {
    const ini = (e.nombre || "?").split(/\s+/).slice(0, 2).map((w) => w.charAt(0)).join("").toUpperCase();
    return '<button type="button" class="expense-item" data-emp="' + e.id + '">' +
      '<span class="profile-avatar" style="width:48px;height:48px;font-size:1rem;flex:none;border-radius:50%;background:var(--brand);color:#fff;display:flex;align-items:center;justify-content:center;font-weight:800">' + esc(ini) + "</span>" +
      '<span class="expense-main"><span class="expense-desc">' + esc(e.nombre) + '</span><span class="expense-meta" style="display:block">' +
      esc([e.cedula ? "Céd. " + e.cedula : "", e.puesto, [e.banco, e.cuenta].filter(Boolean).join(" ")].filter(Boolean).join(" · ") || "Sin datos extra") + "</span></span>" +
      '<span class="expense-side"><span class="expense-amount">' + esc(fmtC(e.salario_cents)) + "/mes</span>" +
      (e.estado === "activo" ? '<span class="badge badge-paid">Activo</span>' : '<span class="badge badge-draft">Inactivo</span>') + "</span></button>";
  }).join("");
  $("#employeeEmpty").classList.toggle("hidden", list.length > 0);
  box.querySelectorAll("[data-emp]").forEach((el) => el.addEventListener("click", () => {
    const emp = list.find((x) => x.id === el.dataset.emp);
    if (emp) openEmployeeSheet(emp);
  }));
}
async function loadEmployees() {
  try {
    const q = ($("#empSearch").value || "").trim();
    const r = await api(API + "/employees" + (q ? "?q=" + encodeURIComponent(q) : ""));
    employeesCache = r.employees.filter((e) => !pendingEmployees.has(e.id));
    renderEmployeesList(employeesCache);
    loadPeriods();
  } catch (e) { toast(e.message, true); }
}
$("#empSearch").addEventListener("input", (e) => { clearTimeout(loadEmployees._t); loadEmployees._t = setTimeout(loadEmployees, 250); });
function openEmployeeSheet(emp) {
  editingEmployee = emp || null;
  $("#empSheetTitle").textContent = emp ? "Editar empleado" : "Nuevo empleado";
  $("#empNombre").value = emp ? emp.nombre : "";
  $("#empCedula").value = emp ? emp.cedula : "";
  $("#empTelefono").value = emp ? emp.telefono : "";
  $("#empPuesto").value = emp ? emp.puesto : "";
  $("#empSalario").value = emp ? (emp.salario_cents / 100).toFixed(2) : "";
  $("#empBanco").value = emp ? emp.banco : "";
  $("#empCuenta").value = emp ? emp.cuenta : "";
  $("#empIngreso").value = emp ? emp.fecha_ingreso : "";
  $("#empEstado").value = emp ? emp.estado : "activo";
  $("#btnDeleteEmployee").classList.toggle("hidden", !emp);
  showErr("empErr", null);
  openSheet("empSheet");
}
$("#btnNewEmployee").addEventListener("click", () => openEmployeeSheet());
$("#btnCancelEmp").addEventListener("click", () => closeSheet("empSheet"));
$("#btnDeleteEmployee").addEventListener("click", async () => {
  const emp = editingEmployee;
  if (!emp) return;
  await undoableDelete({
    title: "Eliminar empleado", message: "«" + emp.nombre + "» saldrá de la lista. Si tiene registros quedará inactivo.", confirmText: "Eliminar", doneText: "Empleado eliminado",
    optimistic: () => {
      pendingEmployees.add(emp.id);
      closeSheet("empSheet");
      employeesCache = employeesCache.filter((x) => x.id !== emp.id);
      renderEmployeesList(employeesCache);
    },
    restore: () => { pendingEmployees.delete(emp.id); loadEmployees(); },
    execute: async () => { await api(API + "/employees/" + emp.id, {method: "DELETE"}); },
    onDone: () => { pendingEmployees.delete(emp.id); loadEmployees(); loadPeriods(); },
  });
});
$("#empForm").addEventListener("submit", async (e) => {
  e.preventDefault(); showErr("empErr", null);
  const payload = {
    nombre: $("#empNombre").value.trim(), cedula: $("#empCedula").value.trim(), telefono: $("#empTelefono").value.trim(),
    puesto: $("#empPuesto").value.trim(), salario: parseFloat($("#empSalario").value),
    banco: $("#empBanco").value.trim(), cuenta: $("#empCuenta").value.trim(),
    fecha_ingreso: $("#empIngreso").value, estado: $("#empEstado").value,
  };
  try {
    if (editingEmployee) await api(API + "/employees/" + editingEmployee.id, {method: "PATCH", body: payload});
    else await api(API + "/employees", {method: "POST", body: payload});
    closeSheet("empSheet"); toast("Empleado guardado."); loadEmployees(); loadPeriods();
  } catch (err) { showErr("empErr", err); }
});

/* ---------- FAB + refresco (segun tab activo) ---------- */
function updateFab() {
  const fab = $("#fab");
  let label = "", action = null;
  if (!detailOpen) {
    if (activeTabId === "quincenas") { label = "Nueva quincena"; action = () => openPeriodSheet(); }
    else if (activeTabId === "empleados") { label = "Nuevo empleado"; action = () => openEmployeeSheet(); }
  }
  fab.classList.toggle("hidden", !action);
  if (action) fab.setAttribute("aria-label", label);
  fab.onclick = action;
}
$("#btnRefresh").addEventListener("click", () => {
  if (detailOpen && periodDetail) openPeriod(periodDetail.id, true);
  else if (activeTabId === "empleados") loadEmployees();
  else loadPeriods();
});

/* ---------- inicio del modulo ---------- */
(async function initModule() {
  try {
    const r = await api("/api/me");
    me = r.user; currency = r.currency || "RD$";
    $("#btnAvatar").textContent = ((me.name || me.username || "?").trim().charAt(0) || "?").toUpperCase();
  } catch (e) {
    location.href = "/"; return;
  }
  setupSheetDrag();
  document.addEventListener("click", (e) => { if (e.target.classList.contains("sheet-backdrop")) e.target.classList.add("hidden"); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { $$(".sheet-backdrop:not(.hidden)").forEach((b) => { resetSheetTransform(b); b.classList.add("hidden"); }); closeCalendar(); } });
  attachCalendars(document);
  loadHolidays().catch(() => {});
  initModuleTabs({
    tabs: [
      {id: "quincenas", label: "Quincenas", icon: "🗓️", go: () => { showListView(); setActiveTab("quincenas"); loadPeriods(); }},
      {id: "empleados", label: "Empleados", icon: "👥", go: () => { showListView(); setActiveTab("empleados"); }},
      {id: "ajustes", label: "Ajustes", icon: "⚙️", go: () => { showListView(); setActiveTab("ajustes"); }},
    ],
    onTab: (id) => {
      if (id === "empleados") loadEmployees();
      if (id === "ajustes") { loadHolidays(); loadSettingsIntoNomina(); }
      updateFab();
    },
  });
  try { await Promise.all([loadPeriods(), loadEmployees()]); }
  finally { const sk = $("#moduleSkeleton"); if (sk) sk.remove(); }
  const accion = new URLSearchParams(location.search).get("accion") || "";
  if (accion === "nueva-quincena") setTimeout(() => { showListView(); setActiveTab("quincenas"); openPeriodSheet(); }, 350);
  else if (accion === "nuevo-empleado") setTimeout(() => { showListView(); setActiveTab("empleados"); openEmployeeSheet(); }, 350);
  else if (accion === "quincenas") setTimeout(() => { showListView(); setActiveTab("quincenas"); }, 150);
})();
