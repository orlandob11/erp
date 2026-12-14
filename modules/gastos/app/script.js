"use strict";
/* Modulo Gastos (independiente): pagina propia en /modules/gastos/,
   API en /api/modules/gastos/*. Estilo visual heredado de la app Gastos. */
const $ = (s, r) => (r || document).querySelector(s);
const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));

let me = null, currency = "RD$", company = "", taxId = "";
let currentView = "inicio";
let gFilter = "unassigned", gSearch = "", selectMode = false, gTab = "gastos";
const selected = new Set();
/* Borrados dentro de su ventana de Deshacer: los refrescos los ocultan. */
const pendingExpenses = new Set(), pendingReports = new Set(), pendingPayments = new Set();
let expensesCache = [];
let editingExpense = null, expensePhotos = []; // {kind:'existing',filename,url,is_pdf} | {kind:'new',data,is_pdf}
let currentExpReport = null, editingExpReport = null;
let f606Detail = null, editingInvoice = null, f606Options = null;
let nomTab = "quincenas", employeesCache = [], periodDetail = null, holidaysCache = [];
let entryEmpId = null, editingEmployee = null;

const MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
function fmtC(cents) { return currency + " " + (Number(cents || 0) / 100).toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2}); }
function fmtN(n) { return (Number(n) || 0).toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2}); }
function todayISO() { const d = new Date(); return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); }
function monthStr() { return todayISO().slice(0, 7); }
function dmy(iso) { if (!iso) return ""; const p = String(iso).slice(0, 10).split("-"); return p.length === 3 ? p[2] + "/" + p[1] + "/" + p[0] : String(iso); }
function periodLabel(p) { return (p.half === 1 ? "1ra quincena" : "2da quincena") + " · " + MESES[p.month - 1] + " " + p.year; }
function f606Label(r) { const per = r.period || ""; return r.name && r.name !== per ? r.name : (per.length === 6 ? per.slice(0, 4) + "-" + per.slice(4) : per || "Sin periodo"); }
function daysAgo(iso) { if (!iso) return 0; return Math.max(0, Math.floor((Date.now() - new Date(String(iso).slice(0, 10) + "T12:00:00").getTime()) / 86400000)); }
function isSunday(iso) { const p = String(iso || "").split("-"); if (p.length !== 3) return false; return new Date(+p[0], +p[1] - 1, +p[2]).getDay() === 0; }
function isDouble(iso) { return isSunday(iso) || holidaysCache.some((h) => h.fecha === iso); }

/* Indicadores de carga: barra superior en cada llamada; overlay con
   spinner si tarda mas de 350 ms (mismo patron que modules/_template). */
let _apiInFlight = 0, _loaderTimer = null;
function loadingStart(quiet) {
  if (quiet) return;
  _apiInFlight++;
  const bar = $("#loadingBar"); if (bar) bar.classList.remove("hidden");
  clearTimeout(_loaderTimer);
  _loaderTimer = setTimeout(() => { const p = $("#pageLoader"); if (p) p.classList.remove("hidden"); }, 350);
}
function loadingEnd(quiet) {
  if (quiet) return;
  _apiInFlight = Math.max(0, _apiInFlight - 1);
  if (_apiInFlight > 0) return;
  clearTimeout(_loaderTimer);
  const bar = $("#loadingBar"); if (bar) bar.classList.add("hidden");
  const p = $("#pageLoader"); if (p) p.classList.add("hidden");
}
async function api(path, opts) {
  opts = opts || {};
  loadingStart(opts.quiet);
  try {
    const res = await fetch(path, {
      method: opts.method || "GET",
      headers: Object.assign({"X-ERP-Request": "1"}, opts.body !== undefined ? {"Content-Type": "application/json"} : {}),
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      credentials: "same-origin",
    });
    let data = null;
    try { data = await res.json(); } catch (e) { /* sin cuerpo */ }
    if (!res.ok) {
      const err = new Error((data && data.error) || ("Error " + res.status));
      err.status = res.status; err.data = data;
      if (res.status === 401 && me && path !== "/erp/api/me") location.href = "/erp/";
      throw err;
    }
    return data;
  } finally {
    loadingEnd(opts.quiet);
  }
}
function download(url) {
  const a = document.createElement("a");
  a.href = url; a.download = ""; document.body.appendChild(a); a.click(); a.remove();
}
/* Toast del kit (modules/_template): con accion opcional estilo Deshacer. */
/* Iconos planos (SVG, trazo) del kit: icon("nombre") -> <svg class="ico">… */
const ICONS = {
  chat: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
  sparkles: '<path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/><path d="M18.6 15.5l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z"/>',
  send: '<path d="M22 2 11 13"/><path d="M22 2 15 22l-4-9-9-4z"/>',
  bulb: '<path d="M9 18h6"/><path d="M10 22h4"/><path d="M12 2a7 7 0 0 0-4 12.7c.6.5 1 1.4 1 2.3h6c0-.9.4-1.8 1-2.3A7 7 0 0 0 12 2z"/>',
  trash: '<path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  "check-square": '<rect x="3" y="3" width="18" height="18" rx="3"/><path d="M8.5 12.5l2.5 2.5 4.5-5"/>',
  calendar: '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
  users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
  receipt: '<path d="M4 2v20l2-1 2 1 2-1 2 1 2-1 2 1 2-1 2 1V2l-2 1-2-1-2 1-2-1-2 1-2-1-2 1z"/><path d="M8 7h8M8 11h8M8 15h5"/>',
  file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 1 2-2V8z"/><path d="M14 2v6h6"/><path d="M16 13H8M16 17H8"/>',
  landmark: '<path d="M3 22h18"/><path d="M6 18v-7M10 18v-7M14 18v-7M18 18v-7"/><path d="M12 2 3 7h18z"/>',
  umbrella: '<path d="M12 2a8 8 0 0 1 8 8H4a8 8 0 0 1 8-8z"/><path d="M12 10v6a2 2 0 0 0 4 0"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.2 2.2M16.9 16.9l2.2 2.2M19.1 4.9l-2.2 2.2M7.1 16.9l-2.2 2.2"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M7 10l5 5 5-5M12 15V3"/>',
  upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M17 8l-5-5-5 5M12 3v12"/>',
  copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
  printer: '<path d="M6 9V2h12v7"/><path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/><rect x="6" y="14" width="12" height="8"/>',
  package: '<path d="M21 8 12 3 3 8v8l9 5 9-5z"/><path d="M3 8l9 5 9-5M12 13v8"/>',
  edit: '<path d="M17 3a2.8 2.8 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5z"/>',
  undo: '<path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-9-9 9 9 0 0 0-6 2.3L3 13"/>',
  banknote: '<rect x="2" y="6" width="20" height="12" rx="2"/><circle cx="12" cy="12" r="2.5"/><path d="M6 12h.01M18 12h.01"/>',
  camera: '<path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/>',
  refresh: '<path d="M21 12a9 9 0 1 1-9-9c2.5 0 4.8 1 6.4 2.6L21 8"/><path d="M21 3v5h-5"/>',
  alert: '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/>',
  ban: '<circle cx="12" cy="12" r="10"/><path d="M4.9 4.9l14.2 14.2"/>',
  image: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01"/>',
  clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
  "message-plus": '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><path d="M12 7v6M9 10h6"/>',
  power: '<path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.8 0"/>',
};
function icon(name) {
  return '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || "") + "</svg>";
}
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
/* Accion destructiva con Deshacer (kit global): confirmar -> optimista ->
   toast Deshacer 6 s -> recien ahi se ejecuta el DELETE en el servidor. */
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
/* Dialogos del kit: confirmDialog({title,message,danger,confirmText}) -> Promise<bool> */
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
function resetSheetTransform(backdrop, keepExpanded) {
  const sheet = backdrop.querySelector(".sheet");
  if (!sheet) return;
  sheet.style.transition = ""; sheet.style.transform = "";
  sheet.classList.remove("dragging");
  if (!keepExpanded) sheet.classList.remove("expanded");
}
function openSheet(id) {
  const bd = $("#" + id);
  resetSheetTransform(bd);
  bd.classList.remove("hidden");
  const f = $("#" + id + " input:not([type=hidden]), #" + id + " select");
  if (f) setTimeout(() => { try { f.focus(); } catch (e) {} }, 60);
}
function closeSheet(id) {
  const bd = $("#" + id);
  resetSheetTransform(bd);
  bd.classList.add("hidden");
}
$$(".sheet-backdrop").forEach((bd) => bd.addEventListener("click", (e) => { if (e.target === bd) bd.classList.add("hidden"); }));
/* ---------- cierre por arrastre hacia abajo (manija: agarradera y titulo) ---------- */
function setupSheetDrag() {
  document.querySelectorAll(".sheet-backdrop").forEach((backdrop) => {
    const sheet = backdrop.querySelector(".sheet");
    if (!sheet) return;
    let startY = 0, startT = 0, lastY = 0, startTop = 0, dragging = false, pointerId = null;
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
      } else if (commit && (dy < -80 || (dy < -45 && velocity < -0.45))) {
        sheet.classList.add("expanded"); // arrastrar hacia arriba: pantalla completa
        sheet.style.transition = "transform .25s ease-out";
        sheet.style.transform = "translateY(0)";
        setTimeout(() => resetSheetTransform(backdrop, true), 260);
      } else {
        sheet.style.transition = "transform .25s ease-out";
        sheet.style.transform = "translateY(0)";
        setTimeout(() => resetSheetTransform(backdrop, true), 260);
      }
    }
    sheet.querySelectorAll(".sheet-grip, h3, .chat-topbar").forEach((handle) => {
      handle.addEventListener("pointerdown", (e) => {
        if (e.button > 0 || dragging || e.target.closest("button")) return;
        dragging = true; pointerId = e.pointerId;
        startY = lastY = e.clientY; startT = performance.now();
        startTop = sheet.getBoundingClientRect().top;
        sheet.classList.add("dragging");
        sheet.style.transition = "none";
        try { handle.setPointerCapture(e.pointerId); } catch (err) { /* noop */ }
        e.preventDefault();
      });
      handle.addEventListener("pointermove", (e) => {
        if (!dragging || e.pointerId !== pointerId) return;
        lastY = e.clientY;
        const dy = lastY - startY;
        const applied = Math.max(dy, -startTop); // hacia arriba sin pasar el borde superior
        sheet.style.transform = "translateY(" + applied + "px)";
      });
      handle.addEventListener("pointerup", (e) => { if (e.pointerId === pointerId) endDrag(true); });
      handle.addEventListener("pointercancel", (e) => { if (e.pointerId === pointerId) endDrag(false); });
      handle.addEventListener("dblclick", () => { if (!dragging) sheet.classList.toggle("expanded"); });
    });
  });
}
setupSheetDrag();
document.addEventListener("click", (e) => { const b = e.target.closest("[data-sheet-close]"); if (b) { const bd = b.closest(".sheet-backdrop"); if (bd) { resetSheetTransform(bd); bd.classList.add("hidden"); } } });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") $$(".sheet-backdrop:not(.hidden)").forEach((bd) => bd.classList.add("hidden")); });
function showErr(id, err) { const el = $("#" + id); if (!el) return; el.textContent = err ? err.message : ""; el.classList.toggle("hidden", !err); }
function copyText(txt) {
  const clean = String(txt).replace(/[*_~`]/g, "").replace(/\s+$/g, "");
  const done = () => toast("Texto copiado.");
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(clean).then(done, () => { $("#copyText").value = clean; openSheet("copySheet"); });
  } else { $("#copyText").value = clean; openSheet("copySheet"); }
}
$("#btnCloseCopy").addEventListener("click", () => closeSheet("copySheet"));
$("#btnCopyAgain").addEventListener("click", () => { const v = $("#copyText").value; $("#copyText").select(); copyText(v); closeSheet("copySheet"); });

/* ================= GASTOS ================= */
function setGTab(t) {
  setActiveTab(t); // el tab-bar dinamico (abajo) muestra el panel y sincroniza seg/tabbar
}
// El segmentado [data-tab-seg] lo enlaza initModuleTabs(); setGTab queda como atajo programatico.
let summaryCache = {unassigned_cents: 0, unassigned_count: 0, submitted_cents: 0, paid_cents: 0};
function renderSummary() {
  const g = summaryCache;
  $("#summaryCards").innerHTML =
    '<button type="button" class="sum-card" data-sum="unassigned"><span class="sum-label">Por reportar</span><span class="sum-amount">' + esc(fmtC(g.unassigned_cents)) + '</span><span class="sum-sub">' + g.unassigned_count + ' gasto(s)</span></button>' +
    '<button type="button" class="sum-card warn" data-sum="submitted"><span class="sum-label">Por cobrar</span><span class="sum-amount">' + esc(fmtC(g.submitted_cents)) + '</span><span class="sum-sub">reportes enviados</span></button>' +
    '<button type="button" class="sum-card ok" data-sum="paid"><span class="sum-label">Ya pagado</span><span class="sum-amount">' + esc(fmtC(g.paid_cents)) + "</span></button>";
  $$("#summaryCards [data-sum]").forEach((el) => el.addEventListener("click", () => {
    if (el.dataset.sum === "unassigned") setGFilter("unassigned");
    else { // ir a reportes
      setGTab("reportes");
    }
  }));
}
function setGFilter(f) {
  gFilter = f;
  $$("#filterChips .chip").forEach((c) => c.classList.toggle("active", c.dataset.filter === f));
  loadGastos();
}
$$("#filterChips .chip").forEach((c) => c.addEventListener("click", () => setGFilter(c.dataset.filter)));
$("#searchInput").addEventListener("input", (e) => { gSearch = e.target.value.trim(); clearTimeout(loadGastos._t); loadGastos._t = setTimeout(loadGastos, 250); });
$("#btnSelectMode").addEventListener("click", () => {
  selectMode = !selectMode;
  if (!selectMode) selected.clear();
  $("#btnSelectMode").textContent = selectMode ? "Cancelar" : "Seleccionar";
  $("#selectBar").classList.toggle("hidden", !selectMode);
  if (selectMode && gFilter !== "unassigned") setGFilter("unassigned"); else loadGastos();
});
$("#btnCancelSelect").addEventListener("click", () => $("#btnSelectMode").click());
function updateSelectInfo() { $("#selectInfo").textContent = selected.size + " seleccionados"; }
$("#btnCreateFromSelection").addEventListener("click", () => openExpReportSheet(Array.from(selected)));

async function loadGastos() {
  const params = new URLSearchParams();
  if (gFilter === "month") { params.set("scope", "all"); params.set("month", monthStr()); }
  else params.set("scope", gFilter);
  if (gSearch) params.set("q", gSearch);
  /* En paralelo: resumen + lista + lugares a la vez (antes iban en serie). */
  const [d, r, v] = await Promise.all([
    api(API + "/summary").catch(() => null),
    api(API + "/expenses?" + params.toString()).catch((e) => { toast(e.message, true); return null; }),
    api(API + "/vendors").catch(() => null),
  ]);
  if (d) { summaryCache = d; renderSummary(); }
  if (!r) return;
  expensesCache = r.expenses.filter((e) => !pendingExpenses.has(e.id));
  renderExpenses(expensesCache);
  $("#expenseEmpty").classList.toggle("hidden", expensesCache.length > 0);
  if (!expensesCache.length) $("#expenseEmpty").innerHTML = gSearch ? "<p>Sin resultados para esa búsqueda.</p>" : "<p>Aún no tienes gastos aquí.</p><p>Toca <strong>＋</strong> para apuntar el primero.</p>";
  if (v) $("#vendorList").innerHTML = v.vendors.map((x) => '<option value="' + esc(x) + '">').join("");
}
/* Markup y helpers de cards: identicos a la app original de Gastos. */
let reportsCache = [];
function fmtDate(iso, withYear) {
  if (!iso) return "";
  const p = String(iso).slice(0, 10).split("-").map(Number);
  if (p.length !== 3 || p.some(isNaN)) return iso;
  const d = new Date(p[0], p[1] - 1, p[2]);
  const opts = {weekday: "short", day: "numeric", month: "short"};
  if (withYear) opts.year = "numeric";
  return d.toLocaleDateString("es", opts);
}
function fmtPeriod(r) {
  if (r.period_start && r.period_end) return fmtDate(r.period_start) + " al " + fmtDate(r.period_end, true);
  if (r.period_start) return "Desde " + fmtDate(r.period_start, true);
  if (r.period_end) return "Hasta " + fmtDate(r.period_end, true);
  return "Sin periodo definido";
}
function daysSinceSubmitted(r) {
  if (!r.submitted_at) return null;
  const p = String(r.submitted_at).slice(0, 10).split("-").map(Number);
  if (p.length !== 3 || p.some(isNaN)) return null;
  const then = new Date(p[0], p[1] - 1, p[2]);
  const now = new Date();
  now.setHours(0, 0, 0, 0);
  const d = Math.floor((now - then) / 86400000);
  return d >= 0 ? d : null;
}
const PENDING_ALERT_DAYS = 7;
function isAging(r) { const d = daysSinceSubmitted(r); return d !== null && d >= PENDING_ALERT_DAYS; }
function submittedAgoText(r) {
  const d = daysSinceSubmitted(r);
  if (d === null) return "";
  return d === 0 ? " · Enviado hoy" : " · Enviado hace " + d + " día" + (d === 1 ? "" : "s");
}
function agingBadge(r) {
  const d = daysSinceSubmitted(r);
  if (d === null || d < PENDING_ALERT_DAYS) return "";
  return ' <span class="badge badge-aging">' + icon("alert") + ' ' + d + " días sin pagar</span>";
}
function reportOf(expense) {
  if (!expense.report_id) return null;
  return reportsCache.find((r) => r.id === expense.report_id) || null;
}
function expenseStatusBadge(e) {
  const rep = reportOf(e);
  if (rep) return '<span class="badge badge-' + rep.status + '">' + esc(STATUS_LABEL[rep.status] || rep.status) + "</span>";
  if (gFilter !== "unassigned") return '<span class="badge badge-unassigned">Sin asignar</span>';
  return "";
}
function thumbHtml(e) {
  const first = (e.photos && e.photos.length) ? e.photos[0]
    : (e.photo_url ? {url: e.photo_url, is_pdf: e.photo_is_pdf} : null);
  if (!first) return "";
  const count = (e.photos && e.photos.length) ? e.photos.length : 1;
  const badge = count > 1 ? '<span class="thumb-count">×' + count + "</span>" : "";
  const inner = first.is_pdf
    ? '<div class="thumb pdf" title="Ver factura">' + icon("file") + '</div>'
    : '<img class="thumb" src="' + esc(first.url) + '" alt="Factura" loading="lazy">';
  return '<span class="thumb-wrap" data-photo-url="' + esc(first.url) + '" data-photo-pdf="' + (first.is_pdf ? "1" : "") + '">' + inner + badge + "</span>";
}
function expenseItemHTML(e, inReport) {
  const p = String(e.date || "").split("-").map(Number);
  const dt = new Date(p[0], p[1] - 1, p[2]);
  const day = dt.getDate();
  const mon = dt.toLocaleDateString("es", {month: "short"}).replace(".", "");
  const meta = e.vendor ? esc(e.vendor) : "";
  const checked = selected.has(e.id) ? "checked" : "";
  return '<div class="expense-item" data-exp="' + esc(e.id) + '" role="button" tabindex="0">' +
    (selectMode && !inReport ? '<input type="checkbox" class="check" data-check="' + e.id + '" ' + checked + ' aria-label="Seleccionar">' : "") +
    '<div class="date-badge"><span class="d">' + esc(day) + '</span><span class="m">' + esc(mon) + "</span></div>" +
    '<div class="expense-main"><div class="expense-desc">' + esc(e.description) + '</div><div class="expense-meta">' + meta + '</div><div class="expense-meta">' + expenseStatusBadge(e) + "</div></div>" +
    '<div class="expense-side"><span class="expense-amount">' + esc(fmtC(e.amount_cents)) + "</span>" + thumbHtml(e) + "</div>" +
    "</div>";
}
function renderExpenses(list) {
  const box = $("#expenseList");
  box.innerHTML = list.map((e) => expenseItemHTML(e, false)).join("") +
    (list.length ? '<p class="list-total">' + list.length + " gasto(s) · Total " + esc(fmtC(list.reduce((s, e) => s + e.amount_cents, 0))) + "</p>" : "");
  box.querySelectorAll("[data-exp]").forEach((el) => {
    el.addEventListener("click", (ev) => {
      const id = el.dataset.exp;
      const e = list.find((x) => x.id === id);
      if (!e) return;
      if (selectMode) {
        if (selected.has(id)) selected.delete(id); else selected.add(id);
        const c = el.querySelector("[data-check]"); if (c) c.checked = selected.has(id);
        el.style.borderColor = selected.has(id) ? "var(--brand)" : "";
        updateSelectInfo(); return;
      }
      const photo = ev.target.closest("[data-photo-url]");
      if (photo) {
        ev.stopPropagation();
        openViewer(photo.dataset.photoUrl, photo.dataset.photoPdf === "1", e.description);
        return;
      }
      openExpenseSheet(e);
    });
    el.addEventListener("keydown", (ev) => {
      if (ev.key !== "Enter" && ev.key !== " ") return;
      ev.preventDefault();
      const e = list.find((x) => x.id === el.dataset.exp);
      if (e && !selectMode) openExpenseSheet(e);
    });
  });
  updateSelectInfo();
}
/* --- fotos --- */
function photoToDataURL(file) {
  return new Promise((resolve, reject) => {
    if (file.type === "application/pdf" || /\.pdf$/i.test(file.name)) {
      const r = new FileReader(); r.onload = () => resolve({data: r.result, is_pdf: true}); r.onerror = reject; r.readAsDataURL(file); return;
    }
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      const max = 1600; let w = img.naturalWidth, h = img.naturalHeight;
      const scale = Math.min(1, max / Math.max(w, h)); w = Math.round(w * scale); h = Math.round(h * scale);
      const cv = document.createElement("canvas"); cv.width = w; cv.height = h;
      cv.getContext("2d").drawImage(img, 0, 0, w, h); URL.revokeObjectURL(url);
      resolve({data: cv.toDataURL("image/jpeg", 0.85), is_pdf: false});
    };
    img.onerror = () => { URL.revokeObjectURL(url); const r = new FileReader(); r.onload = () => resolve({data: r.result, is_pdf: false}); r.onerror = reject; r.readAsDataURL(file); };
    img.src = url;
  });
}
async function handlePhotoFiles(files) {
  const room = 6 - expensePhotos.length;
  for (const f of Array.from(files).slice(0, Math.max(0, room))) {
    try { const r = await photoToDataURL(f); expensePhotos.push(Object.assign({kind: "new"}, r)); }
    catch (e) { toast("No se pudo leer una foto.", true); }
  }
  renderPhotoPreview();
}
$("#btnPhoto").addEventListener("click", () => $("#exPhoto").click());
$("#exPhoto").addEventListener("change", async (e) => { await handlePhotoFiles(e.target.files); e.target.value = ""; });
function renderPhotoPreview() {
  const box = $("#photoPreview");
  box.classList.toggle("hidden", !expensePhotos.length);
  box.innerHTML = expensePhotos.length ? '<div class="photo-grid">' + expensePhotos.map((p, i) =>
    '<div class="photo-thumb">' + (p.is_pdf ? '<div class="photo-pdf">' + icon("file") + '</div>' : '<img src="' + esc(p.kind === "existing" ? p.url : p.data) + '" alt="">') +
    '<button type="button" class="photo-rm" data-rmphoto="' + i + '" aria-label="Quitar foto">✕</button></div>').join("") + "</div>" : "";
  box.querySelectorAll("[data-rmphoto]").forEach((b) => b.addEventListener("click", () => { expensePhotos.splice(+b.dataset.rmphoto, 1); renderPhotoPreview(); }));
}
function openExpenseSheet(exp) {
  editingExpense = exp || null;
  expensePhotos = exp ? (exp.photos || []).map((p) => ({kind: "existing", filename: p.filename, url: p.url, is_pdf: p.is_pdf})) : [];
  $("#expenseSheetTitle").textContent = exp ? "Editar gasto" : "Nuevo gasto";
  $("#exDate").value = exp ? exp.date : todayISO();
  $("#exAmount").value = exp ? (exp.amount_cents / 100).toFixed(2) : "";
  $("#exDesc").value = exp ? exp.description : "";
  $("#exVendor").value = exp ? exp.vendor : "";
  $("#exNotes").value = exp ? exp.notes : "";
  $("#btnDeleteExpense").classList.toggle("hidden", !exp);
  $("#btnDuplicateExpense").classList.toggle("hidden", !exp);
  showErr("exErr", null);
  renderPhotoPreview();
  openSheet("expenseSheet");
}
$("#btnCancelExpense").addEventListener("click", () => closeSheet("expenseSheet"));
$("#btnDeleteExpense").addEventListener("click", async () => {
  const exp = editingExpense;
  if (!exp) return;
  const inDetail = currentView === "reporte-detalle" && currentExpReport && currentExpReport.expenses.some((x) => x.id === exp.id);
  const refresh = () => { loadGastos(); if (inDetail && currentExpReport) openExpReport(currentExpReport.id, true); };
  await undoableDelete({
    title: "Eliminar gasto", message: "Se eliminará este gasto.", confirmText: "Eliminar", doneText: "Gasto eliminado",
    optimistic: () => {
      pendingExpenses.add(exp.id);
      closeSheet("expenseSheet");
      expensesCache = expensesCache.filter((x) => x.id !== exp.id);
      renderExpenses(expensesCache);
      $("#expenseEmpty").classList.toggle("hidden", expensesCache.length > 0);
      if (inDetail) { const el = document.querySelector('#reportDetail [data-exp="' + exp.id + '"]'); if (el) el.remove(); }
    },
    restore: () => { pendingExpenses.delete(exp.id); refresh(); },
    execute: async () => { await api(API + "/expenses/" + exp.id, {method: "DELETE"}); },
    onDone: () => { pendingExpenses.delete(exp.id); refresh(); },
  });
});
$("#btnDuplicateExpense").addEventListener("click", () => {
  if (!editingExpense) return;
  const src = editingExpense;
  editingExpense = null; expensePhotos = [];
  $("#expenseSheetTitle").textContent = "Nuevo gasto (copia)";
  $("#exDate").value = todayISO();
  $("#btnDeleteExpense").classList.add("hidden"); $("#btnDuplicateExpense").classList.add("hidden");
  renderPhotoPreview();
  toast("Copia lista: ajusta la fecha y guarda.");
});
$("#expenseForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  showErr("exErr", null);
  const payload = {
    date: $("#exDate").value, amount: parseFloat($("#exAmount").value),
    description: $("#exDesc").value.trim(), vendor: $("#exVendor").value.trim(),
    notes: $("#exNotes").value.trim(),
    photos: expensePhotos.map((p) => p.kind === "existing" ? {filename: p.filename} : {data: p.data}),
  };
  try {
    if (editingExpense) await api(API + "/expenses/" + editingExpense.id, {method: "PATCH", body: payload});
    else await api(API + "/expenses", {method: "POST", body: Object.assign({client_id: "erp_" + Date.now() + "_" + Math.random().toString(36).slice(2, 8)}, payload)});
    closeSheet("expenseSheet"); toast("Gasto guardado."); loadGastos();
    if (currentView === "reporte-detalle" && currentExpReport) openExpReport(currentExpReport.id, true);
  } catch (err) { showErr("exErr", err); }
});
/* visor */
function openViewer(url, isPdf, title) {
  $("#viewerTitle").textContent = title || "Factura";
  $("#viewerOpen").href = url;
  $("#viewerBody").innerHTML = isPdf ? '<iframe src="' + esc(url) + '" title="PDF"></iframe>' : '<img src="' + esc(url) + '" alt="Foto de la factura">';
  $("#photoViewer").classList.remove("hidden");
}
$("#btnCloseViewer").addEventListener("click", () => { $("#photoViewer").classList.add("hidden"); $("#viewerBody").innerHTML = ""; });

/* --- reportes de gasto --- */
const STATUS_LABEL = {draft: "Borrador", submitted: "Enviado", paid: "Pagado"};
function renderReportsList(list) {
    const box = $("#reportList");
    box.innerHTML = list.map((rep) =>
      '<article class="report-card' + (isAging(rep) ? " aging" : "") + '">' +
      '<div class="rc-top"><div><div class="report-title">' + esc(rep.title) + '</div><div class="report-period">' + esc(fmtPeriod(rep)) + "</div></div>" +
      '<span class="badge badge-' + rep.status + '">' + esc(STATUS_LABEL[rep.status] || rep.status) + "</span></div>" +
      '<div class="report-total">' + esc(fmtC(rep.total_cents)) + "</div>" +
      '<div class="report-sub">' + rep.expense_count + " gasto" + (rep.expense_count === 1 ? "" : "s") +
      (rep.status === "paid" && rep.paid_at ? " · Pagado el " + esc(fmtDate(rep.paid_at)) : "") +
      (rep.status === "submitted" ? esc(submittedAgoText(rep)) : "") +
      (rep.paid_cents > 0 && rep.status !== "paid" ? " · Pagado " + esc(fmtC(rep.paid_cents)) + " de " + esc(fmtC(rep.total_cents)) : "") + agingBadge(rep) + "</div>" +
      '<div class="report-actions">' +
      '<button type="button" class="btn-primary btn-sm" data-open-report="' + rep.id + '">Ver detalle</button>' +
      '<button type="button" class="btn-ghost btn-sm" data-copy-report="' + rep.id + '">' + icon("copy") + ' Copiar texto</button>' +
      "</div></article>").join("");
    $("#reportEmpty").classList.toggle("hidden", list.length > 0);
    box.querySelectorAll("[data-open-report]").forEach((el) => el.addEventListener("click", () => openExpReport(el.dataset.openReport)));
    box.querySelectorAll("[data-copy-report]").forEach((el) => el.addEventListener("click", async () => {
      try { copyText((await api(API + "/reports/" + el.dataset.copyReport)).report.text || ""); }
      catch (e) { toast(e.message, true); }
    }));
}
async function loadExpReports() {
  try {
    const r = await api(API + "/reports");
    reportsCache = r.reports.filter((x) => !pendingReports.has(x.id));
    renderReportsList(reportsCache);
  } catch (e) { toast(e.message, true); }
}
/* ---------- menus Exportar / Acciones (mismo patron que la app original) ---------- */
function closeMenus() {
  ["exportMenu", "actionsMenu"].forEach((id) => { const m = document.getElementById(id); if (m) m.classList.add("hidden"); });
  $$('[data-action="export-menu"],[data-action="actions-menu"]').forEach((b) => b.setAttribute("aria-expanded", "false"));
}
function toggleMenu(menu, btn) {
  if (!menu || !btn) return;
  const willOpen = menu.classList.contains("hidden");
  closeMenus();
  if (willOpen) { menu.classList.remove("hidden"); btn.setAttribute("aria-expanded", "true"); }
}
function buildPrint(report) {
  const rows = (report.expenses || []).map((e) =>
    "<tr><td>" + esc(fmtDate(e.date)) + "</td><td>" + esc(e.description) + "</td><td>" + esc(e.vendor) + '</td><td class="r">' + esc(fmtC(e.amount_cents)) + "</td></tr>").join("");
  const pa = $("#printArea");
  if (!pa) return;
  pa.innerHTML = "<h1>" + esc(report.title) + "</h1>" +
    '<div class="p-sub">Reporte de gastos reembolsables · ' + esc(fmtPeriod(report)) + " · Estado: " + esc(STATUS_LABEL[report.status] || report.status) +
    (report.paid_at ? " · Pagado el " + esc(fmtDate(report.paid_at, true)) : "") +
    (report.paid_cents > 0 && report.status !== "paid" ? " · Pagado parcial: " + esc(fmtC(report.paid_cents)) + " de " + esc(fmtC(report.total_cents)) : "") + "</div>" +
    "<table><thead><tr><th>Fecha</th><th>Descripción</th><th>Lugar</th><th class=\"r\">Monto</th></tr></thead><tbody>" + rows + "</tbody></table>" +
    '<div class="p-total">Total: ' + esc(fmtC(report.total_cents)) + "</div>" +
    (report.notes ? '<div class="p-note">' + esc(report.notes) + "</div>" : "");
  window.print();
}
async function downloadReportPdf(report) {
  try {
    const res = await fetch(API + "/reports/" + report.id + "/pdf", {credentials: "same-origin"});
    if (!res.ok) throw new Error("No se pudo generar el PDF");
    const blob = await res.blob();
    const fname = "reporte_" + report.title.replace(/[^A-Za-z0-9]+/g, "_").slice(0, 40) + ".pdf";
    if (typeof File !== "undefined") {
      const file = new File([blob], fname, {type: "application/pdf"});
      if (navigator.canShare && navigator.canShare({files: [file]})) {
        try { await navigator.share({files: [file], title: report.title}); return; }
        catch (e) { if (e && e.name === "AbortError") return; }
      }
    }
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = fname;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 3000);
    toast("PDF descargado");
  } catch (e) {
    buildPrint(report);
    toast("No se pudo descargar el PDF; se abrió la impresión", true);
  }
}
async function openExpReport(id, keep) {
  try {
    const r = await api(API + "/reports/" + id);
    /* Durante una ventana de Deshacer el servidor aun tiene el dato:
       se oculta aqui y se recalculan los totales visibles. */
    const _expBefore = (r.report.expenses || []).reduce((s, e) => s + e.amount_cents, 0);
    r.report.expenses = (r.report.expenses || []).filter((e) => !pendingExpenses.has(e.id));
    r.report.total_cents = (r.report.total_cents || 0) - (_expBefore - r.report.expenses.reduce((s, e) => s + e.amount_cents, 0));
    const _paidBefore = r.report.payments ? r.report.payments.length : 0;
    r.report.payments = (r.report.payments || []).filter((p) => !pendingPayments.has(p.id));
    if (r.report.payments.length !== _paidBefore) {
      r.report.paid_cents = r.report.payments.reduce((s, p) => s + p.amount_cents, 0);
      r.report.remaining_cents = Math.max(0, r.report.total_cents - r.report.paid_cents);
      if (r.report.status === "paid" && r.report.paid_cents < r.report.total_cents) r.report.status = "submitted";
    }
    r.report.expense_count = r.report.expenses.length;
    currentExpReport = r.report;
    reportsCache = [r.report].concat(reportsCache.filter((x) => x.id !== r.report.id));
    if (!keep) showDetailView();
    const rep = r.report;
    const isPaid = rep.status === "paid";
    /* Detalle identico en estructura a la app original: card + menus
       Exportar (WhatsApp/copiar/PDF/CSV/ZIP) y Acciones. */
    const paidPct = Math.min(100, Math.round((rep.paid_cents || 0) * 100 / Math.max(1, rep.total_cents)));
    const actionItems =
      (isPaid ? "" : '<button type="button" class="export-item" data-report-action="edit" role="menuitem"><span class="ei-ico">' + icon("edit") + '</span><span class="ei-main"><span class="ei-title">Editar reporte</span><span class="ei-sub">Título, nota y periodo</span></span></button>') +
      (isPaid ? "" : '<button type="button" class="export-item" data-report-action="add" role="menuitem"><span class="ei-ico">＋</span><span class="ei-main"><span class="ei-title">Agregar gastos</span><span class="ei-sub">Sumar gastos sin asignar a este reporte</span></span></button>') +
      (rep.status === "draft" ? '<button type="button" class="export-item" data-report-action="submit" role="menuitem"><span class="ei-ico">' + icon("check-square") + '</span><span class="ei-main"><span class="ei-title">Marcar como enviado</span><span class="ei-sub">Ya lo mandaste a la empresa</span></span></button>' : "") +
      (isPaid ? "" : '<button type="button" class="export-item" data-report-action="paid" role="menuitem"><span class="ei-ico">' + icon("banknote") + '</span><span class="ei-main"><span class="ei-title">Registrar pago</span><span class="ei-sub">Pago total o parcial del reporte</span></span></button>') +
      (rep.status === "draft" ? "" : '<button type="button" class="export-item" data-report-action="draft" role="menuitem"><span class="ei-ico">' + icon("undo") + '</span><span class="ei-main"><span class="ei-title">' + (isPaid ? "Reabrir reporte" : "Volver a borrador") + '</span><span class="ei-sub">Quitar el envío' + (isPaid ? "/pago" : "") + " para poder editarlo</span></span></button>") +
      '<button type="button" class="export-item danger" data-report-action="delete" role="menuitem"><span class="ei-ico">' + icon("trash") + '</span><span class="ei-main"><span class="ei-title">Eliminar reporte</span><span class="ei-sub">Los gastos quedan por reportar</span></span></button>';
    const detailRows = rep.expenses.map((e) => {
      const p = String(e.date || "").split("-").map(Number);
      const dt = new Date(p[0], p[1] - 1, p[2]);
      return '<div class="expense-item" data-exp="' + esc(e.id) + '" role="button" tabindex="0">' +
        '<div class="date-badge"><span class="d">' + esc(dt.getDate()) + '</span><span class="m">' + esc(dt.toLocaleDateString("es", {month: "short"}).replace(".", "")) + "</span></div>" +
        '<div class="expense-main"><div class="expense-desc">' + esc(e.description) + '</div><div class="expense-meta">' + (e.vendor ? esc(e.vendor) : "") + (e.notes ? (e.vendor ? " · " : "") + esc(e.notes) : "") + "</div></div>" +
        '<span class="expense-amount">' + esc(fmtC(e.amount_cents)) + "</span>" + thumbHtml(e) +
        (isPaid ? "" : '<button type="button" class="btn-mini" data-edit-exp="' + esc(e.id) + '" title="Editar">Editar</button><button type="button" class="remove-btn" data-remove-exp="' + esc(e.id) + '" title="Quitar del reporte" aria-label="Quitar del reporte">✕</button>') +
        "</div>";
    }).join("");
    $("#reportDetail").innerHTML =
      '<article class="report-card' + (isAging(rep) ? " aging" : "") + '">' +
      '<div class="rc-top"><div><div class="report-title">' + esc(rep.title) + '</div><div class="report-period">' + esc(fmtPeriod(rep)) + "</div></div>" +
      '<span class="badge badge-' + rep.status + '">' + esc(STATUS_LABEL[rep.status] || rep.status) + "</span></div>" +
      '<div class="report-total">' + esc(fmtC(rep.total_cents)) + "</div>" +
      '<div class="report-sub">' + rep.expense_count + " gasto" + (rep.expense_count === 1 ? "" : "s") +
      (rep.status === "submitted" ? esc(submittedAgoText(rep)) : "") +
      (rep.paid_cents > 0 && rep.status !== "paid" ? " · Pagado " + esc(fmtC(rep.paid_cents)) + " de " + esc(fmtC(rep.total_cents)) : "") + agingBadge(rep) + "</div>" +
      (rep.paid_cents > 0 ? '<div class="paid-progress"><div class="pp-bar"><span style="width:' + paidPct + '%"></span></div><div class="pp-text">Pagado ' + esc(fmtC(rep.paid_cents)) + " de " + esc(fmtC(rep.total_cents)) + " (" + paidPct + "%)" + (rep.remaining_cents > 0 ? " · Faltan " + esc(fmtC(rep.remaining_cents)) : "") + "</div></div>" : "") +
      ((rep.payments && rep.payments.length) ? '<div class="payment-list">' + rep.payments.map((p) =>
        '<div class="payment-item"><span class="payment-main">' + esc(fmtDate(p.paid_at, true)) + (p.note ? " · " + esc(p.note) : "") + '</span><span class="expense-amount">' + esc(fmtC(p.amount_cents)) + '</span><button type="button" class="remove-btn" data-del-payment="' + esc(p.id) + '" title="Eliminar pago" aria-label="Eliminar pago">✕</button></div>').join("") + "</div>" : "") +
      (rep.notes ? '<p class="hint">' + esc(rep.notes) + "</p>" : "") +
      (isPaid ? "" : '<p class="hint">Este reporte aún no está pagado: puedes agregar más gastos antes de marcarlo como pagado.</p>') +
      "</article>" +
      (isPaid ? '<div class="paid-note">' + icon("check") + ' Pagado el ' + esc(fmtDate(rep.paid_at, true)) + (rep.paid_note ? " · " + esc(rep.paid_note) : "") + "</div>" : "") +
      '<div class="detail-actions">' +
      '<div class="export-wrap"><button type="button" class="btn-primary" data-action="export-menu" aria-haspopup="menu" aria-expanded="false">' + icon("upload") + ' Exportar ▾</button>' +
      '<div class="export-menu align-left hidden" id="exportMenu" role="menu">' +
      '<button type="button" class="export-item" data-export="whatsapp" role="menuitem"><span class="ei-ico">' + icon("chat") + '</span><span class="ei-main"><span class="ei-title">WhatsApp</span><span class="ei-sub">Abrir WhatsApp con el texto listo</span></span></button>' +
      '<button type="button" class="export-item" data-export="copy" role="menuitem"><span class="ei-ico">' + icon("copy") + '</span><span class="ei-main"><span class="ei-title">Copiar texto</span><span class="ei-sub">Pegar en WhatsApp u otro lado</span></span></button>' +
      '<button type="button" class="export-item" data-export="print" role="menuitem"><span class="ei-ico">' + icon("printer") + '</span><span class="ei-main"><span class="ei-title">PDF</span><span class="ei-sub">Descargar o compartir el PDF</span></span></button>' +
      '<button type="button" class="export-item" data-export="csv" role="menuitem"><span class="ei-ico">' + icon("download") + '</span><span class="ei-main"><span class="ei-title">CSV</span><span class="ei-sub">Descargar para Excel</span></span></button>' +
      '<button type="button" class="export-item" data-export="zip" role="menuitem"><span class="ei-ico">' + icon("package") + '</span><span class="ei-main"><span class="ei-title">ZIP completo</span><span class="ei-sub">PDF + CSV + texto + fotos de facturas</span></span></button>' +
      "</div></div>" +
      '<div class="export-wrap"><button type="button" class="btn-ghost" data-action="actions-menu" aria-haspopup="menu" aria-expanded="false">' + icon("settings") + ' Acciones ▾</button>' +
      '<div class="export-menu hidden" id="actionsMenu" role="menu">' + actionItems + "</div></div>" +
      "</div>" +
      (detailRows || '<div class="empty"><p>Este reporte no tiene gastos.</p></div>') +
      (rep.expenses && rep.expenses.length ? '<div class="list-total">Total del reporte: ' + esc(fmtC(rep.total_cents)) + "</div>" : "");
    /* filas del detalle: foto -> visor; Editar -> sheet; ✕ -> quitar del reporte (con Deshacer) */
    $$("#reportDetail [data-exp]").forEach((el) => el.addEventListener("click", (ev) => {
      const e = rep.expenses.find((x) => x.id === el.dataset.exp);
      if (!e) return;
      const photo = ev.target.closest("[data-photo-url]");
      if (photo) {
        ev.stopPropagation();
        openViewer(photo.dataset.photoUrl, photo.dataset.photoPdf === "1", e.description);
        return;
      }
      if (ev.target.closest("[data-edit-exp]")) { openExpenseSheet(e); return; }
      if (ev.target.closest("[data-remove-exp]")) return; // lo maneja su propio handler
      openExpenseSheet(e);
    }));
    $$("#reportDetail [data-remove-exp]").forEach((b) => b.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      const expId = b.dataset.removeExp;
      await undoableDelete({
        title: "Quitar gasto del reporte", message: "El gasto volverá a «Por reportar».", confirmText: "Quitar", doneText: "Gasto quitado del reporte",
        optimistic: () => { const row = b.closest(".expense-item"); if (row) row.remove(); },
        restore: () => openExpReport(rep.id, true),
        execute: async () => { await api(API + "/reports/" + rep.id + "/remove-expense", {method: "POST", body: {expense_id: expId}}); },
        onDone: () => { openExpReport(rep.id, true); loadExpReports(); loadGastos(); },
      });
    }));
    /* menus Exportar / Acciones */
    $$("#reportDetail [data-action]").forEach((btn) => btn.addEventListener("click", () => {
      toggleMenu(btn.dataset.action === "export-menu" ? $("#exportMenu") : $("#actionsMenu"), btn);
    }));
    $$("#reportDetail [data-export]").forEach((el) => el.addEventListener("click", () => {
      const kind = el.dataset.export;
      closeMenus();
      if (kind === "copy") copyText(rep.text || "");
      else if (kind === "whatsapp") window.open("https://wa.me/?text=" + encodeURIComponent(rep.text || ""), "_blank", "noopener");
      else if (kind === "csv") download(API + "/reports/" + rep.id + "/csv");
      else if (kind === "print") downloadReportPdf(rep);
      else if (kind === "zip") download(API + "/reports/" + rep.id + "/zip");
    }));
    $$("#reportDetail [data-report-action]").forEach((el) => el.addEventListener("click", async () => {
      const kind = el.dataset.reportAction;
      closeMenus();
      if (kind === "edit") {
        editingExpReport = rep;
        $("#erTitle").value = rep.title; $("#erNotes").value = rep.notes; $("#erStart").value = rep.period_start; $("#erEnd").value = rep.period_end;
        showErr("erErr", null); openSheet("expEditReportSheet");
      } else if (kind === "add") {
        openAddToReportSheet(rep);
      } else if (kind === "submit") {
        if (await confirmDialog({title: "Marcar como enviado", message: "¿Marcar este reporte como enviado a la empresa?", confirmText: "Marcar enviado"})) {
          try { await api(API + "/reports/" + rep.id + "/status", {method: "POST", body: {status: "submitted"}}); toast("Reporte marcado como enviado"); openExpReport(rep.id, true); loadExpReports(); loadGastos(); }
          catch (e) { toast(e.message, true); }
        }
      } else if (kind === "paid") {
        const remaining = rep.remaining_cents != null ? rep.remaining_cents : rep.total_cents;
        $("#paidDate").value = todayISO(); $("#paidNote").value = "";
        $("#payAmount").value = (remaining / 100).toFixed(2);
        $("#pagoHint").textContent = "Saldo pendiente: " + fmtC(remaining) + ". Puedes registrar un pago parcial.";
        showErr("paidErr", null); openSheet("expPaidSheet");
      } else if (kind === "draft") {
        if (await confirmDialog({title: isPaid ? "Reabrir reporte" : "Volver a borrador", message: "¿Volver este reporte a borrador?", confirmText: "Volver a borrador"})) {
          try { await api(API + "/reports/" + rep.id + "/status", {method: "POST", body: {status: "draft"}}); toast("Reporte de vuelta a borrador"); openExpReport(rep.id, true); loadExpReports(); loadGastos(); }
          catch (e) { toast(e.message, true); }
        }
      } else if (kind === "delete") {
        await undoableDelete({
          title: "Eliminar reporte", message: "Sus gastos volverán a «Por reportar» (no se borran).", confirmText: "Eliminar reporte", doneText: "Reporte eliminado",
          optimistic: () => {
            pendingReports.add(rep.id);
            reportsCache = reportsCache.filter((x) => x.id !== rep.id);
            showListView(); setGTab("reportes");
            renderReportsList(reportsCache); // fuera al instante, sin esperar red
          },
          restore: () => { pendingReports.delete(rep.id); loadExpReports(); },
          execute: async () => { await api(API + "/reports/" + rep.id, {method: "DELETE"}); },
          onDone: () => { pendingReports.delete(rep.id); loadExpReports(); loadGastos(); },
        });
      }
    }));
    $$("#reportDetail [data-del-payment]").forEach((b) => b.addEventListener("click", async () => {
      const payId = b.dataset.delPayment;
      await undoableDelete({
        title: "Quitar pago", message: "Se quitará este pago del reporte.", confirmText: "Quitar pago", doneText: "Pago quitado",
        optimistic: () => {
          pendingPayments.add(payId);
          const row = b.closest(".payment-item"); if (row) row.remove(); // fuera al instante
          openExpReport(rep.id, true);
        },
        restore: () => { pendingPayments.delete(payId); openExpReport(rep.id, true); },
        execute: async () => { await api(API + "/reports/" + rep.id + "/payments/" + payId, {method: "DELETE"}); },
        onDone: () => { pendingPayments.delete(payId); openExpReport(rep.id, true); loadExpReports(); },
      });
    }));
  } catch (e) { toast(e.message, true); }
}
$("#btnBackReports").addEventListener("click", () => { showListView(); setGTab("reportes"); loadExpReports(); });
$("#expPaidForm").addEventListener("submit", async (e) => {
  e.preventDefault(); showErr("paidErr", null);
  try {
    await api(API + "/reports/" + currentExpReport.id + "/payments", {method: "POST", body: {amount: parseFloat($("#payAmount").value), paid_at: $("#paidDate").value, note: $("#paidNote").value.trim()}});
    closeSheet("expPaidSheet"); toast("Pago registrado."); openExpReport(currentExpReport.id, true); loadExpReports(); loadGastos();
  } catch (err) { showErr("paidErr", err); }
});
$("#btnCancelPaid").addEventListener("click", () => closeSheet("expPaidSheet"));
$("#expEditReportForm").addEventListener("submit", async (e) => {
  e.preventDefault(); showErr("erErr", null);
  try {
    await api(API + "/reports/" + editingExpReport.id, {method: "PATCH", body: {title: $("#erTitle").value.trim(), notes: $("#erNotes").value.trim(), period_start: $("#erStart").value, period_end: $("#erEnd").value}});
    closeSheet("expEditReportSheet"); toast("Reporte actualizado."); openExpReport(editingExpReport.id, true); loadExpReports();
  } catch (err) { showErr("erErr", err); }
});
$("#btnCancelEditReport").addEventListener("click", () => closeSheet("expEditReportSheet"));

let candidateCache = [];
function renderCandidates(boxId, totalId, list, preselected) {
  candidateCache = list;
  const box = $("#" + boxId);
  box.innerHTML = list.length ? list.map((e) => {
    const checked = preselected && preselected.has(e.id);
    return '<label class="candidate"><input type="checkbox" data-cand="' + e.id + '"' + (checked || !preselected ? " checked" : "") + '><span class="cand-main"><strong>' + esc(e.description) + '</strong><br><span class="user-meta">' + esc(dmy(e.date)) + (e.vendor ? " · " + esc(e.vendor) : "") + '</span></span><span style="font-weight:800">' + esc(fmtC(e.amount_cents)) + "</span></label>";
  }).join("") : '<p class="hint" style="padding:10px">No hay gastos sin asignar en este periodo.</p>';
  const upd = () => {
    const ids = $$("#" + boxId + " [data-cand]:checked").map((c) => c.dataset.cand);
    const tot = list.filter((e) => ids.includes(e.id)).reduce((s, e) => s + e.amount_cents, 0);
    $("#" + totalId).textContent = ids.length ? ids.length + " gasto(s) · " + fmtC(tot) : "";
  };
  box.querySelectorAll("[data-cand]").forEach((c) => c.addEventListener("change", upd));
  upd();
}
function checkedCandidates(boxId) { return $$("#" + boxId + " [data-cand]:checked").map((c) => c.dataset.cand); }
async function openExpReportSheet(preselectIds) {
  try {
    const r = await api(API + "/expenses?scope=unassigned");
    const list = r.expenses;
    let pre = preselectIds ? new Set(preselectIds) : null;
    if (preselectIds && preselectIds.length) {
      const dates = list.filter((e) => pre.has(e.id)).map((e) => e.date).sort();
      $("#rpStart").value = dates[0] || todayISO().slice(0, 8) + "01";
      $("#rpEnd").value = dates[dates.length - 1] || todayISO();
    } else {
      $("#rpStart").value = todayISO().slice(0, 8) + "01"; $("#rpEnd").value = todayISO();
    }
    $("#rpTitle").value = "";
    const applyPeriod = () => {
      const s = $("#rpStart").value, en = $("#rpEnd").value;
      const filtered = list.filter((e) => (!s || e.date >= s) && (!en || e.date <= en));
      renderCandidates("rpCandidates", "rpTotal", filtered, pre || new Set(filtered.map((e) => e.id)));
    };
    $("#rpStart").onchange = applyPeriod; $("#rpEnd").onchange = applyPeriod;
    applyPeriod();
    showErr("rpErr", null);
    openSheet("expReportSheet");
  } catch (e) { toast(e.message, true); }
}
$("#btnNewExpReport").addEventListener("click", () => openExpReportSheet());
$("#btnCancelExpReport").addEventListener("click", () => closeSheet("expReportSheet"));
$("#expReportForm").addEventListener("submit", async (e) => {
  e.preventDefault(); showErr("rpErr", null);
  const ids = checkedCandidates("rpCandidates");
  if (!ids.length) return showErr("rpErr", new Error("Selecciona al menos un gasto."));
  try {
    const r = await api(API + "/reports", {method: "POST", body: {title: $("#rpTitle").value.trim(), period_start: $("#rpStart").value, period_end: $("#rpEnd").value, expense_ids: ids}});
    closeSheet("expReportSheet"); toast("Reporte creado.");
    selected.clear(); selectMode = false; $("#btnSelectMode").textContent = "Seleccionar"; $("#selectBar").classList.add("hidden");
    loadGastos(); loadExpReports(); openExpReport(r.report.id);
  } catch (err) { showErr("rpErr", err); }
});
async function openAddToReportSheet(rep) {
  try {
    const r = await api(API + "/expenses?scope=unassigned");
    renderCandidates("addCandidates", "addTotal", r.expenses, new Set());
    showErr("addErr", null); openSheet("expAddSheet");
    $("#btnConfirmAdd").onclick = async () => {
      const ids = checkedCandidates("addCandidates");
      if (!ids.length) return showErr("addErr", new Error("Selecciona al menos un gasto."));
      try {
        await api(API + "/reports/" + rep.id + "/add-expenses", {method: "POST", body: {expense_ids: ids}});
        closeSheet("expAddSheet"); toast("Gastos agregados."); openExpReport(rep.id, true); loadGastos();
      } catch (err) { showErr("addErr", err); }
    };
  } catch (e) { toast(e.message, true); }
}
$("#btnCancelAdd").addEventListener("click", () => closeSheet("expAddSheet"));


/* ================= MODULO: navegacion propia e inicio =================
   Este script es independiente del nucleo: su API es /api/modules/gastos,
   el boton Inicio (arriba a la izquierda) vuelve al Home del ERP (/) y
   el tab-bar inferior solo cambia entre Gastos y Reportes. */
const API = "/erp/api/modules/gastos";
let detailOpen = false;
/* ===== Tab-bar dinamico del modulo (mismo bloque que en modules/_template) =====
   Cada modulo declara sus tabs; las secciones llevan data-tab-panel="<id>"
   y el control de escritorio, botones [data-tab-seg="<id>"]. En movil
   manda el tab-bar inferior; al cambiar de tab se muestra su panel. */
let activeTabId = null, moduleTabsCfg = [], tabsOnTab = null;
function renderModuleTabbar() {
  const bar = $("#moduleTabbar");
  if (!bar) return;
  bar.classList.toggle("hidden", !moduleTabsCfg.length);
  bar.innerHTML = moduleTabsCfg.map((t) =>
    '<button type="button" class="nav-btn' + (t.id === activeTabId ? " active" : "") + '" data-mtab="' + esc(t.id) + '">' +
    '<span class="nav-ico">' + icon(t.icon) + "</span><span>" + esc(t.label) + "</span></button>").join("");
}
function setActiveTab(id) {
  activeTabId = id; gTab = id;
  $$("[data-tab-panel]").forEach((p) => p.classList.toggle("hidden", p.dataset.tabPanel !== id));
  $$("[data-tab-seg]").forEach((b) => b.classList.toggle("active", b.dataset.tabSeg === id));
  renderModuleTabbar();
  if (tabsOnTab) tabsOnTab(id);
  updateFab();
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
function showDetailView() {
  detailOpen = true; currentView = "reporte-detalle";
  $("#view-gastos").classList.add("hidden");
  $("#view-report-detail").classList.remove("hidden");
  activeTabId = "reportes"; gTab = "reportes";
  $$("[data-tab-seg]").forEach((b) => b.classList.toggle("active", b.dataset.tabSeg === "reportes"));
  renderModuleTabbar(); updateFab();
  window.scrollTo({top: 0});
}
function showListView() {
  detailOpen = false; currentView = "gastos";
  $("#view-report-detail").classList.add("hidden");
  $("#view-gastos").classList.remove("hidden");
  renderModuleTabbar(); updateFab();
}
function updateFab() {
  const fab = $("#fab");
  let label = "", action = null;
  if (!detailOpen) {
    if (gTab === "gastos") { label = "Nuevo gasto"; action = () => openExpenseSheet(); }
    else { label = "Nuevo reporte"; action = () => openExpReportSheet(); }
  }
  fab.classList.toggle("hidden", !action);
  fab.setAttribute("aria-label", label);
  fab.onclick = action;
}
$("#btnNewExpense").addEventListener("click", () => openExpenseSheet());
$("#btnRefresh").addEventListener("click", () => {
  loadGastos(); loadExpReports();
  if (detailOpen && currentExpReport) openExpReport(currentExpReport.id, true);
});
/* ===== Chat IA global (sheet flotante; este mismo bloque va en el nucleo y en cada modulo) =====
   Requiere en el HTML: #btnAIChatFloat, sheet #aiChatSheet con
   #chatMessages, chips [data-suggest], form #chatForm con #chatInput. */
/* Render Markdown seguro (subconjunto) para mensajes del asistente: escapa primero. */
function renderMarkdown(md) {
  let s = esc(md || "");
  const codes = [];
  s = s.replace(/```(\w*)\n?([\s\S]*?)```/g, (m, lang, code) => {
    codes.push(code);
    return "\u0001CODE" + (codes.length - 1) + "\u0001";
  });
  s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  s = s.replace(/^#{1,4}\s+(.+)$/gm, "<h4>$1</h4>");
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  s = s.replace(/(^|[^_\w])_([^_\n]+)_/g, "$1<em>$2</em>");
  const lines = s.split("\n");
  let out = "", inUl = false, inOl = false;
  const closeLists = () => {
    if (inUl) { out += "</ul>"; inUl = false; }
    if (inOl) { out += "</ol>"; inOl = false; }
  };
  for (const line of lines) {
    const ul = line.match(/^\s*(?:[-*•])\s+(.*)$/);
    const ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (ul) {
      if (inOl) { out += "</ol>"; inOl = false; }
      if (!inUl) { out += "<ul>"; inUl = true; }
      out += "<li>" + ul[1] + "</li>";
    } else if (ol) {
      if (inUl) { out += "</ul>"; inUl = false; }
      if (!inOl) { out += "<ol>"; inOl = true; }
      out += "<li>" + ol[1] + "</li>";
    } else {
      closeLists();
      if (line.trim() === "") out += "";
      else if (line.indexOf("<h4>") === 0 || line.indexOf("\u0001CODE") >= 0) out += line;
      else out += "<p>" + line + "</p>";
    }
  }
  closeLists();
  s = out.replace(/\u0001CODE(\d+)\u0001/g, (m, i) => "<pre><code>" + codes[+i] + "</code></pre>");
  return s;
}
let chatHistory = [];
let aiContinueDepth = 0; /* continuaciones automaticas tras confirmar (tope anti-bucle) */
let aiInFlight = 0, aiUnread = false, aiConvUpdatedAt = "";
function aiSheetOpen() { const bd = $("#aiChatSheet"); return !!(bd && !bd.classList.contains("hidden")); }
function refreshAiFabBadge() {
  const fab = $("#btnAIChatFloat"), badge = $("#aiFabBadge");
  if (!fab) return;
  fab.classList.toggle("working", aiInFlight > 0);
  if (!badge) return;
  const pend = $$("#chatMessages [data-ai-confirm]").length;
  const show = !aiSheetOpen() && (pend > 0 || aiUnread);
  badge.textContent = pend > 0 ? String(pend) : "";
  badge.classList.toggle("hidden", !show);
}
let chatConvId = null;
try { chatConvId = localStorage.getItem("erp-ai-chat-id") || null; } catch (e) {}
try {
  const saved = JSON.parse(localStorage.getItem("erp-ai-chat") || "[]");
  if (Array.isArray(saved)) chatHistory = saved.filter((m) => m && (m.role === "user" || m.role === "assistant") && m.content).slice(-40);
} catch (e) { chatHistory = []; }
function saveChat() {
  try { localStorage.setItem("erp-ai-chat", JSON.stringify(chatHistory.slice(-40))); } catch (e) {}
  clearTimeout(saveChat._t);
  saveChat._t = setTimeout(() => { try { api("/erp/api/ai/history", {method: "POST", body: {messages: chatHistory.slice(-40), conversation_id: chatConvId}, quiet: true}).then((r) => { if (r.conversation_id) { chatConvId = r.conversation_id; try { localStorage.setItem("erp-ai-chat-id", chatConvId); } catch (e) {} }
    if (r.updated_at) { aiConvUpdatedAt = r.updated_at; if (aiSheetOpen()) { try { localStorage.setItem("erp-ai-seen-ts", aiConvUpdatedAt); } catch (e) {} } } }).catch(() => {}); } catch (e) {} }, 800);
}
async function loadChatHistory() {
  try {
    const r = await api("/erp/api/ai/history", {quiet: true});
    if (r.conversation_id) { chatConvId = r.conversation_id; try { localStorage.setItem("erp-ai-chat-id", chatConvId); } catch (e) {} }
    if (r.updated_at) { aiConvUpdatedAt = r.updated_at; if (aiSheetOpen()) { try { localStorage.setItem("erp-ai-seen-ts", aiConvUpdatedAt); } catch (e) {} } }
    aiConvUpdatedAt = r.updated_at || aiConvUpdatedAt;
    try { const _seen = localStorage.getItem("erp-ai-seen-ts") || ""; if (aiConvUpdatedAt && aiConvUpdatedAt > _seen) aiUnread = true; } catch (e) {}
    if (r.messages && r.messages.length) {
      chatHistory = r.messages.filter((m) => m && (m.role === "user" || m.role === "assistant") && m.content).slice(-40);
      try { localStorage.setItem("erp-ai-chat", JSON.stringify(chatHistory)); } catch (e) {}
    } else if (chatHistory.length) {
      saveChat();
    }
  } catch (e) {}
  renderChatHistory();
  try { const rp = await api("/erp/api/ai/pending", {quiet: true}); (rp.pending_actions || []).forEach(renderChatPending); } catch (e) {}
  refreshAiFabBadge();
  updateAIStatusLine();
}
function chatScroll() { const b = $("#chatMessages"); if (b) b.scrollTop = b.scrollHeight; }
function chatScrollBottom() {
  const go = () => chatScroll();
  if (typeof requestAnimationFrame === "function") requestAnimationFrame(go);
  setTimeout(go, 60);
  setTimeout(go, 250);
}
function addChatMsg(role, text, ts) {
  const box = $("#chatMessages");
  const isUser = role === "user";
  const row = document.createElement("div");
  row.className = "chat-row " + (isUser ? "user" : role === "system" ? "system" : "assistant");
  if (!isUser && role !== "system") {
    const av = document.createElement("div");
    av.className = "chat-avatar";
    av.innerHTML = icon("sparkles");
    row.appendChild(av);
  }
  const wrap = document.createElement("div");
  wrap.className = "chat-bubble-wrap";
  const div = document.createElement("div");
  div.className = "chat-msg " + role;
  if (role.indexOf("assistant") === 0 && role.indexOf("typing") < 0) div.innerHTML = renderMarkdown(text); else div.textContent = text;
  wrap.appendChild(div);
  if (ts) {
    const t = document.createElement("div");
    t.className = "chat-time";
    t.textContent = new Date(ts).toLocaleTimeString("es", {hour: "2-digit", minute: "2-digit"});
    wrap.appendChild(t);
  }
  row.appendChild(wrap);
  box.appendChild(row);
  chatScroll();
  return div;
}
const AI_KEY_LABELS = {empleado: "Empleado", nombre: "Nombre", fecha: "Fecha", monto: "Monto", salario: "Salario", tipo: "Tipo", tipo_horas: "Tipo de horas", horas: "Horas", concepto: "Concepto", titulo: "Título", year: "Año", month: "Mes", half: "Quincena", nota: "Nota", descripcion: "Descripción", lugar: "Lugar", cedula: "Cédula", banco: "Banco", cuenta: "Cuenta", puesto: "Puesto", pagada: "Pagada", fecha_ingreso: "Fecha de ingreso", fecha_pago: "Fecha de pago", aus_pagadas: "Ausencia pagada", modulo_id: "Módulo", enabled: "Activado", limite: "Cantidad", provider: "Proveedor", model: "Modelo", ok: "Listo"};
function aiKeyLabel(k) { return AI_KEY_LABELS[k] || String(k).replace(/_/g, " ").replace(/^./, function (c) { return c.toUpperCase(); }); }
function aiFmtValue(v) {
  if (v === null || v === undefined || v === "") return "";
  if (typeof v === "boolean") return v ? "Sí" : "No";
  if (Array.isArray(v)) return v.map(aiFmtValue).filter(Boolean).join(", ");
  if (typeof v === "object") return "";
  const s = String(v);
  return s.length > 120 ? s.slice(0, 117) + "..." : s;
}
function aiDescribeLines(obj) {
  const lines = [];
  if (!obj || typeof obj !== "object") return lines;
  Object.keys(obj).forEach(function (k) {
    const v = obj[k];
    if (v && typeof v === "object" && !Array.isArray(v)) {
      Object.keys(v).forEach(function (sk) {
        const sv = aiFmtValue(v[sk]);
        if (sv) lines.push(aiKeyLabel(k) + " - " + aiKeyLabel(sk) + ": " + sv);
      });
    } else {
      const s = aiFmtValue(v);
      if (s) lines.push(aiKeyLabel(k) + ": " + s);
    }
  });
  return lines;
}
function aiFriendlySummary(result) {
  return aiDescribeLines(result).filter(function (l) { return l.indexOf("Listo:") !== 0; }).join(" - ").slice(0, 300);
}
function renderChatPending(pa) {
  const box = $("#chatMessages");
  const div = document.createElement("div");
  div.className = "chat-pending";
  const _lines = aiDescribeLines(pa.args || {});
  div.innerHTML = "<strong>" + icon("alert") + " Confirmar: " + esc(pa.label) + "</strong>" +
    '<p class="chat-pending-q">¿Quieres que ejecute esta acción?</p>' +
    (_lines.length ? '<div class="chat-pending-detail">' + _lines.map(function (l) { return '<div class="chat-pending-row">' + esc(l) + "</div>"; }).join("") + "</div>" : "") +
    '<div style="display:flex;gap:10px;justify-content:flex-end"><button type="button" class="btn-ghost btn-sm" data-ai-cancel="' + esc(pa.token) + '">Cancelar</button>' +
    '<button type="button" class="btn-primary btn-sm" data-ai-confirm="' + esc(pa.token) + '">Sí, ejecutar</button></div>';
  box.appendChild(div);
  chatScroll();
  return div;
}
function renderChatHistory() {
  const box = $("#chatMessages");
  if (!box) return;
  const _pend = $$("#chatMessages .chat-pending");
  const _trows = $$("#chatMessages .chat-row").filter((r) => r.querySelector(".chat-msg.typing"));
  box.innerHTML = "";
  if (!chatHistory.length) {
    box.innerHTML = '<div class="empty" style="align-self:stretch"><p>Hola, soy el asistente del ERP.</p><p>Puedo consultar tus módulos y, con tu confirmación, crear gastos o empleados, activar módulos y más.</p></div>';
  } else {
    chatHistory.forEach((m) => addChatMsg(m.role, m.content, m.ts));
  }
  _pend.forEach((p) => box.appendChild(p));
  _trows.forEach((r) => box.appendChild(r));
}
async function sendChat(text) {
  text = (text || "").trim();
  aiContinueDepth = 0;
  if (!text) return;
  addChatMsg("user", text);
  chatHistory.push({role: "user", content: text, ts: Date.now()});
  saveChat();
  const typing = addChatMsg("assistant typing", ""); aiInFlight++; refreshAiFabBadge(); typing.innerHTML = '<span class="typing-dots" aria-label="Escribiendo"><span></span><span></span><span></span></span>';
  try {
    const r = await api("/erp/api/ai/chat", {method: "POST", body: {messages: chatHistory}, quiet: true});
    const _trow = typing.closest ? typing.closest(".chat-row") : null; typing.remove(); if (_trow) _trow.remove();
    if (r.reply) {
      addChatMsg("assistant", r.reply);
      chatHistory.push({role: "assistant", content: r.reply, ts: Date.now()});
    }
    (r.pending_actions && r.pending_actions.length ? r.pending_actions : (r.pending_action ? [r.pending_action] : [])).forEach(renderChatPending);
    if (r.conversation_id) { chatConvId = r.conversation_id; try { localStorage.setItem("erp-ai-chat-id", chatConvId); } catch (e) {} }
    if (r.updated_at) { aiConvUpdatedAt = r.updated_at; if (aiSheetOpen()) { try { localStorage.setItem("erp-ai-seen-ts", aiConvUpdatedAt); } catch (e) {} } }
    saveChat();
  } catch (e) {
    const _trow = typing.closest ? typing.closest(".chat-row") : null; typing.remove(); if (_trow) _trow.remove();
    if (e.data && e.data.code === "ai_not_configured") {
      const div = addChatMsg("system", e.message);
      const b = document.createElement("button");
      b.type = "button"; b.className = "btn-primary btn-sm"; b.textContent = "Configurar IA";
      b.style.marginTop = "8px";
      b.addEventListener("click", () => { location.href = "/?view=cuenta"; });
      div.appendChild(document.createElement("br"));
      div.appendChild(b);
    } else {
      addChatMsg("system", "Error: " + e.message);
    }
  }
  aiInFlight = Math.max(0, aiInFlight - 1); if (!aiSheetOpen()) aiUnread = true; refreshAiFabBadge();
  chatScroll();
}
function openAIChat() {
  renderChatHistory(); openSheet("aiChatSheet"); chatScrollBottom();
  aiUnread = false;
  try { if (aiConvUpdatedAt) localStorage.setItem("erp-ai-seen-ts", aiConvUpdatedAt); } catch (e) {}
  refreshAiFabBadge();
}

async function newChatConversation() {
  if (!chatHistory.length && !chatConvId) { toast("Ya estás en un chat nuevo."); return; }
  if (chatHistory.length && !(await confirmDialog({title: "Nueva conversación", message: "Se borrará el historial de esta conversación en tu cuenta.", confirmText: "Nueva conversación", danger: true}))) return;
  const oldId = chatConvId;
  chatHistory = [];
  chatConvId = null;
  try { localStorage.removeItem("erp-ai-chat"); localStorage.removeItem("erp-ai-chat-id"); } catch (e) {}
  try { await api("/erp/api/ai/history", {method: "DELETE", body: {conversation_id: oldId}, quiet: true}); } catch (e) {}
  renderChatHistory();
  const hp = $("#chatHistoryPanel");
  if (hp) hp.classList.add("hidden");
  chatScroll();
}
async function renderChatHistoryList() {
  const list = $("#chatHistoryList");
  if (!list) return;
  try {
    const r = await api("/erp/api/ai/conversations", {quiet: true});
    list.innerHTML = (r.conversations || []).length ? r.conversations.map((c) =>
      '<div class="chat-history-item' + (c.id === chatConvId ? " active" : "") + '" data-chat-open="' + esc(c.id) + '" role="button" tabindex="0"><span class="chi-title">' + esc(c.title || "Conversación") + '</span><span class="chi-meta">' + esc(c.count || 0) + ' msgs</span><button type="button" class="btn-mini danger" data-chat-del="' + esc(c.id) + '" aria-label="Borrar conversación">' + icon("trash") + "</button></div>").join("")
      : '<p class="hint">Sin conversaciones anteriores.</p>';
  } catch (e) {
    list.innerHTML = '<p class="hint">No se pudo cargar el historial.</p>';
    return;
  }
  list.querySelectorAll("[data-chat-del]").forEach((b) => b.addEventListener("click", async (ev) => {
    ev.stopPropagation();
    try { await api("/erp/api/ai/conversations/" + b.dataset.chatDel, {method: "DELETE", quiet: true}); } catch (e) {}
    if (b.dataset.chatDel === chatConvId) {
      chatConvId = null;
      chatHistory = [];
      try { localStorage.removeItem("erp-ai-chat"); localStorage.removeItem("erp-ai-chat-id"); } catch (e) {}
      renderChatHistory();
    }
    renderChatHistoryList();
  }));
  list.querySelectorAll("[data-chat-open]").forEach((el) => el.addEventListener("click", async () => {
    try {
      const r = await api("/erp/api/ai/conversations/" + el.dataset.chatOpen, {quiet: true});
      chatHistory = (r.messages || []).slice(-40);
      chatConvId = r.id;
      try { localStorage.setItem("erp-ai-chat", JSON.stringify(chatHistory)); localStorage.setItem("erp-ai-chat-id", chatConvId); } catch (e) {}
      renderChatHistory();
      const hp = $("#chatHistoryPanel");
      if (hp) hp.classList.add("hidden");
      chatScrollBottom();
    } catch (e) { toast(e.message, true); }
  }));
}
async function updateAIStatusLine() {
  const el = $("#aiStatusLine");
  if (!el) return;
  try {
    const r = await api("/erp/api/ai/settings", {quiet: true});
    const prov = ((r.providers || {})[r.provider] || {}).label || r.provider;
    el.textContent = r.configured ? prov + " · " + r.model : "Sin configurar";
  } catch (e) { el.textContent = "En línea"; }
}
async function continueAIChat(label) {
  if (aiContinueDepth >= 5) return;
  aiContinueDepth++;
  const typing = addChatMsg("assistant typing", ""); aiInFlight++; refreshAiFabBadge(); typing.innerHTML = '<span class="typing-dots" aria-label="Escribiendo"><span></span><span></span><span></span></span>';
  const sysMsg = {role: "user", content: "[Sistema: la acción \"" + label + "\" ya fue confirmada y ejecutada por el usuario. Si la petición original aún tenía acciones pendientes, hazlas ahora (las de escritura volverán a pedir confirmación). No repitas la acción ya ejecutada. Si ya terminaste todo, responde con un resumen breve.]"};
  try {
    const r = await api("/erp/api/ai/chat", {method: "POST", body: {messages: chatHistory.concat([sysMsg])}, quiet: true});
    const _trow = typing.closest ? typing.closest(".chat-row") : null; typing.remove(); if (_trow) _trow.remove();
    if (r.reply) { addChatMsg("assistant", r.reply); chatHistory.push({role: "assistant", content: r.reply, ts: Date.now()}); }
    (r.pending_actions && r.pending_actions.length ? r.pending_actions : (r.pending_action ? [r.pending_action] : [])).forEach(renderChatPending);
    if (r.conversation_id) { chatConvId = r.conversation_id; try { localStorage.setItem("erp-ai-chat-id", chatConvId); } catch (e) {} }
    if (r.updated_at) { aiConvUpdatedAt = r.updated_at; if (aiSheetOpen()) { try { localStorage.setItem("erp-ai-seen-ts", aiConvUpdatedAt); } catch (e) {} } }
    saveChat();
  } catch (e) { const _trow = typing.closest ? typing.closest(".chat-row") : null; typing.remove(); if (_trow) _trow.remove(); }
  aiInFlight = Math.max(0, aiInFlight - 1); if (!aiSheetOpen()) aiUnread = true; refreshAiFabBadge();
}
function initAIChat() {
  if (!$("#chatMessages")) return;
  renderChatHistory();
  loadChatHistory();
  $("#chatMessages").addEventListener("click", async (e) => {
    const confirmBtn = e.target.closest("[data-ai-confirm]");
    const cancelBtn = e.target.closest("[data-ai-cancel]");
    if (confirmBtn) {
      const card = confirmBtn.closest(".chat-pending");
      confirmBtn.disabled = true;
      try {
        const r = await api("/erp/api/ai/confirm", {method: "POST", body: {token: confirmBtn.dataset.aiConfirm}, quiet: true});
        const summary = aiFriendlySummary(r.result);
        card.innerHTML = "<strong>" + icon("check") + " " + esc(r.label || "Acción") + " ejecutada.</strong>" +
          (summary ? '<div class="chat-pending-row">' + esc(summary) + "</div>" : "");
        chatHistory.push({role: "assistant", content: (r.label || "Acción") + " ejecutada." + (summary ? " " + summary : "")});
        saveChat();
        if (!$$("#chatMessages [data-ai-confirm]").length) continueAIChat(r.label || r.tool || "la acción");
        refreshAiFabBadge();
      } catch (err) {
        card.innerHTML = "<strong>Error al ejecutar:</strong> " + esc(err.message) + ' <button type="button" class="btn-ghost btn-sm" data-ai-dismiss>Cerrar</button>';
      }
      return;
    }
    if (cancelBtn) {
      try { await api("/erp/api/ai/cancel", {method: "POST", body: {token: cancelBtn.dataset.aiCancel}, quiet: true}); } catch (err) {}
      const card = cancelBtn.closest(".chat-pending");
      if (card) card.innerHTML = "<strong>Acción cancelada.</strong>";
      chatHistory.push({role: "assistant", content: "La acción propuesta fue cancelada por el usuario."});
      refreshAiFabBadge();
      saveChat();
    }
    const dismiss = e.target.closest("[data-ai-dismiss]");
    if (dismiss) { const card = dismiss.closest(".chat-pending"); if (card) card.remove(); }
  });
  const form = $("#chatForm");
  if (form) form.addEventListener("submit", (e) => {
    e.preventDefault();
    const v = $("#chatInput").value;
    $("#chatInput").value = "";
    sendChat(v);
  });
  $$("[data-suggest]").forEach((b) => b.addEventListener("click", () => sendChat(b.dataset.suggest)));
  const suggPanel = $("#chatSuggests"), suggBtn = $("#btnSuggests");
  if (suggBtn && suggPanel) suggBtn.addEventListener("click", () => {
    const nowHidden = suggPanel.classList.toggle("hidden");
    suggBtn.setAttribute("aria-expanded", String(!nowHidden));
  });
  const chatInputEl = $("#chatInput");
  if (chatInputEl) chatInputEl.addEventListener("input", () => {
    if (chatInputEl.value && suggPanel && !suggPanel.classList.contains("hidden")) {
      suggPanel.classList.add("hidden");
      if (suggBtn) suggBtn.setAttribute("aria-expanded", "false");
    }
  });
  const clearBtn = $("#btnClearChat");
  if (clearBtn) clearBtn.addEventListener("click", () => newChatConversation());
  const histBtn = $("#btnChatHistory"), histPanel = $("#chatHistoryPanel");
  if (histBtn && histPanel) histBtn.addEventListener("click", async () => {
    const willOpen = histPanel.classList.contains("hidden");
    histPanel.classList.toggle("hidden", !willOpen);
    if (willOpen) renderChatHistoryList();
  });
  const closeHistBtn = $("#btnCloseHistory");
  if (closeHistBtn) closeHistBtn.addEventListener("click", () => { if (histPanel) histPanel.classList.add("hidden"); });
  const newChatBtn = $("#btnNewChatTop");
  if (newChatBtn) newChatBtn.addEventListener("click", () => newChatConversation());
  const open = () => openAIChat();
  const fab = $("#btnAIChatFloat");
  if (fab) fab.addEventListener("click", open);
  const top = $("#btnAIChat");
  if (top) top.addEventListener("click", open);
}
initAIChat();
(async function initModule() {
  try {
    const r = await api("/erp/api/me");
    me = r.user; currency = r.currency || "RD$";
    $("#btnAvatar").textContent = ((me.name || me.username || "?").trim().charAt(0) || "?").toUpperCase();
  } catch (e) {
    location.href = "/erp/"; return;
  }
  initModuleTabs({
    tabs: [
      {id: "gastos", label: "Gastos", icon: "receipt", go: () => { showListView(); setActiveTab("gastos"); loadGastos(); }},
      {id: "reportes", label: "Reportes", icon: "file", go: () => { showListView(); setActiveTab("reportes"); }},
    ],
    onTab: (id) => { if (id === "reportes") loadExpReports(); },
  });
  const _bp = new URLSearchParams(location.search);
  if (_bp.get("accion") === "buscar" && _bp.get("q")) {
    $("#searchInput").value = _bp.get("q");
    gSearch = _bp.get("q");
  }
  try { await Promise.all([loadGastos(), loadExpReports()]); }
  finally { const sk = $("#moduleSkeleton"); if (sk) sk.remove(); }
  document.addEventListener("click", (e) => { if (!e.target.closest(".export-wrap")) closeMenus(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeMenus(); });
  /* Atajos del Home (long-press): ?accion=nuevo-gasto|nuevo-reporte|reportes */
  const accion = new URLSearchParams(location.search).get("accion") || "";
  if (accion === "nuevo-gasto") setTimeout(() => openExpenseSheet(), 350);
  else if (accion === "nuevo-reporte") setTimeout(() => { setGTab("reportes"); openExpReportSheet(); }, 350);
  else if (accion === "reportes") setTimeout(() => setGTab("reportes"), 150);
})();
