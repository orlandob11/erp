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
const API = "/erp/api/modules/impuestos";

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

/* ---------- api (con indicadores) ---------- */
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
    if (!res.ok) { const err = new Error((data && data.error) || ("Error " + res.status)); err.status = res.status; err.data = data; throw err; }
    return data;
  } finally {
    loadingEnd(opts.quiet);
  }
}

/* ---------- toast (con accion opcional estilo Deshacer) ----------
   toast("Guardado") | toast("Error", true) |
   toast("Gasto eliminado", {actionLabel:"Deshacer", onAction:fn, ms:6000}) */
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
function resetSheetTransform(backdrop, keepExpanded) {
  const sheet = backdrop.querySelector(".sheet");
  if (!sheet) return;
  sheet.style.transition = ""; sheet.style.transform = "";
  sheet.classList.remove("dragging");
  if (!keepExpanded) sheet.classList.remove("expanded");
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
    '<span class="nav-ico">' + icon(t.icon) + "</span><span>" + esc(t.label) + "</span></button>").join("");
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


/* =====================================================================
   IMPUESTOS · Submodulo 606 (Compras DGII)
   Portado de la app original 606-v2 (formularios, reglas RNC, escaneo,
   importacion/exportacion, Datos 606 masivos) adaptado al ERP:
   sesion/membresias/BD por tenant del nucleo, guardarraíl 409 por
   updated_at, colaboracion en vivo por SSE y cola offline.
   ===================================================================== */
let me = null, currency = "RD$", companyName = "";
let meta = null;              // settings + catalogos DGII
let reportsCache = [];
let currentReport = null;     // reporte abierto (con records)
let searchQ = "";
let selected = new Set();
let editingId = "";
let addingRow = false;
let lastExentoIdx = -1, lastRetIdx = -1;
let lastCheckedIdx = -1;
const pendingDeleteIds = new Set();
let editingRecord = null;     // registro abriendo en el form (o null = nuevo)
let detailRecord = null;
let exportTarget = null;      // {reportId, ids|null}
let reportActionId = "";
const MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
const EXTRA_FIELDS = [
  {key: "subtotal", label: "Subtotal (base gravable)", type: "number"},
  {key: "itbis", label: "ITBIS", type: "number"},
  {key: "ncf_modificado", label: "NCF ó Documento Modificado", type: "text"},
  {key: "tipo_id", label: "Tipo Id", type: "select", opts: "tipo_id_opciones"},
  {key: "tipo_bien", label: "Tipo de Bienes/Servicios", type: "select", opts: "tipo_bien_opciones"},
  {key: "forma_pago", label: "Forma de Pago", type: "select", opts: "forma_pago_opciones"},
  {key: "monto_servicios", label: "Monto Facturado en Servicios", type: "number"},
  {key: "monto_bienes", label: "Monto Facturado en Bienes", type: "number"},
  {key: "itbis_retenido", label: "ITBIS Retenido", type: "number"},
  {key: "itbis_proporcional", label: "ITBIS sujeto a Proporcionalidad (Art. 349)", type: "number"},
  {key: "itbis_costo", label: "ITBIS llevado al Costo", type: "number"},
  {key: "itbis_percibido", label: "ITBIS percibido en compras", type: "number"},
  {key: "tipo_retencion_isr", label: "Tipo de Retención en ISR", type: "select", opts: "tipo_retencion_isr_opciones"},
  {key: "monto_retencion_renta", label: "Monto Retención Renta", type: "number"},
  {key: "isr_percibido", label: "ISR Percibido en compras", type: "number"},
  {key: "isc", label: "Impuesto Selectivo al Consumo", type: "number"},
  {key: "otros_impuestos", label: "Otros Impuesto/Tasas", type: "number"},
  {key: "propina_legal", label: "Monto Propina Legal", type: "number"},
  {key: "codigo_seguridad", label: "Código Seguridad", type: "text"},
];
const IMPORT_FIELDS = [
  {key: "rnc_emisor", label: "RNC Emisor"},
  {key: "encf", label: "e-NCF"},
  {key: "fecha", label: "Fecha Emisión"},
  {key: "monto_total", label: "Monto Total"},
  {key: "itbis", label: "ITBIS"},
  {key: "exento", label: "Exento"},
  {key: "itbis_retenido", label: "ITBIS Retenido"},
  {key: "fecha_firma", label: "Fecha Firma"},
  {key: "codigo_seguridad", label: "Código Seguridad"},
  {key: "rnc_comprador", label: "RNC Comprador"},
];

function fmtN(n) { return (Number(n) || 0).toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2}); }
function money(n) { return currency + " " + fmtN(n); }
function digitsOnly(v) { return String(v || "").replace(/\D/g, ""); }
function periodLabel(p) {
  p = String(p || "");
  return /^\d{6}$/.test(p) ? MESES[Number(p.slice(4, 6)) - 1] + " " + p.slice(0, 4) : (p || "Sin periodo");
}
function periodShort(p) {
  p = String(p || "");
  return /^\d{6}$/.test(p) ? p.slice(0, 4) + "-" + p.slice(4) : (p || "—");
}
function isE41(encf) { return /^E41/i.test(String(encf || "").trim()); }
function checkRncRule(encf, rncEmisor) {
  const rnc = digitsOnly(rncEmisor);
  const company = digitsOnly(meta && meta.settings ? meta.settings.tax_id : "");
  const valid = rnc.length === 9 || rnc.length === 11;
  if (isE41(encf)) {
    if (!valid || (company && rnc === company)) return {status: "ask-cedula"};
    return {status: "ok"};
  }
  if (company && rnc === company && !/^E43/i.test(String(encf || ""))) {
    return {status: "blocked", message: "El RNC emisor coincide con el de tu empresa (" + company + "). No permitido."};
  }
  return {status: "ok"};
}
function effectiveSubtotal(r) {
  if (r.subtotal !== null && r.subtotal !== undefined) return Number(r.subtotal) || 0;
  return (Number(r.monto_total) || 0) - (Number(r.itbis) || 0);
}
function currentPeriod() {
  const d = new Date();
  return d.getFullYear() + String(d.getMonth() + 1).padStart(2, "0");
}
function copyText(txt) {
  const done = () => toast("Texto copiado.");
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(String(txt)).then(done, () => fallbackCopy(txt, done));
  } else fallbackCopy(txt, done);
}
function fallbackCopy(txt, done) {
  const ta = document.createElement("textarea");
  ta.value = txt; ta.style.position = "fixed"; ta.style.opacity = "0";
  document.body.appendChild(ta); ta.select();
  try { document.execCommand("copy"); done(); } catch (e) { toast("No se pudo copiar.", true); }
  ta.remove();
}
async function downloadBlob(url, fallbackName) {
  const res = await fetch(url, {headers: {"X-ERP-Request": "1"}, credentials: "same-origin"});
  if (!res.ok) {
    let msg = "Error " + res.status;
    try { const d = await res.json(); if (d && d.error) msg = d.error; } catch (e) {}
    throw new Error(msg);
  }
  const blob = await res.blob();
  let name = fallbackName;
  const cd = res.headers.get("Content-Disposition") || "";
  const mm = cd.match(/filename="([^"]+)"/);
  if (mm) name = mm[1];
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function exportFilename(fmt) {
  const base = currentReport && currentReport.period ? currentReport.period : "606";
  return base + "_606_" + todayISO() + "." + fmt;
}
async function doExport(fmt, reportId, ids) {
  if (!reportId) { toast("Selecciona un reporte primero.", true); return; }
  let url = API + "/606/reports/" + reportId + "/export?fmt=" + fmt;
  if (ids && ids.length) url += "&ids=" + encodeURIComponent(ids.join(","));
  try {
    await downloadBlob(url, exportFilename(fmt));
    toast("Archivo 606 generado (" + fmt.toUpperCase() + ").");
  } catch (e) { toast(e.message, true); }
}

/* ---------- cola offline (mutaciones de registros) ---------- */
function loadQueue() {
  try { return JSON.parse(localStorage.getItem("f606-pending") || "[]"); } catch (e) { return []; }
}
function saveQueue(q) { try { localStorage.setItem("f606-pending", JSON.stringify(q)); } catch (e) {} renderOfflineBar(); }
function enqueueOp(op) { const q = loadQueue(); q.push(op); saveQueue(q); }
function renderOfflineBar() {
  const bar = $("#offlineBar"); if (!bar) return;
  const q = loadQueue();
  if (!q.length && navigator.onLine) { bar.classList.add("hidden"); return; }
  bar.classList.remove("hidden");
  bar.innerHTML = "<span>" + (navigator.onLine ? (q.length + " cambio(s) en cola por sincronizar") : "Sin conexión: los cambios se guardan en cola") + "</span>" +
    (q.length ? '<button type="button" class="btn-ghost btn-sm" id="btnFlushQueue">Sincronizar ahora</button>' : "");
  const b = $("#btnFlushQueue");
  if (b) b.addEventListener("click", flushQueue);
}
function isNetworkErr(e) { return !e || e.status === undefined; }
async function execQueuedOp(op) {
  if (op.kind === "create") return api(API + "/606/reports/" + op.report_id + "/records", {method: "POST", body: op.payload, quiet: true});
  if (op.kind === "update") return api(API + "/606/records/" + op.id, {method: "PATCH", body: op.payload, quiet: true});
  if (op.kind === "delete") return api(API + "/606/records/" + op.id, {method: "DELETE", quiet: true});
  throw new Error("operacion desconocida");
}
async function flushQueue() {
  let q = loadQueue();
  if (!q.length) { renderOfflineBar(); return; }
  let ok = 0, conflicts = 0;
  const rest = [];
  for (let i = 0; i < q.length; i++) {
    try { await execQueuedOp(q[i]); ok++; }
    catch (e) {
      if (isNetworkErr(e)) { rest.push.apply(rest, q.slice(i)); break; }
      if (e.status === 409) { conflicts++; continue; }
      conflicts++;
    }
  }
  saveQueue(rest);
  if (ok) toast("Cola sincronizada: " + ok + " cambio(s).");
  if (conflicts) toast(conflicts + " cambio(s) no se pudieron aplicar (conflicto al sincronizar).", true);
  if (ok || conflicts) await reloadCurrent();
}
async function apiOrQueue(op, directFn) {
  try { return {res: await directFn(), queued: false}; }
  catch (e) {
    if (isNetworkErr(e)) {
      enqueueOp(op);
      return {res: null, queued: true};
    }
    throw e;
  }
}

/* ---------- carga de datos ---------- */
async function loadMeta() {
  const r = await api(API + "/606/meta");
  meta = r;
  fillCatalogSelects();
}
function fillCatalogSelects() {
  const put = (id, opts, first) => {
    const el = $("#" + id); if (!el) return;
    el.innerHTML = (first ? '<option value="">' + esc(first) + "</option>" : "") +
      (opts || []).map((o) => '<option value="' + esc(o) + '">' + esc(o) + "</option>").join("");
  };
  put("rf-tipo_bien", meta.tipo_bien_opciones);
  put("rf-forma_pago", meta.forma_pago_opciones);
  put("rf-tipo_id", meta.tipo_id_opciones);
  put("rf-tipo_retencion_isr", meta.tipo_retencion_isr_opciones, "— Sin retención —");
  const tb = $("#rf-tipo_bien"); if (tb) tb.value = meta.tipo_bien_default;
  const fp = $("#rf-forma_pago"); if (fp) fp.value = meta.forma_pago_default;
}
async function loadReports() {
  const r = await api(API + "/606/reports");
  reportsCache = r.reports || [];
  renderReportsList();
}
function pickInitialReport() {
  const params = new URLSearchParams(location.search);
  const want = params.get("reporte") || params.get("report") || "";
  if (want) {
    const found = reportsCache.find((r) => r.id === want || r.period === want || r.name === want);
    if (found) return found.id;
  }
  try {
    const saved = localStorage.getItem("f606-current-id");
    if (saved && reportsCache.some((r) => r.id === saved)) return saved;
  } catch (e) {}
  const cur = reportsCache.find((r) => r.period === currentPeriod());
  if (cur) return cur.id;
  return reportsCache.length ? reportsCache[0].id : "";
}
async function openReport(id, keepTab, silentUrl) {
  if (!id) {
    currentReport = null;
    renderSummary(); renderRecords(); updateReportTitle(); renderHubSub();
    return;
  }
  const r = await api(API + "/606/reports/" + id);
  currentReport = r;
  try { localStorage.setItem("f606-current-id", id); } catch (e) {}
  if (!silentUrl) pushReportUrl(r);
  updateReportTitle(); renderSummary(); renderRecords(); renderHubSub();
  if (!keepTab) { setActiveTab("606"); show606Detail(); }
}
async function reloadCurrent() {
  await loadReports();
  if (currentReport) await openReport(currentReport.id, true);
}
function updateReportTitle() {
  const el = $("#currentReportTitle");
  if (currentReport) el.textContent = "606 · " + periodShort(currentReport.period);
  else el.textContent = "606 · Sin reporte";
}
function pushReportUrl(r) {
  const url = new URL(location.href);
  url.searchParams.set("reporte", r.period || r.id);
  url.searchParams.set("seccion", "606");
  url.searchParams.delete("report");
  history.pushState({reporte: url.searchParams.get("reporte")}, "", url.toString());
}
/* Hub de submódulos: la entrada del modulo muestra las declaraciones y
   el 606 se abre desde su tarjeta (o con ?seccion=606 / acciones directas). */
function renderHubSub() {
  const el = $("#hub606Sub");
  if (!el) return;
  const per = currentPeriod();
  const rep = reportsCache.find((r) => r.period === per) || (currentReport && currentReport.period === per ? currentReport : null);
  if (!reportsCache.length && !currentReport) { el.textContent = "Sin reportes todavía"; return; }
  if (rep) {
    const cnt = rep.count !== undefined && rep.count !== null ? rep.count : (rep.records ? rep.records.length : 0);
    const tot = rep.total !== undefined && rep.total !== null ? rep.total : 0;
    el.textContent = cnt + " factura(s) · " + money(tot) + " · " + periodLabel(per);
  } else if (currentReport) {
    const cnt = currentReport.records ? currentReport.records.length : (currentReport.count || 0);
    const tot = currentReport.records ? currentReport.records.reduce((sm, x) => sm + (Number(x.monto_total) || 0), 0) : (currentReport.total || 0);
    el.textContent = cnt + " factura(s) · " + money(tot) + " · " + periodLabel(currentReport.period);
  } else el.textContent = "Compras DGII · toca para abrir";
}
function updateFabVisibility() {
  const fab = $("#btnAddRecordFab");
  if (!fab) return;
  const in606 = activeTabId === "606";
  const detailVisible = in606 && $("#view606Detail") && !$("#view606Detail").classList.contains("hidden");
  fab.classList.toggle("hidden", !in606);
  const label = detailVisible ? "Nueva factura" : "Nuevo reporte";
  fab.setAttribute("aria-label", label);
  fab.title = label;
}
function show606List() {
  const list = $("#view606Reports"), det = $("#view606Detail");
  if (list) list.classList.remove("hidden");
  if (det) det.classList.add("hidden");
  renderReportsList();
  updateFabVisibility();
}
function show606Detail() {
  const list = $("#view606Reports"), det = $("#view606Detail");
  if (list) list.classList.add("hidden");
  if (det) det.classList.remove("hidden");
  updateFabVisibility();
}
function goHub() {
  setActiveTab("inicio");
  const url = new URL(location.href);
  if (url.searchParams.get("seccion")) {
    url.searchParams.delete("seccion");
    history.pushState({seccion: ""}, "", url.toString());
  }
}
function goTo606() {
  setActiveTab("606");
  show606List();
  const url = new URL(location.href);
  if (url.searchParams.get("seccion") !== "606") {
    url.searchParams.set("seccion", "606");
    history.pushState({seccion: "606"}, "", url.toString());
  }
}
function totals() {
  const recs = visibleRecords();
  let total = 0, itbis = 0, base = 0;
  recs.forEach((r) => {
    total += Number(r.monto_total) || 0;
    itbis += r.exento ? 0 : (Number(r.itbis) || 0);
    base += effectiveSubtotal(r);
  });
  return {count: recs.length, total: total, itbis: itbis, base: base};
}
function renderSummary() {
  const box = $("#summaryCards"); if (!box) return;
  const t = totals();
  box.innerHTML =
    '<div class="sum-card"><span class="sum-label">Facturas</span><span class="sum-amount">' + t.count + '</span><span class="sum-sub">' + esc(currentReport ? periodLabel(currentReport.period) : "") + "</span></div>" +
    '<div class="sum-card"><span class="sum-label">Total facturado</span><span class="sum-amount">' + esc(money(t.total)) + "</span></div>" +
    '<div class="sum-card ok"><span class="sum-label">ITBIS facturado</span><span class="sum-amount">' + esc(money(t.itbis)) + "</span></div>" +
    '<div class="sum-card warn"><span class="sum-label">Base gravable</span><span class="sum-amount">' + esc(money(t.base)) + "</span></div>";
}
function visibleRecords() {
  if (!currentReport || !currentReport.records) return [];
  let list = currentReport.records.filter((r) => !pendingDeleteIds.has(r.id));
  if (searchQ) {
    const q = searchQ.toLowerCase();
    list = list.filter((r) => String(r.encf || "").toLowerCase().indexOf(q) > -1 ||
      String(r.rnc_emisor || "").indexOf(q) > -1 || String(r.rnc_comprador || "").indexOf(q) > -1);
  }
  return list;
}
function tipoBienShort(s) {
  s = String(s || "");
  const m = s.match(/^\d{2}/);
  return m ? m[0] : (s.split(" ")[0] || "");
}
function invoiceRowHTML(r, idx) {
  const sel = selected.has(r.id);
  const warn = !!(meta && meta.settings && digitsOnly(meta.settings.tax_id) && digitsOnly(r.rnc_emisor) === digitsOnly(meta.settings.tax_id) && !/^E43/i.test(r.encf || ""));
  const cls = (sel ? " selected" : "") + (warn ? " rnc-warn-row" : "");
  const numTd = '<td class="idx">' + (idx + 1) + "</td>";
  if (editingId === r.id) {
    return '<tr data-id="' + esc(r.id) + '" data-idx="' + idx + '" class="editing' + cls + '">' +
      '<td class="c"><input type="checkbox" disabled' + (sel ? " checked" : "") + "></td>" + numTd +
      '<td class="edit-input"><input data-field="rnc_emisor" inputmode="numeric" maxlength="11" value="' + esc(r.rnc_emisor) + '"></td>' +
      '<td class="edit-input"><input data-field="encf" maxlength="13" value="' + esc(r.encf) + '"></td>' +
      '<td class="edit-input"><input data-field="fecha" value="' + esc(r.fecha_display || r.fecha || "") + '" placeholder="DD/MM/AAAA"></td>' +
      '<td class="edit-input"><input data-field="monto_total" inputmode="decimal" style="text-align:right" value="' + esc(r.monto_total) + '"></td>' +
      '<td class="edit-input"><input data-field="itbis" inputmode="decimal" style="text-align:right" value="' + esc(r.exento ? 0 : r.itbis) + '"></td>' +
      '<td class="num" data-subtotal-cell style="color:var(--ink-soft)">' + esc(money(effectiveSubtotal(r))) + "</td>" +
      '<td class="c"><input type="checkbox" data-field="exento"' + (r.exento ? " checked" : "") + "></td>" +
      '<td class="c"><input type="checkbox" data-field="retencion"' + (r.itbis_retenido !== null && r.itbis_retenido !== undefined ? " checked" : "") + "></td>" +
      '<td><div class="row-actions"><button type="button" class="btn-primary btn-sm" data-save-edit="' + esc(r.id) + '">Guardar</button>' +
      '<button type="button" class="btn-ghost btn-sm" data-cancel-edit>Cancelar</button></div></td></tr>';
  }
  return '<tr data-id="' + esc(r.id) + '" data-idx="' + idx + '"' + (cls ? ' class="' + cls.trim() + '"' : "") + ">" +
    '<td class="c"><input type="checkbox" data-cb="' + esc(r.id) + '" data-idx="' + idx + '"' + (sel ? " checked" : "") + "></td>" + numTd +
    "<td>" + esc(r.rnc_emisor || "—") + "</td>" +
    "<td>" + esc(r.encf || "s/N") + "</td>" +
    "<td>" + esc(r.fecha_display || "") + "</td>" +
    '<td class="num">' + esc(money(r.monto_total)) + "</td>" +
    '<td class="num">' + esc(money(r.exento ? 0 : r.itbis)) + "</td>" +
    '<td class="num" style="color:var(--ink-soft)">' + esc(money(effectiveSubtotal(r))) + "</td>" +
    '<td class="c"><input type="checkbox" data-ex="' + esc(r.id) + '" data-idx="' + idx + '" title="Exento"' + (r.exento ? " checked" : "") + "></td>" +
    '<td class="c"><input type="checkbox" data-ret="' + esc(r.id) + '" data-idx="' + idx + '" title="Retención de ITBIS"' + (r.itbis_retenido !== null && r.itbis_retenido !== undefined ? " checked" : "") + "></td>" +
    '<td><div class="row-actions">' +
    '<button type="button" class="icon-btn" data-quick="' + esc(r.id) + '" aria-label="Edición rápida" title="Edición rápida">' + icon("edit") + "</button>" +
    '<button type="button" class="icon-btn" data-rec-menu="' + esc(r.id) + '" aria-label="Acciones" title="Acciones"><svg class="ico" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="12" cy="5" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="12" cy="19" r="1.8"/></svg></button>' +
    "</div></td></tr>";
}
function renderRecords() {
  const body = $("#invTableBody");
  if (!body) return;
  const recs = visibleRecords();
  if (currentReport && currentReport.records) {
    const ids = new Set(currentReport.records.map((r) => r.id));
    selected = new Set(Array.from(selected).filter((id) => ids.has(id)));
  }
  if (editingId && !recs.some((r) => r.id === editingId)) editingId = "";
  body.innerHTML = recs.map(invoiceRowHTML).join("") + (addingRow ? addRowHTML(recs.length) : "");
  const empty = $("#recordEmpty"), wrap = $("#tableWrap");
  if (!recs.length && !addingRow) {
    if (wrap) wrap.classList.add("hidden");
    empty.classList.remove("hidden");
    empty.innerHTML = currentReport
      ? "<p>Sin facturas" + (searchQ ? " para “" + esc(searchQ) + "”" : "") + ".</p><p class='hint'>Toca ＋ para agregar (manual, escanear o importar).</p>"
      : "<p>Sin reporte seleccionado.</p><p class='hint'>Crea un reporte para empezar.</p>";
  } else {
    empty.classList.add("hidden");
    if (wrap) wrap.classList.remove("hidden");
  }
  const sa = $("#selectAll");
  if (sa) sa.checked = recs.length > 0 && recs.every((r) => selected.has(r.id));
  updateSelectInfo();
  renderSummary();
}
function addRowHTML(idx) {
  return '<tr class="add-row" data-idx="' + idx + '">' +
    '<td class="c" style="color:var(--brand);font-size:16px;font-weight:800">+</td>' +
    '<td class="idx">' + (idx + 1) + "</td>" +
    '<td class="edit-input"><input data-add-field="rnc_emisor" inputmode="numeric" maxlength="11" placeholder="RNC Emisor" autocomplete="off"><span class="field-error hidden" data-add-err="rnc_emisor"></span></td>' +
    '<td class="edit-input"><input data-add-field="encf" maxlength="13" placeholder="e-NCF" autocomplete="off"><span class="field-error hidden" data-add-err="encf"></span></td>' +
    '<td class="edit-input"><input data-add-field="fecha" placeholder="DD/MM/AAAA" autocomplete="off"></td>' +
    '<td class="edit-input"><input data-add-field="monto_total" type="number" step="0.01" min="0" placeholder="0.00" style="text-align:right" inputmode="decimal"></td>' +
    '<td class="edit-input"><input data-add-field="itbis" type="number" step="0.01" min="0" placeholder="0.00" style="text-align:right" inputmode="decimal"></td>' +
    '<td class="num" data-add-subtotal style="color:var(--ink-soft)">' + esc(money(0)) + "</td>" +
    '<td class="c"><input type="checkbox" data-add-field="exento"></td>' +
    '<td class="c"><input type="checkbox" data-add-field="retencion"></td>' +
    '<td><div class="row-actions"><button type="button" class="btn-primary btn-sm" data-add-save>Guardar</button>' +
    '<button type="button" class="btn-ghost btn-sm" data-add-cancel>Cancelar</button></div></td></tr>';
}
function focusAddRnc() {
  const inp = document.querySelector('#invTableBody input[data-add-field="rnc_emisor"]');
  if (inp) { try { inp.scrollIntoView({block: "nearest"}); } catch (e) {} inp.focus(); }
}
function startAddRow() {
  if (!currentReport) { toast("Primero crea un reporte.", true); return; }
  editingId = "";
  addingRow = true;
  renderRecords();
  focusAddRnc();
}
function addFieldEl(tr, f) { return tr.querySelector('[data-add-field="' + f + '"]'); }
function addRecalc(tr) {
  const total = parseFloat(addFieldEl(tr, "monto_total") ? addFieldEl(tr, "monto_total").value : "") || 0;
  const exEl = addFieldEl(tr, "exento");
  const exento = !!(exEl && exEl.checked);
  const itEl = addFieldEl(tr, "itbis");
  if (exento) { if (itEl) { itEl.value = ""; itEl.disabled = true; } }
  else if (itEl) {
    itEl.disabled = false;
    const v = total > 0 ? Math.round(total / 118 * 18 * 100) / 100 : 0;
    itEl.value = v ? v.toFixed(2) : "";
  }
  const sub = tr.querySelector("[data-add-subtotal]");
  if (sub) sub.textContent = money(total - (exento ? 0 : (itEl ? (parseFloat(itEl.value) || 0) : 0)));
}
function showAddErrors(tr, errs) {
  tr.querySelectorAll("[data-add-err]").forEach((el) => { el.textContent = ""; el.classList.add("hidden"); });
  tr.querySelectorAll("input").forEach((el) => el.classList.remove("err"));
  let first = null;
  Object.keys(errs || {}).forEach((f) => {
    const slot = tr.querySelector('[data-add-err="' + f + '"]');
    if (slot) { slot.textContent = errs[f]; slot.classList.remove("hidden"); }
    const inp = addFieldEl(tr, f);
    if (inp) { inp.classList.add("err"); if (!first) first = inp; }
  });
  if (first) first.focus();
}
async function saveAddRow(presetRnc) {
  if (!currentReport) return;
  const tr = document.querySelector("#invTableBody tr.add-row");
  if (!tr) return;
  const val = (f) => { const el = addFieldEl(tr, f); return el ? el.value : ""; };
  const cb = (f) => { const el = addFieldEl(tr, f); return !!(el && el.checked); };
  const fechaEl = addFieldEl(tr, "fecha");
  if (fechaEl) autoFillFecha(fechaEl);
  const monto = parseFloat(val("monto_total")) || 0;
  const payload = {
    encf: val("encf").trim(),
    rnc_emisor: presetRnc || digitsOnly(val("rnc_emisor")),
    fecha: val("fecha").trim(),
    monto_total: monto,
    itbis: cb("exento") ? 0 : (parseFloat(val("itbis")) || 0),
    exento: cb("exento"),
  };
  if (cb("retencion")) payload.aplicar_retencion = true;
  // validateManual de la original (mismos mensajes), en vivo antes de enviar
  const errs = {};
  if (!payload.encf) errs.encf = "e-NCF es obligatorio";
  else if (/^E/i.test(payload.encf) && payload.encf.length !== 13) errs.encf = "El e-NCF electrónico (E...) debe tener 13 caracteres";
  else if (payload.encf.length !== 11 && payload.encf.length !== 13) errs.encf = "Debe tener 11 o 13 caracteres";
  if (!payload.rnc_emisor) errs.rnc_emisor = "RNC Emisor es obligatorio";
  else if (payload.rnc_emisor.length !== 9 && payload.rnc_emisor.length !== 11) errs.rnc_emisor = "Debe tener 9 o 11 dígitos";
  if (!payload.fecha) errs.fecha = "Fecha Emisión es obligatoria";
  if (!(monto > 0)) errs.monto_total = "Debe ser mayor a 0";
  showAddErrors(tr, errs);
  if (Object.keys(errs).length) return;
  const rule = checkRncRule(payload.encf, payload.rnc_emisor);
  if (rule.status === "blocked") {
    showAddErrors(tr, {rnc_emisor: rule.message});
    return;
  }
  if (rule.status === "ask-cedula" && !presetRnc) {
    const ced = await promptDialog({title: "Comprobante E41 — Compra", label: "Cédula / RNC del proveedor (no el de tu empresa)", required: true, confirmText: "Agregar"});
    if (ced === null) return;
    const v = digitsOnly(ced);
    if (v.length !== 9 && v.length !== 11) { toast("Debe tener 9 o 11 dígitos.", true); return; }
    return saveAddRow(v);
  }
  try {
    const out = await apiOrQueue({kind: "create", report_id: currentReport.id, payload: payload},
      () => api(API + "/606/reports/" + currentReport.id + "/records", {method: "POST", body: payload}));
    if (out.queued) {
      toast("Sin conexión: la factura quedó en cola.");
      addingRow = true;
      renderRecords();
      focusAddRnc();
      return;
    }
    upsertRecordLocal(out.res, true);
    toast("Comprobante " + (payload.encf || "") + " agregado.");
    renderRecords();
    updateReportTitle();
    focusAddRnc(); // la fila queda abierta para la siguiente factura, como en la original
  } catch (e) {
    if (e.data && e.data.code === "ask_cedula" && !presetRnc) {
      const ced = await promptDialog({title: "Comprobante E41 — Compra", label: "Cédula / RNC del proveedor (no el de tu empresa)", required: true, confirmText: "Agregar"});
      if (ced === null) return;
      const v = digitsOnly(ced);
      if (v.length !== 9 && v.length !== 11) { toast("Debe tener 9 o 11 dígitos.", true); return; }
      return saveAddRow(v);
    }
    if (e.data && e.data.errors) showAddErrors(tr, e.data.errors);
    toast(e.message, true);
  }
}
function renderReportsList() {
  const box = $("#reportList"); if (!box) return;
  box.innerHTML = reportsCache.map((r) =>
    '<div class="item" data-report-card="' + esc(r.id) + '"><div class="item-main">' +
    '<div class="item-title">' + esc(periodLabel(r.period)) + "</div>" +
    '<div class="item-meta">' + esc(r.name || "") + " · " + (r.count || 0) + " factura(s) · ITBIS " + esc(money(r.itbis)) + "</div></div>" +
    '<div class="item-side"><span class="item-amount">' + esc(money(r.total)) + "</span></div>" +
    '<button type="button" class="icon-btn" data-report-menu="' + esc(r.id) + '" aria-label="Acciones del reporte">⋮</button></div>').join("");
  const empty = $("#reportEmpty");
  if (!reportsCache.length) {
    empty.classList.remove("hidden");
    empty.innerHTML = "<p>Sin reportes todavía.</p><p class='hint'>Crea el primero con el botón flotante +.</p>";
  } else empty.classList.add("hidden");
}
function findRecord(id) {
  if (!currentReport || !currentReport.records) return null;
  return currentReport.records.find((r) => r.id === id) || null;
}
function upsertRecordLocal(rec, isNew) {
  if (!currentReport || !currentReport.records) return;
  if (isNew) currentReport.records.push(rec);
  else {
    const i = currentReport.records.findIndex((r) => r.id === rec.id);
    if (i > -1) currentReport.records[i] = rec; else currentReport.records.push(rec);
  }
}
function updateSelectInfo() {
  const el = $("#selectInfo");
  if (el) el.textContent = selected.size + " seleccionados";
  const bar = $("#selectBar");
  if (bar) bar.classList.toggle("hidden", selected.size === 0);
  const tot = $("#selectionTotals");
  if (tot) {
    if (selected.size && currentReport && currentReport.records) {
      const selRecs = currentReport.records.filter((r) => selected.has(r.id) && !pendingDeleteIds.has(r.id));
      const t = selRecs.reduce((s, x) => s + (Number(x.monto_total) || 0), 0);
      const it = selRecs.reduce((s, x) => s + (x.exento ? 0 : (Number(x.itbis) || 0)), 0);
      tot.textContent = "Seleccionadas: " + selRecs.length + " · Total: " + money(t) + " · ITBIS: " + money(it);
      tot.classList.toggle("hidden", !selRecs.length);
    } else tot.classList.add("hidden");
  }
}
function toggleSelect(id, idx, shift) {
  if (shift && lastCheckedIdx > -1 && idx > -1) {
    const vis = visibleRecords();
    const a = Math.min(lastCheckedIdx, idx), b = Math.max(lastCheckedIdx, idx);
    for (let i = a; i <= b && vis[i]; i++) selected.add(vis[i].id);
  } else if (selected.has(id)) selected.delete(id); else selected.add(id);
  lastCheckedIdx = idx;
  renderRecords();
}
function rangeRecs(aIdx, bIdx) {
  const vis = visibleRecords();
  const a = Math.min(aIdx, bIdx), b = Math.max(aIdx, bIdx);
  return vis.slice(a, b + 1);
}

/* ---------- edicion rapida en fila (como toggleEdit/saveEdit de la original) ---------- */
function markInlineErr(tr, field) {
  const inp = tr.querySelector('[data-field="' + field + '"]');
  if (inp) { inp.classList.add("err"); inp.focus(); }
}
function startInlineEdit(id) {
  editingId = id;
  renderRecords();
  const inp = document.querySelector('#invTableBody tr[data-id="' + id + '"] input[data-field="rnc_emisor"]');
  if (inp) { inp.focus(); if (inp.select) inp.select(); }
}
function inlineRecalc(tr) {
  const getEl = (f) => tr.querySelector('[data-field="' + f + '"]');
  const total = parseFloat(getEl("monto_total") ? getEl("monto_total").value : "") || 0;
  const exEl = getEl("exento");
  const exento = !!(exEl && exEl.checked);
  const itEl = getEl("itbis");
  if (exento) { if (itEl) itEl.value = "0"; }
  else if (itEl) {
    const v = total > 0 ? Math.round(total / 118 * 18 * 100) / 100 : 0;
    itEl.value = v ? v.toFixed(2) : "";
  }
  const sub = tr.querySelector("[data-subtotal-cell]");
  if (sub) sub.textContent = money(total - (exento ? 0 : (parseFloat(itEl ? itEl.value : "") || 0)));
}
async function saveInlineEdit(id) {
  const rec = findRecord(id);
  const tr = document.querySelector('#invTableBody tr[data-id="' + id + '"]');
  if (!rec || !tr) return;
  const val = (f) => { const el = tr.querySelector('[data-field="' + f + '"]'); return el ? el.value : ""; };
  const cb = (f) => { const el = tr.querySelector('[data-field="' + f + '"]'); return !!(el && el.checked); };
  const fechaEl = tr.querySelector('[data-field="fecha"]');
  if (fechaEl) autoFillFecha(fechaEl);
  const rnc = digitsOnly(val("rnc_emisor"));
  const encf = val("encf").trim();
  if (rnc && rnc.length !== 9 && rnc.length !== 11) { markInlineErr(tr, "rnc_emisor"); toast("RNC inválido (debe tener 9 o 11 dígitos).", true); return; }
  if (!encf) { markInlineErr(tr, "encf"); toast("e-NCF es obligatorio.", true); return; }
  if (/^E/i.test(encf) && encf.length !== 13 && encf.toUpperCase() !== String(rec.encf || "").toUpperCase()) { markInlineErr(tr, "encf"); toast("El e-NCF electrónico (E...) debe tener 13 caracteres.", true); return; }
  if (encf.length !== 11 && encf.length !== 13) { markInlineErr(tr, "encf"); toast("e-NCF inválido (11 o 13 caracteres).", true); return; }
  const payload = {
    encf: encf, rnc_emisor: rnc, fecha: val("fecha").trim(),
    monto_total: parseFloat(val("monto_total")) || 0,
    itbis: cb("exento") ? 0 : (parseFloat(val("itbis")) || 0),
    exento: cb("exento"), base_updated_at: rec.updated_at, _source: "quickedit",
  };
  if (cb("retencion")) payload.aplicar_retencion = true; else payload.itbis_retenido = "";
  try {
    const out = await apiOrQueue({kind: "update", id: id, payload: payload},
      () => api(API + "/606/records/" + id, {method: "PATCH", body: payload}));
    if (out.queued) { editingId = ""; toast("Sin conexión: el cambio quedó en cola."); await reloadCurrent(); return; }
    editingId = "";
    upsertRecordLocal(out.res, false);
    renderRecords(); updateReportTitle();
    toast("Registro actualizado.");
  } catch (e) {
    if (e.status === 409) { editingId = ""; toast("El registro cambió en el servidor; se recargó la lista.", true); await reloadCurrent(); return; }
    if (e.data && e.data.errors) {
      const f = Object.keys(e.data.errors)[0];
      markInlineErr(tr, f);
      toast(e.data.errors[f], true);
      return;
    }
    toast(e.message, true);
  }
}

/* ---------- toggles Exento / Retencion (con Shift por rango, como la original) ---------- */
async function patchQuickRecs(recs, buildPayload) {
  let ok = 0;
  for (let i = 0; i < recs.length; i++) {
    const r = recs[i];
    try {
      const out = await api(API + "/606/records/" + r.id, {method: "PATCH", body: buildPayload(r), quiet: true});
      if (out && out.id) upsertRecordLocal(out, false);
      ok++;
    } catch (e) { /* se recarga al final y se reporta abajo */ }
  }
  renderRecords();
  return ok;
}
async function handleExentoClick(id, idx, shift) {
  const vis = visibleRecords();
  if (shift && lastExentoIdx > -1 && vis[lastExentoIdx]) {
    const val = !!vis[lastExentoIdx].exento;
    const range = rangeRecs(lastExentoIdx, idx);
    const n = await patchQuickRecs(range, (r) => ({
      exento: val,
      itbis: val ? 0 : (Number(r.monto_total) > 0 ? Math.round(Number(r.monto_total) / 118 * 18 * 100) / 100 : 0),
      base_updated_at: r.updated_at, _source: "toggle",
    }));
    toast(n === range.length ? "Exento aplicado a " + range.length + " factura(s)." : "Aplicado en " + n + " de " + range.length + ".", n !== range.length);
  } else {
    const rec = findRecord(id);
    if (!rec) return;
    const newEx = !rec.exento;
    const n = await patchQuickRecs([rec], (r) => ({
      exento: newEx,
      itbis: newEx ? 0 : (Number(r.monto_total) > 0 ? Math.round(Number(r.monto_total) / 118 * 18 * 100) / 100 : 0),
      base_updated_at: r.updated_at, _source: "toggle",
    }));
    if (!n) { toast("No se pudo actualizar el registro.", true); await reloadCurrent(); }
  }
  lastExentoIdx = idx;
}
async function handleRetencionClick(id, idx, shift) {
  const vis = visibleRecords();
  const hasRet = (r) => r.itbis_retenido !== null && r.itbis_retenido !== undefined;
  if (shift && lastRetIdx > -1 && vis[lastRetIdx]) {
    const targetHas = hasRet(vis[lastRetIdx]);
    const range = rangeRecs(lastRetIdx, idx);
    const n = await patchQuickRecs(range, (r) => targetHas
      ? {itbis_retenido: "", base_updated_at: r.updated_at, _source: "toggle"}
      : {aplicar_retencion: true, base_updated_at: r.updated_at, _source: "toggle"});
    toast(n === range.length ? "Retención aplicada a " + range.length + " factura(s)." : "Aplicado en " + n + " de " + range.length + ".", n !== range.length);
  } else {
    const rec = findRecord(id);
    if (!rec) return;
    const clear = hasRet(rec);
    const n = await patchQuickRecs([rec], (r) => clear
      ? {itbis_retenido: "", base_updated_at: r.updated_at, _source: "toggle"}
      : {aplicar_retencion: true, base_updated_at: r.updated_at, _source: "toggle"});
    if (!n) { toast("No se pudo actualizar el registro.", true); await reloadCurrent(); }
  }
  lastRetIdx = idx;
}

/* ---------- formulario de factura ---------- */
function showFieldErrors(errors, prefix) {
  $$(".field-error").forEach((el) => { el.textContent = ""; el.classList.add("hidden"); });
  const fe = $("#rx-formErr") || $("#rf-formErr");
  if (fe) { fe.textContent = ""; fe.classList.add("hidden"); }
  Object.keys(errors || {}).forEach((field) => {
    const el = document.getElementById(prefix + "-err-" + field);
    if (el) { el.textContent = errors[field]; el.classList.remove("hidden"); }
  });
}
function autoFillFecha(el) {
  const v = String(el.value || "").trim();
  if (!/^\d{1,2}$/.test(v) || !currentReport || !currentReport.period) return;
  const p = currentReport.period;
  el.value = v.padStart(2, "0") + "/" + p.slice(4, 6) + "/" + p.slice(0, 4);
}
function toggleRncWarn(input) {
  const company = meta && meta.settings ? digitsOnly(meta.settings.tax_id) : "";
  if (company && digitsOnly(input.value) === company) input.classList.add("rnc-warn");
  else input.classList.remove("rnc-warn");
}
function recalcFormBalance() {
  const box = $("#rf-balance"); if (!box) return true;
  const get = (id) => parseFloat(($("#" + id) || {}).value) || 0;
  const touched = (id) => { const el = $("#" + id); return !!(el && String(el.value).trim() !== ""); };
  const monto = get("rf-monto_total");
  const itbis = $("#rf-exento").checked ? 0 : get("rf-itbis");
  const sub = get("rf-subtotal");
  const msgs = [];
  if (sub < -0.005) msgs.push("Los impuestos superan el Monto Total (" + money(monto) + ").");
  if ((touched("rf-monto_servicios") || touched("rf-monto_bienes")) &&
      Math.abs(get("rf-monto_servicios") + get("rf-monto_bienes") - sub) > 0.01) {
    msgs.push("Bienes + Servicios = " + money(get("rf-monto_servicios") + get("rf-monto_bienes")) + " (debe ser el subtotal " + money(sub) + ").");
  }
  box.className = msgs.length ? "balance-err" : "balance-ok";
  box.textContent = msgs.length ? msgs.join(" ") : "";
  return !msgs.length;
}
function syncFormSubtotal() {
  const get = (id) => parseFloat(($("#" + id) || {}).value) || 0;
  const exento = $("#rf-exento").checked;
  const itbis = exento ? 0 : get("rf-itbis");
  const sub = get("rf-monto_total") - itbis - get("rf-isc") - get("rf-otros_impuestos") - get("rf-propina_legal");
  const el = $("#rf-subtotal");
  if (el) el.value = sub ? sub.toFixed(2) : "";
  recalcFormBalance();
}
function computedRetencionFrom(itbis) {
  const pct = meta && meta.settings ? Number(meta.settings.retencion_pct) : 30;
  return Math.round((Number(itbis) || 0) * (isNaN(pct) ? 30 : pct)) / 100;
}
function openRecordForm(rec) {
  editingRecord = rec || null;
  const form = $("#recordForm");
  form.reset();
  showFieldErrors({}, "rf");
  $("#recordFormTitle").textContent = rec ? "Editar factura " + (rec.encf || "") : "Nueva factura";
  const set = (id, v) => { const el = $("#rf-" + id); if (el) el.value = v === null || v === undefined ? "" : v; };
  if (rec) {
    set("encf", rec.encf); set("rnc_emisor", rec.rnc_emisor);
    set("fecha", rec.fecha_display || rec.fecha);
    set("monto_total", rec.monto_total); set("itbis", rec.exento ? "" : rec.itbis);
    $("#rf-exento").checked = !!rec.exento;
    set("tipo_bien", rec.tipo_bien); set("forma_pago", rec.forma_pago); set("tipo_id", rec.tipo_id);
    set("ncf_modificado", rec.ncf_modificado);
    set("monto_servicios", rec.monto_servicios); set("monto_bienes", rec.monto_bienes);
    set("isc", rec.isc); set("otros_impuestos", rec.otros_impuestos); set("propina_legal", rec.propina_legal);
    set("codigo_seguridad", rec.codigo_seguridad);
    set("itbis_retenido", rec.itbis_retenido); set("itbis_proporcional", rec.itbis_proporcional);
    set("itbis_costo", rec.itbis_costo); set("itbis_percibido", rec.itbis_percibido);
    set("tipo_retencion_isr", rec.tipo_retencion_isr);
    set("monto_retencion_renta", rec.monto_retencion_renta === null || rec.monto_retencion_renta === undefined ? "" : rec.monto_retencion_renta);
    set("isr_percibido", rec.isr_percibido);
    set("fecha_firma", rec.fecha_firma ? dmyOf(rec.fecha_firma) : "");
    $("#rf-aplicar_retencion").checked = rec.itbis_retenido !== null && rec.itbis_retenido !== undefined &&
      Math.abs(Number(rec.itbis_retenido) - computedRetencionFrom(rec.exento ? 0 : rec.itbis)) <= 0.005;
  } else {
    $("#rf-exento").checked = false;
    $("#rf-aplicar_retencion").checked = false;
    const tb = $("#rf-tipo_bien"); if (tb) tb.value = meta.tipo_bien_default;
    const fp = $("#rf-forma_pago"); if (fp) fp.value = meta.forma_pago_default;
  }
  applyExentoUI();
  syncFormSubtotal();
  const rnc = $("#rf-rnc_emisor"); if (rnc) toggleRncWarn(rnc);
  openSheet("recordFormSheet");
  setTimeout(() => { const f = $("#rf-rnc_emisor"); if (f) f.focus(); }, 80);
}
function dmyOf(iso) {
  const p = String(iso || "").split("-");
  return p.length === 3 ? p[2] + "/" + p[1] + "/" + p[0] : String(iso || "");
}
function applyExentoUI() {
  const ex = $("#rf-exento").checked;
  const it = $("#rf-itbis");
  if (it) { it.disabled = ex; if (ex) it.value = ""; }
  if (ex && !editingRecord) { /* al teclear monto se recalcula abajo */ }
}
function numOrEmpty(id) {
  const el = $("#" + id);
  const v = el ? String(el.value).trim() : "";
  return v === "" ? "" : (parseFloat(v) || 0);
}
function buildRecordPayload() {
  const exento = $("#rf-exento").checked;
  const monto = parseFloat($("#rf-monto_total").value) || 0;
  const itbis = exento ? 0 : (parseFloat($("#rf-itbis").value) || 0);
  const payload = {
    encf: $("#rf-encf").value.trim(),
    rnc_emisor: digitsOnly($("#rf-rnc_emisor").value),
    fecha: $("#rf-fecha").value.trim(),
    monto_total: monto,
    itbis: itbis,
    exento: exento,
    subtotal: $("#rf-subtotal").value === "" ? "" : parseFloat($("#rf-subtotal").value) || 0,
    tipo_bien: $("#rf-tipo_bien").value,
    forma_pago: $("#rf-forma_pago").value,
    tipo_id: $("#rf-tipo_id").value,
    ncf_modificado: $("#rf-ncf_modificado").value.trim(),
    codigo_seguridad: $("#rf-codigo_seguridad").value.trim(),
    fecha_firma: $("#rf-fecha_firma").value.trim(),
    monto_servicios: numOrEmpty("rf-monto_servicios"),
    monto_bienes: numOrEmpty("rf-monto_bienes"),
    isc: numOrEmpty("rf-isc"),
    otros_impuestos: numOrEmpty("rf-otros_impuestos"),
    propina_legal: numOrEmpty("rf-propina_legal"),
    itbis_retenido: $("#rf-aplicar_retencion").checked ? computedRetencionFrom(itbis) : numOrEmpty("rf-itbis_retenido"),
    itbis_proporcional: numOrEmpty("rf-itbis_proporcional"),
    itbis_costo: numOrEmpty("rf-itbis_costo"),
    itbis_percibido: numOrEmpty("rf-itbis_percibido"),
    tipo_retencion_isr: $("#rf-tipo_retencion_isr").value,
    monto_retencion_renta: numOrEmpty("rf-monto_retencion_renta"),
    isr_percibido: numOrEmpty("rf-isr_percibido"),
  };
  return payload;
}
async function submitRecordForm(ev) {
  if (ev) ev.preventDefault();
  if (!currentReport) { toast("Primero crea un reporte.", true); return; }
  if (!recalcFormBalance()) { toast("Corrige el balance antes de guardar.", true); return; }
  const payload = buildRecordPayload();
  // Validacion en vivo de la regla RNC (misma que el servidor)
  const rule = checkRncRule(payload.encf, payload.rnc_emisor);
  if (rule.status === "blocked") {
    showFieldErrors({rnc_emisor: rule.message}, "rf");
    $("#rf-rnc_emisor").focus();
    return;
  }
  if (rule.status === "ask-cedula") {
    const ced = await promptDialog({title: "Comprobante E41 — Compra", label: "Cédula / RNC del proveedor (no el de tu empresa)", required: true, confirmText: "Agregar"});
    if (ced === null) return;
    const v = digitsOnly(ced);
    if (v.length !== 9 && v.length !== 11) { toast("Debe tener 9 o 11 dígitos.", true); return; }
    payload.rnc_emisor = v;
    $("#rf-rnc_emisor").value = v;
  }
  const isEdit = !!editingRecord;
  try {
    let rec;
    if (isEdit) {
      const body = Object.assign({}, payload, {base_updated_at: editingRecord.updated_at});
      const out = await apiOrQueue(
        {kind: "update", id: editingRecord.id, payload: body},
        () => api(API + "/606/records/" + editingRecord.id, {method: "PATCH", body: body}));
      if (out.queued) { closeSheet("recordFormSheet"); toast("Sin conexión: el cambio quedó en cola."); return; }
      rec = out.res;
    } else {
      const body = payload;
      const out = await apiOrQueue(
        {kind: "create", report_id: currentReport.id, payload: body},
        () => api(API + "/606/reports/" + currentReport.id + "/records", {method: "POST", body: body}));
      if (out.queued) { closeSheet("recordFormSheet"); toast("Sin conexión: la factura quedó en cola."); await reloadCurrent(); return; }
      rec = out.res;
    }
    upsertRecordLocal(rec, !isEdit);
    closeSheet("recordFormSheet");
    renderRecords(); updateReportTitle();
    toast(isEdit ? "Factura actualizada." : "Factura agregada.");
  } catch (e) {
    if (e.data && e.data.code === "conflict" && e.data.record) {
      const ok = await confirmDialog({title: "Conflicto de edición", message: "Este registro cambió en el servidor. ¿Recargar la versión actual?", confirmText: "Recargar", danger: true});
      upsertRecordLocal(e.data.record, false);
      renderRecords();
      if (ok) openRecordForm(e.data.record);
      return;
    }
    if (e.data && e.data.code === "ask_cedula") {
      const ced = await promptDialog({title: "Comprobante E41 — Compra", label: "Cédula / RNC del proveedor (no el de tu empresa)", required: true, confirmText: "Agregar"});
      if (ced !== null) { $("#rf-rnc_emisor").value = digitsOnly(ced); submitRecordForm(); }
      return;
    }
    if (e.data && e.data.errors) showFieldErrors(e.data.errors, "rf");
    else showFieldErrors({}, "rf");
    toast(e.message, true);
  }
}

/* ---------- detalle / acciones de factura ---------- */
function openRecordDetail(rec) {
  detailRecord = rec;
  const rows = [
    ["e-NCF", rec.encf], ["RNC emisor", rec.rnc_emisor], ["RNC comprador", rec.rnc_comprador],
    ["Fecha emisión", rec.fecha_display || rec.fecha], ["Monto total", money(rec.monto_total)],
    ["ITBIS", rec.exento ? money(0) + " (exento)" : money(rec.itbis)],
    ["Subtotal", money(effectiveSubtotal(rec))],
    ["Tipo bien/servicio", rec.tipo_bien], ["Forma de pago", rec.forma_pago], ["Tipo Id", rec.tipo_id],
    ["Fecha firma", rec.fecha_firma ? dmyOf(rec.fecha_firma) : "—"], ["Código seguridad", rec.codigo_seguridad || "—"],
    ["Actualizado", rec.updated_at || "—"],
  ];
  const extraKeys = ["ncf_modificado", "monto_servicios", "monto_bienes", "itbis_retenido", "itbis_proporcional",
    "itbis_costo", "itbis_percibido", "tipo_retencion_isr", "monto_retencion_renta", "isr_percibido",
    "isc", "otros_impuestos", "propina_legal"];
  const extraLabels = {ncf_modificado: "NCF modificado", monto_servicios: "Monto en servicios", monto_bienes: "Monto en bienes",
    itbis_retenido: "ITBIS retenido", itbis_proporcional: "ITBIS proporcionalidad", itbis_costo: "ITBIS al costo",
    itbis_percibido: "ITBIS percibido", tipo_retencion_isr: "Tipo retención ISR", monto_retencion_renta: "Monto retención renta",
    isr_percibido: "ISR percibido", isc: "ISC", otros_impuestos: "Otros impuestos", propina_legal: "Propina legal"};
  let html = '<div class="record-detail">' + rows.map((p) =>
    '<div><span class="rd-label">' + esc(p[0]) + '</span><span class="rd-value">' + esc(p[1] === null || p[1] === undefined ? "—" : p[1]) + "</span></div>").join("");
  const extras = extraKeys.filter((k) => rec[k] !== null && rec[k] !== undefined && rec[k] !== "").map((k) =>
    '<div><span class="rd-label">' + esc(extraLabels[k]) + '</span><span class="rd-value">' +
    esc(typeof rec[k] === "number" ? money(rec[k]) : rec[k]) + "</span></div>").join("");
  if (extras) html += '<div class="rd-sep">Datos 606</div>' + extras;
  html += "</div>";
  $("#recordDetailBody").innerHTML = html;
  openSheet("recordDetailSheet");
}
async function deleteRecordWithUndo(rec) {
  pendingDeleteIds.add(rec.id);
  renderRecords(); updateReportTitle();
  toast("Factura eliminada.", {
    actionLabel: "Deshacer", ms: 6000,
    onAction: () => { pendingDeleteIds.delete(rec.id); renderRecords(); updateReportTitle(); }
  });
  setTimeout(async () => {
    if (!pendingDeleteIds.has(rec.id)) return;
    pendingDeleteIds.delete(rec.id);
    try {
      const out = await apiOrQueue({kind: "delete", id: rec.id},
        () => api(API + "/606/records/" + rec.id, {method: "DELETE"}));
      if (out.queued) { toast("Sin conexión: el borrado quedó en cola."); }
      else {
        if (currentReport && currentReport.records) currentReport.records = currentReport.records.filter((r) => r.id !== rec.id);
        renderRecords(); updateReportTitle();
      }
    } catch (e) {
      pendingDeleteIds.add(rec.id); renderRecords();
      toast(e.message, true);
    }
  }, 6000);
}
async function bulkDeleteWithUndo(ids) {
  const recs = ids.map(findRecord).filter(Boolean);
  if (!recs.length) return;
  const ok = await confirmDialog({title: "Eliminar facturas", message: "Se eliminarán " + recs.length + " factura(s). Podrás deshacer durante unos segundos.", confirmText: "Eliminar", danger: true});
  if (!ok) return;
  recs.forEach((r) => pendingDeleteIds.add(r.id));
  selected.clear();
  renderRecords(); updateReportTitle();
  toast(recs.length + " factura(s) eliminadas.", {
    actionLabel: "Deshacer", ms: 6000,
    onAction: () => { recs.forEach((r) => pendingDeleteIds.delete(r.id)); renderRecords(); updateReportTitle(); }
  });
  setTimeout(async () => {
    const still = recs.filter((r) => pendingDeleteIds.has(r.id));
    still.forEach((r) => pendingDeleteIds.delete(r.id));
    if (!still.length) return;
    try {
      await apiOrQueue({kind: "bulk-delete", ids: still.map((r) => r.id)},
        () => api(API + "/606/records/bulk", {method: "POST", body: {ids: still.map((r) => r.id), delete: true}}));
      if (currentReport && currentReport.records) {
        const gone = new Set(still.map((r) => r.id));
        currentReport.records = currentReport.records.filter((r) => !gone.has(r.id));
      }
      renderRecords(); updateReportTitle();
    } catch (e) { toast(e.message, true); renderRecords(); }
  }, 6000);
}

/* ---------- Datos 606 (extras individual/masivo) ---------- */
let extrasRecs = [];
let extrasDirty = new Set();
function extrasFieldValue(recs, key) {
  let val = recs.length ? recs[0][key] : null;
  const multi = recs.length > 1 && recs.some((r) => String(r[key] === null || r[key] === undefined ? "" : r[key]) !== String(val === null || val === undefined ? "" : val));
  return {val: multi ? "" : (val === null || val === undefined ? "" : val), multi: multi};
}
function openExtras(recs) {
  extrasRecs = recs.slice();
  extrasDirty = new Set();
  const isMulti = recs.length > 1;
  $("#extrasTitle").textContent = isMulti ? ("Datos 606 · " + recs.length + " facturas") : ("Datos 606 · " + (recs[0] ? recs[0].encf : ""));
  const wrap = $("#extrasFields");
  wrap.innerHTML = EXTRA_FIELDS.map((f) => {
    const cur = extrasFieldValue(recs, f.key);
    const ph = cur.multi ? ' placeholder="Varios valores"' : "";
    let input;
    if (f.type === "select") {
      const opts = meta[f.opts] || [];
      input = '<select class="mf-input" id="ef-' + f.key + '"' + (cur.multi ? " data-multi='1'" : "") + ">" +
        '<option value="">—</option>' + opts.map((o) => '<option value="' + esc(o) + '"' + (String(cur.val) === o ? " selected" : "") + ">" + esc(o) + "</option>").join("") + "</select>";
    } else if (f.type === "number") {
      input = '<input class="mf-input" id="ef-' + f.key + '" type="number" step="0.01" inputmode="decimal" value="' + esc(cur.val === "" ? "" : Number(cur.val || 0).toFixed(2)) + '"' + ph + ">";
    } else {
      input = '<input class="mf-input" id="ef-' + f.key + '" value="' + esc(cur.val) + '"' + ph + ">";
    }
    return "<label>" + esc(f.label) + input + "</label>";
  }).join("");
  const retChk = $("#ef-aplicarRetencion");
  wrap.querySelectorAll("input,select").forEach((el) => {
    const mark = () => { extrasDirty.add(el.id.replace("ef-", "")); extrasRecalc(); };
    el.addEventListener("input", mark);
    el.addEventListener("change", mark);
  });
  if (retChk) retChk.addEventListener("change", markRetencionBox);
  const box = $("#extrasBalance");
  box.className = "balance-ok";
  box.textContent = isMulti ? "Varios valores: los campos con distintos valores se dejan vacíos. Solo se aplican los que edites." : "";
  const err = $("#extrasErr"); err.classList.add("hidden");
  syncExtrasRetencionState();
  extrasRecalc();
  openSheet("extrasSheet");
}
function extrasGet(key) {
  const el = $("#ef-" + key);
  return el ? parseFloat(el.value) || 0 : 0;
}
function extrasTouched(key) {
  const el = $("#ef-" + key);
  return !!(el && String(el.value).trim() !== "");
}
function extrasDerivedSubtotal(rec) {
  // syncSubtotal de la original: monto - itbis - isc - otros - propina
  const changed = (k, v) => extrasDirty.has(k) ? v : (Number(rec[k]) || 0);
  const itbis = changed("itbis", extrasGet("itbis"));
  const isc = changed("isc", extrasGet("isc"));
  const otros = changed("otros_impuestos", extrasGet("otros_impuestos"));
  const prop = changed("propina_legal", extrasGet("propina_legal"));
  return (Number(rec.monto_total) || 0) - itbis - isc - otros - prop;
}
function extrasRecalc() {
  const box = $("#extrasBalance"); if (!box) return true;
  if (extrasRecs.length !== 1) {
    box.className = "balance-ok";
    box.textContent = "Varios valores: los campos con distintos valores se dejan vacíos. Solo se aplican los que edites.";
    return true;
  }
  const rec = extrasRecs[0];
  const subEl = $("#ef-subtotal");
  if (subEl && !extrasDirty.has("subtotal")) subEl.value = extrasDerivedSubtotal(rec).toFixed(2);
  const sub = subEl ? (parseFloat(subEl.value) || 0) : extrasDerivedSubtotal(rec);
  const msgs = [];
  if (sub < -0.005) msgs.push("Los impuestos superan el Monto Total (" + money(rec.monto_total) + ").");
  const srvTouched = extrasDirty.has("monto_servicios") || extrasDirty.has("monto_bienes") || extrasTouched("monto_servicios") || extrasTouched("monto_bienes");
  if (srvTouched && Math.abs(extrasGet("monto_servicios") + extrasGet("monto_bienes") - sub) > 0.01) {
    msgs.push("Bienes + Servicios = " + money(extrasGet("monto_servicios") + extrasGet("monto_bienes")) + " (debe ser el subtotal " + money(sub) + ").");
  }
  box.className = msgs.length ? "balance-err" : "balance-ok";
  box.textContent = msgs.length ? msgs.join(" ") : "";
  return !msgs.length;
}
function extrasComputedRetencion() {
  const itb = extrasRecs.length === 1 && extrasDirty.has("itbis") ? extrasGet("itbis") : (extrasRecs[0] ? Number(extrasRecs[0].itbis) || 0 : extrasGet("itbis"));
  return computedRetencionFrom(itb);
}
function markRetencionBox() {
  const chk = $("#ef-aplicarRetencion");
  const el = $("#ef-itbis_retenido");
  if (!chk || !el) return;
  if (chk.checked) { el.value = extrasComputedRetencion().toFixed(2); extrasDirty.add("itbis_retenido"); }
  else { el.value = ""; extrasDirty.add("itbis_retenido"); }
  extrasRecalc();
}
function syncExtrasRetencionState() {
  const chk = $("#ef-aplicarRetencion");
  const el = $("#ef-itbis_retenido");
  if (!chk || !el || extrasRecs.length !== 1) return;
  const cur = Number(extrasRecs[0].itbis_retenido);
  chk.checked = extrasRecs[0].itbis_retenido !== null && extrasRecs[0].itbis_retenido !== undefined &&
    Math.abs(cur - computedRetencionFrom(extrasRecs[0].itbis)) <= 0.005;
  const mrr = $("#ef-monto_retencion_renta");
  if (mrr && String(mrr.value).trim() === "") mrr.value = "0.00";
}
async function submitExtras(ev) {
  if (ev) ev.preventDefault();
  const err = $("#extrasErr");
  if (!extrasRecalc()) { err.textContent = "Corrige el balance antes de guardar."; err.classList.remove("hidden"); return; }
  const trIsr = $("#ef-tipo_retencion_isr");
  const mrr = $("#ef-monto_retencion_renta");
  if (trIsr && mrr && String(trIsr.value).trim() !== "" && String(mrr.value).trim() === "") {
    err.textContent = "Monto Retención Renta es obligatorio cuando hay Tipo de Retención en ISR.";
    err.classList.remove("hidden");
    return;
  }
  const fields = {};
  EXTRA_FIELDS.forEach((f) => {
    if (!extrasDirty.has(f.key)) return;
    const el = $("#ef-" + f.key);
    if (!el) return;
    const cur = String(el.value).trim();
    if (cur === "") { fields[f.key] = ""; return; }
    fields[f.key] = f.type === "number" ? (parseFloat(cur) || 0) : cur;
  });
  const retChk = $("#ef-aplicarRetencion");
  if (retChk && retChk.checked) fields.itbis_retenido = extrasComputedRetencion();
  // syncSubtotal: si cambiaron impuestos, el subtotal se deriva y se envia
  if (extrasRecs.length === 1 && ["itbis", "isc", "otros_impuestos", "propina_legal"].some((k) => extrasDirty.has(k))) {
    fields.subtotal = Number(extrasDerivedSubtotal(extrasRecs[0]).toFixed(2));
  }
  if (!Object.keys(fields).length) { closeSheet("extrasSheet"); return; }
  const before = extrasRecs.map((r) => JSON.parse(JSON.stringify(r)));
  const ids = extrasRecs.map((r) => r.id);
  try {
    const res = await api(API + "/606/records/bulk", {method: "POST", body: {ids: ids, fields: fields}});
    (res.updated || []).forEach((u) => upsertRecordLocal(u, false));
    const errs = res.errors || [];
    closeSheet("extrasSheet");
    renderRecords(); updateReportTitle();
    if (errs.length) toast("Actualizadas " + (res.updated || []).length + "; errores: " + errs.length + " (" + (errs[0].error || "revisa los datos") + ").", true);
    else toast("Datos 606 actualizados (" + ids.length + ").");
    if (!errs.length) {
      toast("Datos 606 actualizados (" + ids.length + ").", {
        actionLabel: "Deshacer", ms: 6000,
        onAction: async () => {
          for (let i = 0; i < before.length; i++) {
            const b = before[i];
            const payload = {};
            Object.keys(fields).forEach((k) => { payload[k] = b[k] === null || b[k] === undefined ? "" : b[k]; });
            try { await api(API + "/606/records/" + b.id, {method: "PATCH", body: payload}); } catch (e) {}
          }
          await reloadCurrent();
          toast("Cambio deshecho.");
        }
      });
    }
  } catch (e) {
    err.textContent = e.message;
    err.classList.remove("hidden");
  }
}

/* ---------- reportes: crear / renombrar / eliminar / exportar ---------- */
async function promptPeriod(title) {
  const v = await promptDialog({title: title || "Nuevo reporte 606", label: "Periodo (AAAAMM), ej. 202601", required: true, confirmText: "Crear"});
  if (v === null) return null;
  const p = String(v).replace(/[^0-9]/g, "");
  if (!/^\d{6}$/.test(p) || Number(p.slice(4, 6)) < 1 || Number(p.slice(4, 6)) > 12) { toast("Periodo inválido: usa AAAAMM.", true); return null; }
  if (p > currentPeriod()) { toast("El periodo no puede ser futuro.", true); return null; }
  return p;
}
async function createReportFlow() {
  const period = await promptPeriod("Nuevo reporte 606");
  if (!period) return;
  try {
    const r = await api(API + "/606/reports", {method: "POST", body: {period: period}});
    await loadReports();
    await openReport(r.id);
    toast("Reporte " + periodLabel(period) + " creado.");
  } catch (e) { toast(e.message, true); }
}
async function renameReportFlow(rep) {
  const v = await promptDialog({title: "Reporte 606", label: "Nombre del reporte", value: rep.name || rep.period, required: false, confirmText: "Guardar"});
  if (v === null) return;
  const period = await promptPeriod("Periodo del reporte (AAAAMM)");
  if (!period) return;
  try {
    await api(API + "/606/reports/" + rep.id, {method: "PATCH", body: {name: v || period, period: period}});
    await reloadCurrent();
    toast("Reporte actualizado.");
  } catch (e) { toast(e.message, true); }
}
async function deleteReportFlow(rep) {
  const ok = await confirmDialog({title: "Eliminar reporte", message: "Se eliminará el reporte " + periodLabel(rep.period) + " con " + (rep.count || 0) + " factura(s). Esta acción no se puede deshacer.", confirmText: "Eliminar", danger: true});
  if (!ok) return;
  try {
    await api(API + "/606/reports/" + rep.id, {method: "DELETE"});
    if (currentReport && currentReport.id === rep.id) currentReport = null;
    await loadReports();
    const first = reportsCache.length ? reportsCache[0].id : "";
    if (first) await openReport(first, true); else { renderSummary(); renderRecords(); updateReportTitle(); }
    toast("Reporte eliminado.");
  } catch (e) { toast(e.message, true); }
}

/* ---------- busqueda global ---------- */
let searchTimer = null;
async function runGlobalSearch(q) {
  const box = $("#globalSearchResults");
  if (!box) return;
  q = String(q || "").trim();
  if (!q) { box.innerHTML = ""; return; }
  try {
    const r = await api(API + "/606/search?q=" + encodeURIComponent(q));
    const items = (r.records || []).map((x) =>
      '<div class="item" data-search-rec="' + esc(x.id) + '" data-search-report="' + esc(x.report_id) + '"><div class="item-main">' +
      '<div class="item-title">' + esc(x.encf || "s/N") + "</div>" +
      '<div class="item-meta">' + esc(x.rnc_emisor || "") + " · " + esc(x.fecha_display || "") + " · " + esc(periodLabel(x.report_period)) + "</div></div>" +
      '<div class="item-side"><span class="item-amount">' + esc(money(x.monto_total)) + "</span></div></div>").join("");
    box.innerHTML = items || '<div class="empty"><p>Sin resultados para “' + esc(q) + '”.</p></div>';
  } catch (e) { box.innerHTML = '<div class="empty"><p>' + esc(e.message) + "</p></div>"; }
}

/* ---------- escaneo QR (local) ---------- */
let scanStream = null, scanRAF = 0, scanningNow = false, flashOn = false;
let lastScannedRaw = "", lastScannedAt = 0;
let audioCtx = null;
function ensureAudio() {
  try {
    if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === "suspended") audioCtx.resume();
  } catch (e) {}
}
function beep(freq, ms) {
  try {
    ensureAudio();
    if (!audioCtx) return;
    const o = audioCtx.createOscillator(), g = audioCtx.createGain();
    o.frequency.value = freq; o.type = "sine";
    g.gain.value = 0.08;
    o.connect(g); g.connect(audioCtx.destination);
    o.start(); o.stop(audioCtx.currentTime + (ms || 120) / 1000);
  } catch (e) {}
}
function feedback(err) {
  try { if (navigator.vibrate) navigator.vibrate(err ? [60, 40, 60] : 40); } catch (e) {}
}
function findBarcodeDetector() {
  if (window.__bd) return window.__bd;
  if (window.BarcodeDetector) {
    try { window.__bd = new BarcodeDetector({formats: ["qr_code"]}); } catch (e) { window.__bd = null; }
  }
  return window.__bd;
}
async function decodeQRFromCanvas(cv, ctx2) {
  const bd = findBarcodeDetector();
  if (bd) {
    try { const res = await bd.detect(cv); if (res && res.length) return res[0].rawValue || ""; } catch (e) {}
  }
  try {
    const img = ctx2.getImageData(0, 0, cv.width, cv.height);
    const code = window.jsQR ? window.jsQR(img.data, cv.width, cv.height, {inversionAttempts: "attemptBoth"}) : null;
    if (code && code.data) return code.data;
  } catch (e) {}
  return "";
}
function contrastStretch(ctx2, w, h) {
  try {
    const img = ctx2.getImageData(0, 0, w, h);
    const d = img.data;
    let min = 255, max = 0;
    for (let i = 0; i < d.length; i += 4) { const v = d[i] + d[i + 1] + d[i + 2]; if (v < min) min = v; if (v > max) max = v; }
    const range = Math.max(1, max - min);
    for (let i = 0; i < d.length; i += 4) {
      const nv = Math.round((d[i] + d[i + 1] + d[i + 2]) / 3 * 255 / range);
      const c = Math.max(0, Math.min(255, nv));
      d[i] = c; d[i + 1] = c; d[i + 2] = c;
    }
    ctx2.putImageData(img, 0, 0);
  } catch (e) {}
}
function parseFacturaUrl(text) {
  const raw = String(text || "").trim();
  let params;
  try { params = new URL(raw).searchParams; }
  catch (e) {
    params = new URLSearchParams(raw.replace(/[{}"]/g, "").split(/[,;\s]+/).map((s) => {
      const i = s.indexOf(":");
      return i > -1 ? s.substring(0, i) + "=" + s.substring(i + 1) : s;
    }).filter((s) => s.indexOf("=") > -1).join("&"));
  }
  const ci = (name) => {
    const lower = name.toLowerCase();
    let found = "";
    params.forEach((v, k) => { if (k.toLowerCase() === lower) found = v; });
    return found;
  };
  const encf = ci("encf");
  const montoStr = ci("montototal") || ci("monto") || ci("total") || ci("totalpagado") || "";
  const montoTotal = parseFloat(String(montoStr).replace(",", ".")) || 0;
  if (!encf && !montoTotal) return null;
  return {
    encf: encf,
    rnc_emisor: digitsOnly(ci("rncemisor") || ci("rnc")),
    rnc_comprador: digitsOnly(ci("rnccomprador")),
    fecha: ci("fechaemision") || ci("fecha"),
    monto_total: montoTotal,
    itbis: montoTotal > 0 ? Math.round(montoTotal / 118 * 18 * 100) / 100 : 0,
    exento: false,
    fecha_firma: ci("fechafirma"),
    codigo_seguridad: ci("codigoseguridad") || ci("codigo"),
    source_url: raw.replace("/eCF/", "/ecf/"),
  };
}
async function askCedulaScan() {
  const ced = await promptDialog({title: "Comprobante E41 — Compra", label: "Cédula / RNC del proveedor (no el de tu empresa)", required: true, confirmText: "Agregar"});
  if (ced === null) return null;
  const v = digitsOnly(ced);
  if (v.length !== 9 && v.length !== 11) { toast("Debe tener 9 o 11 dígitos.", true); return null; }
  return v;
}
async function handleScannedText(text, opts) {
  opts = opts || {};
  const preview = text.length > 120 ? text.slice(0, 120) + "…" : text;
  const rec = parseFacturaUrl(text);
  if (!rec) { toast("QR no reconocido: " + preview, true); beep(220, 250); feedback(true); return false; }
  if (opts.remoteSession) {
    try {
      const scanBody = {raw: text};
      if (opts.forceRnc) scanBody.rnc_emisor = opts.forceRnc;
      const out = await api(API + "/606/scan-session/" + opts.remoteSession + "/scan", {method: "POST", body: scanBody});
      beep(880, 120); feedback(false);
      mobileScanLog("Enviada: " + (out.record ? out.record.encf : rec.encf));
      return true;
    } catch (e) {
      if (e.data && e.data.code === "ask_cedula" && !opts.forceRnc) {
        const v = await askCedulaScan();
        if (v) return handleScannedText(text, {remoteSession: opts.remoteSession, forceRnc: v, silent: opts.silent});
        beep(300, 250); feedback(true);
        return false;
      }
      beep(300, 250); feedback(true);
      mobileScanLog("Error: " + e.message);
      if (!opts.silent) toast(e.message, true);
      return false;
    }
  }
  if (!currentReport) { toast("Selecciona un reporte primero.", true); return false; }
  const payload = Object.assign({}, rec, {_source: "scan"});
  if (opts.forceRnc) payload.rnc_emisor = opts.forceRnc;
  try {
    const created = await api(API + "/606/reports/" + currentReport.id + "/records", {method: "POST", body: payload});
    upsertRecordLocal(created, true);
    renderRecords(); updateReportTitle();
    toast("Comprobante " + (rec.encf || "") + " agregado.");
    beep(880, 120); feedback(false);
    return true;
  } catch (e) {
    if (e.data && e.data.code === "ask_cedula" && !opts.forceRnc) {
      const v = await askCedulaScan();
      if (v) return handleScannedText(text, {forceRnc: v});
      beep(300, 250); feedback(true);
      return false;
    }
    beep(300, 250); feedback(true);
    toast(e.message, true);
    return false;
  }
}
function setupTapFocus(videoEl, getTrack) {
  videoEl.addEventListener("click", () => {
    try {
      const track = getTrack();
      if (!track || !track.getCapabilities) return;
      const caps = track.getCapabilities();
      const modes = caps.focusMode || [];
      if (modes.indexOf("continuous") > -1) track.applyConstraints({advanced: [{focusMode: "continuous"}]}).catch(() => {});
      else if (modes.indexOf("single-shot") > -1) track.applyConstraints({advanced: [{focusMode: "single-shot"}]}).catch(() => {});
    } catch (e) {}
  });
}
async function startCameraGeneric(videoId, onText, statusFn) {
  const video = $("#" + videoId);
  ensureAudio();
  const stream = await navigator.mediaDevices.getUserMedia({video: {facingMode: "environment"}});
  video.srcObject = stream;
  await video.play();
  const track = stream.getVideoTracks()[0];
  try {
    const caps = track.getCapabilities();
    const modes = caps.focusMode || [];
    if (modes.indexOf("continuous") > -1) track.applyConstraints({advanced: [{focusMode: "continuous"}]}).catch(() => {});
    else if (modes.indexOf("single-shot") > -1) track.applyConstraints({advanced: [{focusMode: "single-shot"}]}).catch(() => {});
  } catch (e) {}
  const cv = document.createElement("canvas");
  const ctx2 = cv.getContext("2d", {willReadFrequently: true});
  let alive = true;
  async function loop() {
    if (!alive) return;
    requestAnimationFrame(loop);
    if (video.readyState < video.HAVE_ENOUGH_DATA) return;
    const vw = video.videoWidth, vh = video.videoHeight;
    if (!vw || !vh) return;
    const scale = Math.min(1, 960 / Math.max(vw, vh));
    cv.width = Math.round(vw * scale); cv.height = Math.round(vh * scale);
    try { ctx2.drawImage(video, 0, 0, cv.width, cv.height); } catch (e) { return; }
    contrastStretch(ctx2, cv.width, cv.height);
    const code = await decodeQRFromCanvas(cv, ctx2);
    const now = Date.now();
    if (code) {
      if (code !== lastScannedRaw || now - lastScannedAt > 4000) {
        lastScannedRaw = code; lastScannedAt = now;
        if (statusFn) statusFn("QR detectado");
        onText(code);
      }
    } else if (now - lastScannedAt > 1500) lastScannedRaw = "";
  }
  loop();
  return {
    stream: stream,
    stop: () => {
      alive = false;
      try {
        if (track.getCapabilities && track.getCapabilities().torch && flashOnLocal) track.applyConstraints({advanced: [{torch: false}]}).catch(() => {});
      } catch (e) {}
      stream.getTracks().forEach((t) => t.stop());
    },
    toggleFlash: async () => {
      try {
        const caps = track.getCapabilities();
        if (!caps || !caps.torch) { toast("Flash no disponible.", true); return false; }
        flashOnLocal = !flashOnLocal;
        await track.applyConstraints({advanced: [{torch: flashOnLocal}]});
        return flashOnLocal;
      } catch (e) { toast("No se pudo controlar el flash.", true); return flashOnLocal; }
    },
  };
}
let flashOnLocal = false;
let scanCam = null, mobileCam = null;
let mobileSessionId = "";
function setScanStatus(txt, live) {
  const t = $("#scanStatusText"); if (t) t.textContent = txt;
  const d = $("#scanDot"); if (d) d.className = "status-dot" + (live ? " live" : "");
  const ph = $("#scanPlaceholder"); if (ph) ph.style.display = live ? "none" : "";
  const ret = $("#scanReticle"); if (ret) ret.classList.toggle("hidden", !live);
}
async function startLocalScan() {
  if (scanCam) return;
  try {
    scanCam = await startCameraGeneric("scanVideo", (code) => { handleScannedText(code); }, (s) => setScanStatus(s, true));
    setScanStatus("Escaneando…", true);
    $("#btnScanStart").classList.add("hidden");
    $("#btnScanStop").classList.remove("hidden");
  } catch (e) {
    toast("No se pudo acceder a la cámara. Verifica los permisos del navegador.", true);
  }
}
function stopLocalScan() {
  if (scanCam) { scanCam.stop(); scanCam = null; }
  flashOnLocal = false; flashOn = false;
  setScanStatus("En espera", false);
  $("#btnScanStart").classList.remove("hidden");
  $("#btnScanStop").classList.add("hidden");
}
function mobileScanLog(msg) {
  const log = $("#scanMobileLog");
  if (log) log.innerHTML = '<div class="item"><div class="item-main"><div class="item-meta">' + esc(msg) + "</div></div></div>" + log.innerHTML;
  const st = $("#scanMobileStatus");
  if (st) st.textContent = msg;
}
async function startMobileScan() {
  if (mobileCam || !mobileSessionId) return;
  try {
    mobileCam = await startCameraGeneric("scanMobileVideo", (code) => { handleScannedText(code, {remoteSession: mobileSessionId}); }, null);
    const ph = $("#scanMobilePlaceholder"); if (ph) ph.style.display = "none";
    $("#btnMobileStart").classList.add("hidden");
    $("#btnMobileStop").classList.remove("hidden");
    mobileScanLog("Escaneando…");
  } catch (e) {
    mobileScanLog("No se pudo acceder a la cámara. Verifica los permisos.");
  }
}
function stopMobileScan() {
  if (mobileCam) { mobileCam.stop(); mobileCam = null; }
  flashOnLocal = false;
  const ph = $("#scanMobilePlaceholder"); if (ph) ph.style.display = "";
  $("#btnMobileStart").classList.remove("hidden");
  $("#btnMobileStop").classList.add("hidden");
}
function fillFormFromScanned(rec) {
  openRecordForm(null);
  const set = (id, v) => { const el = $("#rf-" + id); if (el && v !== "" && v !== null && v !== undefined) el.value = v; };
  set("encf", rec.encf); set("rnc_emisor", rec.rnc_emisor);
  if (rec.fecha) $("#rf-fecha").value = rec.fecha;
  if (rec.monto_total) $("#rf-monto_total").value = rec.monto_total;
  if (rec.itbis !== undefined && rec.itbis !== null) $("#rf-itbis").value = rec.itbis;
  set("codigo_seguridad", rec.codigo_seguridad);
  syncFormSubtotal();
  const rnc = $("#rf-rnc_emisor"); if (rnc) toggleRncWarn(rnc);
}

/* ---------- emparejamiento movil (sesion remota) ---------- */
let pairSessionId = "", pairEvents = null;
async function startPairing() {
  if (!currentReport) { toast("Selecciona un reporte primero.", true); return; }
  closeSheet("scanSheet");
  openSheet("scanSheet");
  try {
    const r = await api(API + "/606/scan-session", {method: "POST", body: {report_id: currentReport.id}});
    pairSessionId = r.id;
    const url = location.origin + r.url;
    $("#pairUrl").value = url;
    $("#pairBox").classList.remove("hidden");
    const qrBox = $("#pairQr");
    qrBox.innerHTML = "";
    try {
      if (window.qrcode) {
        const qr = qrcode(0, "M");
        qr.addData(url); qr.make();
        qrBox.innerHTML = qr.createImgTag(5, 8);
      } else qrBox.innerHTML = '<p class="hint">QR no disponible: copia el enlace.</p>';
    } catch (e) { qrBox.innerHTML = '<p class="hint">QR no disponible: copia el enlace.</p>'; }
    if (pairEvents) pairEvents.close();
    pairEvents = new EventSource(API + "/606/scan-session/" + r.id + "/events");
    pairEvents.onmessage = async (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "scan") { await reloadCurrent(); }
      } catch (e) {}
    };
    pairEvents.onerror = () => { /* reconexion automatica del navegador */ };
    toast("Emparejamiento listo: abre el enlace en el móvil.");
  } catch (e) { toast(e.message, true); }
}
async function closePairing() {
  if (pairEvents) { pairEvents.close(); pairEvents = null; }
  if (pairSessionId) {
    try { await api(API + "/606/scan-session/" + pairSessionId, {method: "DELETE"}); } catch (e) {}
    pairSessionId = "";
  }
  $("#pairBox").classList.add("hidden");
}

/* ---------- colaboracion en vivo (share) ---------- */
let shareCode = "", shareGuestId = "", shareEvents = null, shareIsHost = false;
function myGuestId() {
  try {
    let g = localStorage.getItem("f606-guest-id");
    if (!g) { g = "g_" + Math.random().toString(36).slice(2, 10); localStorage.setItem("f606-guest-id", g); }
    return g;
  } catch (e) { return "g_" + Math.random().toString(36).slice(2, 10); }
}
function renderShareBar(guests) {
  const bar = $("#sharePresence");
  if (!bar) return;
  if (!shareCode) { bar.classList.add("hidden"); bar.innerHTML = ""; return; }
  bar.classList.remove("hidden");
  const names = (guests || []).map((g) => '<span class="chip active">' + esc(g.name) + "</span>").join("");
  bar.innerHTML = '<span class="hint">En vivo (' + esc(shareCode) + '):</span> ' + names +
    ' <button type="button" class="btn-ghost btn-sm" id="btnShareLeave">' + (shareIsHost ? "Cerrar sesión" : "Salir") + "</button>";
  const b = $("#btnShareLeave");
  if (b) b.addEventListener("click", onShareLeaveClick);
}
async function onShareLeaveClick() {
  if (!shareCode) return;
  try {
    if (shareIsHost) await api(API + "/606/share/" + shareCode + "/close", {method: "POST", body: {}});
    else await api(API + "/606/share/" + shareCode + "/leave", {method: "POST", body: {guest_id: shareGuestId}});
  } catch (e) {}
  cleanupShare();
  toast("Sesión compartida terminada.");
}
function cleanupShare() {
  if (shareEvents) { shareEvents.close(); shareEvents = null; }
  shareCode = ""; shareIsHost = false;
  renderShareBar([]);
  const url = new URL(location.href);
  url.searchParams.delete("share");
  history.replaceState({}, "", url.toString());
}
async function joinShare(code) {
  try {
    // El guest_id lo genera el servidor, ligado a tu usuario de sesion
    const r = await api(API + "/606/share/" + code + "/join", {method: "POST", body: {}});
    shareGuestId = r.guest_id || shareGuestId;
    shareCode = code;
    if (r.report_id && (!currentReport || currentReport.id !== r.report_id)) {
      await openReport(r.report_id, true);
    }
    setActiveTab("606");
    show606Detail();
    renderShareBar(r.guests || []);
    if (shareEvents) shareEvents.close();
    shareEvents = new EventSource(API + "/606/share/" + code + "/events?me=" + encodeURIComponent(shareGuestId));
    shareEvents.onmessage = async (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "guests") renderShareBar(msg.guests || []);
        else if (msg.type === "kicked" && msg.guest_id === shareGuestId) {
          toast("El anfitrión te sacó de la sesión compartida.", true);
          cleanupShare();
        } else if (msg.type === "closed") {
          toast("La sesión compartida fue cerrada.");
          cleanupShare();
        } else if (msg.type === "op") {
          await reloadCurrent();
        }
      } catch (e) {}
    };
    toast("En sesión compartida: los cambios se ven en vivo.");
  } catch (e) { toast(e.message, true); }
}
async function createShareFlow() {
  if (!currentReport) { toast("Selecciona un reporte primero.", true); return; }
  try {
    const r = await api(API + "/606/share", {method: "POST", body: {report_id: currentReport.id}});
    shareIsHost = true;
    shareCode = r.code;
    await joinShare(r.code);
    shareIsHost = true;
    renderShareBar(r.guests || []);
    const url = location.origin + r.url;
    copyText(url);
    toast("Enlace de colaboración copiado.");
  } catch (e) { toast(e.message, true); }
}

/* ---------- importar TXT / CSV ---------- */
function impDetectDelimiter(lines) {
  const cands = [",", ";", "\t", "|"];
  let best = ",", bestScore = -1;
  cands.forEach((d) => {
    const counts = lines.map((l) => l.split(d).length - 1);
    const total = counts.reduce((a, b) => a + b, 0);
    const consistent = counts.filter((c) => c > 0 && c === counts[0]).length;
    const score = total + consistent * 2;
    if (total > 0 && score > bestScore) { bestScore = score; best = d; }
  });
  return best;
}
function impParseCsv(text, delim) {
  const rows = [];
  let row = [], field = "", inQ = false;
  const s = String(text || "");
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (inQ) {
      if (c === '"') {
        if (s[i + 1] === '"') { field += '"'; i++; }
        else inQ = false;
      } else field += c;
    } else if (c === '"') inQ = true;
    else if (c === delim) { row.push(field); field = ""; }
    else if (c === "\n" || c === "\r") {
      if (c === "\r" && s[i + 1] === "\n") i++;
      row.push(field); field = "";
      rows.push(row); row = [];
    } else field += c;
  }
  if (field !== "" || row.length) { row.push(field); rows.push(row); }
  return rows.map((r) => r.map((c) => String(c === null || c === undefined ? "" : c).trim())).filter((r) => r.some((c) => c !== ""));
}
function impNormHeader(s) {
  return String(s || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[^a-z0-9]/g, "");
}
function impGuessMapping(headers) {
  const map = {};
  headers.forEach((h, i) => {
    const n = impNormHeader(h);
    let key = null;
    if (/rnccomprador/.test(n)) key = "rnc_comprador";
    else if (/rncemisor/.test(n) || n === "rnc") key = "rnc_emisor";
    else if (/codigoseguridad|codigo/.test(n)) key = "codigo_seguridad";
    else if (/fechafirma/.test(n)) key = "fecha_firma";
    else if (/fechaemision/.test(n) || n === "fecha") key = "fecha";
    else if (/itbisretenido|retenido|retencion/.test(n)) key = "itbis_retenido";
    else if (/itbis/.test(n)) key = "itbis";
    else if (/exento/.test(n)) key = "exento";
    else if (/montototal/.test(n) || n === "total" || n === "monto") key = "monto_total";
    else if (/encf|ncf|comprobante/.test(n)) key = "encf";
    if (key && !(key in map)) map[key] = i;
  });
  return map;
}
let impState = {headers: [], rows: [], map: {}, custom: {}, rawRows: null};
function impRenderMapping() {
  const grid = $("#impMapGrid");
  const opts = impState.headers.map((h, i) => '<option value="' + i + '">' + esc(h || ("Columna " + (i + 1))) + "</option>").join("");
  grid.innerHTML = IMPORT_FIELDS.map((f) =>
    '<label>' + esc(f.label) +
    '<select class="mf-input imp-map-sel" data-field="' + f.key + '"><option value="">— No importar —</option>' + opts +
    '<option value="custom">Valor personalizado…</option></select>' +
    '<input class="mf-input imp-custom-val" data-field="' + f.key + '" placeholder="Valor para todas las filas" style="display:none;margin-top:4px"></label>').join("");
  grid.querySelectorAll(".imp-map-sel").forEach((sel) => {
    const f = sel.dataset.field;
    if (impState.map[f] !== undefined && impState.map[f] !== null && impState.map[f] !== "") sel.value = String(impState.map[f]);
    sel.addEventListener("change", () => {
      const customInp = grid.querySelector('.imp-custom-val[data-field="' + f + '"]');
      if (sel.value === "custom") { if (customInp) customInp.style.display = ""; impState.map[f] = "custom"; }
      else {
        if (customInp) customInp.style.display = "none";
        impState.map[f] = sel.value === "" ? null : Number(sel.value);
      }
      impRenderPreview();
    });
  });
  grid.querySelectorAll(".imp-custom-val").forEach((inp) => {
    inp.addEventListener("input", () => { impState.custom[inp.dataset.field] = inp.value; impRenderPreview(); });
  });
}
function impRenderPreview() {
  const prev = $("#impPreview");
  const dataRows = impState.rows.slice(0, 5);
  if (!dataRows.length) { prev.innerHTML = ""; return; }
  const used = IMPORT_FIELDS.filter((f) => impState.map[f.key] !== undefined && impState.map[f.key] !== null && impState.map[f.key] !== "");
  if (!used.length) { prev.innerHTML = '<div style="font-size:12px;color:var(--ink-soft)">Asigna al menos una columna.</div>'; return; }
  let html = '<table style="border-collapse:collapse;font-size:11px;min-width:100%"><thead><tr>' +
    used.map((f) => "<th style=\"text-align:left;padding:4px 8px;border-bottom:1px solid var(--line);white-space:nowrap\">" + esc(f.label) + "</th>").join("") +
    "</tr></thead><tbody>";
  dataRows.forEach((row) => {
    html += "<tr>" + used.map((f) => {
      const v = impState.map[f.key] === "custom" ? (impState.custom[f.key] || "") : (row[impState.map[f.key]] !== undefined && row[impState.map[f.key]] !== null ? row[impState.map[f.key]] : "");
      return '<td style="padding:4px 8px;border-bottom:1px solid var(--line);white-space:nowrap;max-width:180px;overflow:hidden;text-overflow:ellipsis">' + esc(v) + "</td>";
    }).join("") + "</tr>";
  });
  prev.innerHTML = html + "</tbody></table>";
}
function impRefreshFromRaw(rawRows) {
  const statusEl = $("#impCsvStatus");
  const nonEmpty = rawRows.filter((rw) => rw.some((c) => String(c === null || c === undefined ? "" : c).trim() !== ""));
  if (!nonEmpty.length) { statusEl.textContent = "El archivo no tiene filas con datos."; return; }
  const hasHeader = $("#impHasHeader").checked;
  if (hasHeader) {
    impState.headers = nonEmpty[0].map((c, i) => String(c === null || c === undefined ? "" : c).trim() || ("Columna " + (i + 1)));
    impState.rows = nonEmpty.slice(1);
    impState.map = impGuessMapping(impState.headers);
  } else {
    const nCols = Math.max.apply(null, nonEmpty.map((rw) => rw.length));
    impState.headers = Array.from({length: nCols}, (_, i) => "Columna " + (i + 1));
    impState.rows = nonEmpty;
    impState.map = {};
    IMPORT_FIELDS.forEach((f, idx) => { if (idx < impState.headers.length) impState.map[f.key] = idx; });
  }
  impState.rawRows = nonEmpty;
  $("#impMapWrap").classList.remove("hidden");
  $("#impDoImport").disabled = false;
  statusEl.textContent = impState.headers.length + " columnas detectadas · " + impState.rows.length + " filas de datos.";
  impRenderMapping();
  impRenderPreview();
}
async function impDoImportCsv() {
  if (!currentReport) { toast("Selecciona un reporte primero.", true); return; }
  const rows = impState.rows.map((row) => {
    const obj = {};
    IMPORT_FIELDS.forEach((f) => {
      const m = impState.map[f.key];
      if (m === undefined || m === null || m === "") return;
      let v = m === "custom" ? (impState.custom[f.key] || "") : (row[m] !== undefined && row[m] !== null ? row[m] : "");
      if (f.key === "exento") v = /^(si|sí|s|yes|y|true|1|x|verdadero|v)$/i.test(String(v).trim());
      obj[f.key] = v;
    });
    return obj;
  });
  try {
    const r = await api(API + "/606/import/csv", {method: "POST", body: {report_id: currentReport.id, rows: rows}});
    await reloadCurrent();
    closeSheet("importSheet");
    let msg = (r.status === "partial" ? "Importación parcial. " : r.status === "rejected" ? "Importación rechazada. " : "") + "Importados " + r.imported;
    if (r.skipped) msg += " · Duplicados omitidos " + r.skipped;
    if (r.errors) msg += " · Errores " + r.errors + (r.err_list && r.err_list.length ? " (" + r.err_list.slice(0, 3).join("; ") + ")" : "");
    toast(msg, r.status !== "complete");
  } catch (e) { toast(e.message, true); }
}
function setImpTab(which) {
  const txt = which === "txt";
  const tTxt = $("#impTabTxt"), tCsv = $("#impTabCsv");
  const pTxt = $("#impTxtPanel"), pCsv = $("#impCsvPanel");
  if (tTxt) tTxt.classList.toggle("active", txt);
  if (tCsv) tCsv.classList.toggle("active", !txt);
  if (pTxt) pTxt.classList.toggle("hidden", !txt);
  if (pCsv) pCsv.classList.toggle("hidden", txt);
}
async function impImportTxt(text) {
  const statusEl = $("#impTxtStatus");
  try {
    const prev = await api(API + "/606/import/txt", {method: "POST", body: {text: text, preview: true}});
    if (prev.rnc_mismatch) {
      const ok = await confirmDialog({title: "RNC no coincide", message: "El TXT es del RNC " + prev.import_rnc + " y tu empresa registrada es " + prev.company_rnc + ". ¿Importar igual?", confirmText: "Importar igual", danger: true});
      if (!ok) { statusEl.textContent = "Importación cancelada: RNC no coincide."; return; }
    }
    if (prev.existing_count > 0) {
      const ok = await confirmDialog({title: "Periodo ya existe", message: "Ya existe el reporte " + periodLabel(prev.period) + " con " + prev.existing_count + " factura(s). ¿Agregar las del TXT? Las duplicadas se omitirán.", confirmText: "Agregar", danger: false});
      if (!ok) { statusEl.textContent = "Importación cancelada."; return; }
    }
    const r = await api(API + "/606/import/txt", {method: "POST", body: {text: text, force_rnc: true}});
    await loadReports();
    if (r.report_id) await openReport(r.report_id);
    await loadMeta();
    closeSheet("importSheet");
    let msg = (r.status === "partial" ? "Importación parcial. " : r.status === "rejected" ? "Importación rechazada. " : "") + "Importados " + r.imported;
    if (r.skipped) msg += " · Duplicados omitidos " + r.skipped;
    if (r.errors) msg += " · Errores " + r.errors + (r.err_list && r.err_list.length ? " (" + r.err_list.slice(0, 3).join("; ") + ")" : "");
    toast(msg, r.status !== "complete");
  } catch (e) {
    if (e.data && e.data.code === "rnc_mismatch") {
      statusEl.textContent = e.message;
      return;
    }
    toast(e.message, true);
  }
}

/* ---------- menus Exportar / Acciones del detalle (mismo patron que Gastos) ---------- */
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

/* ---------- ajustes ---------- */
async function saveSettings(ev) {
  if (ev) ev.preventDefault();
  const body = {
    tax_id: digitsOnly($("#set-tax_id").value),
    allow_past_dates: $("#set-allow_past").checked,
    allowed_ncf_prefixes: $("#set-prefixes").value.trim(),
    retencion_pct: parseFloat($("#set-ret_pct").value) || 0,
  };
  try {
    const r = await api(API + "/606/settings", {method: "POST", body: body});
    if (meta) meta.settings = r;
    closeSheet("settingsSheet");
    toast("Configuración guardada.");
  } catch (e) { toast(e.message, true); }
}
function openSettings() {
  if (!meta) return;
  $("#set-tax_id").value = meta.settings.tax_id || "";
  $("#set-allow_past").checked = meta.settings.allow_past_dates !== false;
  $("#set-prefixes").value = meta.settings.allowed_ncf_prefixes || "";
  $("#set-ret_pct").value = meta.settings.retencion_pct;
  openSheet("settingsSheet");
}

/* ---------- init ---------- */
function bindSheetClosers() {
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-sheet-close]");
    if (b) { const bd = b.closest(".sheet-backdrop"); if (bd) { closeSheet(bd.id); } }
  });
  document.addEventListener("click", (e) => {
    if (e.target.classList && e.target.classList.contains("sheet-backdrop")) closeSheet(e.target.id);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") $$(".sheet-backdrop:not(.hidden)").forEach((b) => closeSheet(b.id));
  });
}
async function init() {
  const params = new URLSearchParams(location.search);
  const scanParam = params.get("scan") || "";
  try { me = await api("/erp/api/me"); }
  catch (e) { location.href = "/erp/"; return; }
  currency = me.currency || currency;
  const av = $("#btnAvatar");
  if (av && me.name) av.textContent = me.name.trim().charAt(0).toUpperCase();
  setupSheetDrag();
  bindSheetClosers();
  attachCalendars(document);
  initAIChat();
  initModuleTabs({
    tabs: [
      {id: "inicio", label: "Impuestos", icon: "landmark"},
      {id: "606", label: "606", icon: "receipt"},
      {id: "607", label: "607", icon: "file", go: () => toast("El 607 llegará en una próxima versión.")},
      {id: "608", label: "608", icon: "file", go: () => toast("El 608 llegará en una próxima versión.")},
    ],
    onTab: (id) => {
      if (id === "inicio") renderHubSub();
      if (id === "606") show606List(); // entrar al 606: primero los reportes
      updateFabVisibility();
    },
  });
  setupTapFocus($("#scanVideo"), () => scanCam && scanCam.stream ? scanCam.stream.getVideoTracks()[0] : null);
  setupTapFocus($("#scanMobileVideo"), () => mobileCam && mobileCam.stream ? mobileCam.stream.getVideoTracks()[0] : null);

  if (scanParam) {
    mobileSessionId = scanParam;
    $("#mainView").classList.add("hidden");
    $("#moduleTabbar").classList.add("hidden");
    const fab = $("#btnAddRecordFab"); if (fab) fab.classList.add("hidden");
    $("#scanMobileView").classList.remove("hidden");
    $("#btnMobileStart").addEventListener("click", startMobileScan);
    $("#btnMobileStop").addEventListener("click", stopMobileScan);
    return;
  }

  try {
    await loadMeta();
    await loadReports();
    const initialId = pickInitialReport();
    // En segundo plano (sin tocar la URL): el hub es la vista por defecto y
    // el 606 solo se abre con ?seccion=606, una accion directa o al tocar su tarjeta.
    if (initialId) await openReport(initialId, true, true);
    else { renderRecords(); updateReportTitle(); }
  } catch (e) {
    console.error("Impuestos 606: error al cargar", e);
  } finally {
    const skel = $("#moduleSkeleton"); if (skel) skel.remove();
  }
  renderHubSub();

  const accion = params.get("accion") || "";
  const direct606 = params.get("seccion") === "606" || !!accion || !!params.get("share") || !!params.get("q");
  if (!direct606) setActiveTab("inicio");
  else if (accion !== "reportes") { setActiveTab("606"); show606Detail(); }
  window.addEventListener("popstate", () => {
    const p = new URLSearchParams(location.search);
    if (p.get("seccion") === "606") { if (activeTabId === "inicio") setActiveTab("606"); }
    else if (activeTabId === "606" && !p.get("accion") && !p.get("share")) setActiveTab("inicio");
  });
  searchQ = params.get("q") || "";
  if (searchQ && $("#searchInput")) $("#searchInput").value = searchQ;
  if (searchQ) renderRecords();
  if (accion === "reportes") { setActiveTab("606"); show606List(); }
  else if (accion === "nueva-factura") startAddRow();
  else if (accion === "escanear") { openSheet("scanSheet"); setTimeout(startLocalScan, 350); }
  else if (accion === "buscar") { openSheet("searchSheet"); setTimeout(() => { const i = $("#globalSearchInput"); if (i) i.focus(); }, 80); if (searchQ) runGlobalSearch(searchQ); }

  const shareParam = params.get("share") || "";
  if (shareParam) joinShare(shareParam);
  renderOfflineBar();
  window.addEventListener("online", () => { renderOfflineBar(); flushQueue(); });
  window.addEventListener("offline", renderOfflineBar);
  if (navigator.onLine && loadQueue().length) flushQueue();
}
function bindOnce(sel, evt, fn) { const el = $(sel); if (el) el.addEventListener(evt, fn); }
document.addEventListener("DOMContentLoaded", () => {
  /* form de factura */
  bindOnce("#recordForm", "submit", submitRecordForm);
  bindOnce("#rf-fecha", "blur", (e) => autoFillFecha(e.target));
  bindOnce("#rf-monto_total", "input", () => {
    if (!$("#rf-exento").checked) {
      const total = parseFloat($("#rf-monto_total").value) || 0;
      const itbis = total > 0 ? Math.round(total / 118 * 18 * 100) / 100 : 0;
      const itEl = $("#rf-itbis");
      if (itEl && !itEl.dataset.touched) itEl.value = itbis > 0 ? itbis.toFixed(2) : "";
    }
    syncFormSubtotal();
  });
  bindOnce("#rf-itbis", "input", (e) => { e.target.dataset.touched = "1"; syncFormSubtotal(); });
  bindOnce("#rf-exento", "change", () => {
    applyExentoUI();
    if (!$("#rf-exento").checked) {
      const total = parseFloat($("#rf-monto_total").value) || 0;
      const itbis = total > 0 ? Math.round(total / 118 * 18 * 100) / 100 : 0;
      $("#rf-itbis").value = itbis > 0 ? itbis.toFixed(2) : "";
    }
    syncFormSubtotal();
  });
  ["rf-isc", "rf-otros_impuestos", "rf-propina_legal"].forEach((id) => bindOnce("#" + id, "input", syncFormSubtotal));
  bindOnce("#rf-aplicar_retencion", "change", () => {
    const el = $("#rf-itbis_retenido");
    if ($("#rf-aplicar_retencion").checked) el.value = computedRetencionFrom($("#rf-exento").checked ? 0 : (parseFloat($("#rf-itbis").value) || 0)).toFixed(2);
    else el.value = "";
  });
  bindOnce("#rf-rnc_emisor", "input", (e) => toggleRncWarn(e.target));
  bindOnce("#rf-tipo_retencion_isr", "change", () => {
    const mrr = $("#rf-monto_retencion_renta");
    if (mrr && String(mrr.value).trim() === "" && $("#rf-tipo_retencion_isr").value) mrr.value = "0.00";
  });
  /* detalle */
  bindOnce("#btnDetailEdit", "click", () => { if (detailRecord) { closeSheet("recordDetailSheet"); openRecordForm(detailRecord); } });
  bindOnce("#btnDetailQuick", "click", () => { if (detailRecord) { const id = detailRecord.id; closeSheet("recordDetailSheet"); startInlineEdit(id); } });
  bindOnce("#btnDetailExtras", "click", () => { if (detailRecord) { closeSheet("recordDetailSheet"); openExtras([detailRecord]); } });
  bindOnce("#btnDetailDelete", "click", async () => {
    if (!detailRecord) return;
    const rec = detailRecord;
    closeSheet("recordDetailSheet");
    await undoableDelete({
      title: "Eliminar factura", message: "Se eliminará el comprobante " + (rec.encf || "") + ".",
      doneText: "Factura eliminada",
      optimistic: () => { pendingDeleteIds.add(rec.id); renderRecords(); updateReportTitle(); },
      restore: () => { pendingDeleteIds.delete(rec.id); renderRecords(); updateReportTitle(); },
      execute: async () => {
        pendingDeleteIds.delete(rec.id);
        const out = await apiOrQueue({kind: "delete", id: rec.id}, () => api(API + "/606/records/" + rec.id, {method: "DELETE"}));
        if (out.queued) { if (currentReport && currentReport.records) currentReport.records = currentReport.records.filter((r) => r.id !== rec.id); toast("Sin conexión: el borrado quedó en cola."); }
        else if (currentReport && currentReport.records) currentReport.records = currentReport.records.filter((r) => r.id !== rec.id);
        renderRecords(); updateReportTitle();
      },
    });
  });
  /* extras */
  bindOnce("#extrasForm", "submit", submitExtras);
  /* lista de registros (delegacion) */
  const tbody = $("#invTableBody");
  if (tbody) {
    tbody.addEventListener("click", (e) => {
      const menuBtn = e.target.closest("[data-rec-menu]");
      if (menuBtn) { const rec = findRecord(menuBtn.dataset.recMenu); if (rec) openRecordDetail(rec); return; }
      const quickBtn = e.target.closest("[data-quick]");
      if (quickBtn) { startInlineEdit(quickBtn.dataset.quick); return; }
      if (e.target.closest("[data-add-save]")) { saveAddRow(); return; }
      if (e.target.closest("[data-add-cancel]")) { addingRow = false; renderRecords(); return; }
      const saveBtn = e.target.closest("[data-save-edit]");
      if (saveBtn) { saveInlineEdit(saveBtn.dataset.saveEdit); return; }
      if (e.target.closest("[data-cancel-edit]")) { editingId = ""; renderRecords(); return; }
      const cb = e.target.closest("[data-cb]");
      if (cb) { toggleSelect(cb.dataset.cb, Number(cb.dataset.idx), e.shiftKey); return; }
      const ex = e.target.closest("[data-ex]");
      if (ex) { handleExentoClick(ex.dataset.ex, Number(ex.dataset.idx), e.shiftKey); return; }
      const ret = e.target.closest("[data-ret]");
      if (ret) { handleRetencionClick(ret.dataset.ret, Number(ret.dataset.idx), e.shiftKey); return; }
    });
    tbody.addEventListener("dblclick", (e) => {
      if (e.target.tagName === "INPUT" || e.target.tagName === "BUTTON") return;
      const tr = e.target.closest("tr[data-id]");
      if (tr) startInlineEdit(tr.dataset.id);
    });
    tbody.addEventListener("input", (e) => {
      const tr = e.target.closest("tr[data-id], tr.add-row");
      if (!tr) return;
      if (tr.classList.contains("add-row")) {
        if (e.target.matches('[data-add-field="monto_total"]') || e.target.matches('[data-add-field="itbis"]')) addRecalc(tr);
        if (e.target.matches('[data-add-field="rnc_emisor"]')) toggleRncWarn(e.target);
        return;
      }
      if (e.target.matches('[data-field="monto_total"]') || e.target.matches('[data-field="itbis"]')) inlineRecalc(tr);
    });
    tbody.addEventListener("change", (e) => {
      const tr = e.target.closest("tr[data-id], tr.add-row");
      if (!tr) return;
      if (tr.classList.contains("add-row")) {
        if (e.target.matches('[data-add-field="exento"]')) addRecalc(tr);
        if (e.target.matches('[data-add-field="fecha"]')) autoFillFecha(e.target);
        return;
      }
      if (e.target.matches('[data-field="exento"]')) inlineRecalc(tr);
      if (e.target.matches('[data-field="fecha"]')) autoFillFecha(e.target);
    });
    tbody.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || e.target.tagName !== "INPUT") return;
      const trAdd = e.target.closest("tr.add-row");
      if (trAdd) { e.preventDefault(); saveAddRow(); return; }
      if (!editingId) return;
      const tr = e.target.closest("tr[data-id]");
      if (tr && tr.dataset.id === editingId) { e.preventDefault(); saveInlineEdit(editingId); }
    });
  }
  bindOnce("#selectAll", "change", (e) => {
    const vis = visibleRecords();
    selected.clear();
    if (e.target.checked) vis.forEach((r) => selected.add(r.id));
    renderRecords();
  });
  /* seleccion */
  bindOnce("#btnCancelSelect", "click", () => { selected.clear(); renderRecords(); });
  bindOnce("#btnBulkExtras", "click", () => {
    const recs = Array.from(selected).map(findRecord).filter(Boolean);
    if (recs.length) openExtras(recs);
  });
  bindOnce("#btnBulkDelete", "click", () => bulkDeleteWithUndo(Array.from(selected)));
  bindOnce("#btnBulkExport", "click", () => {
    exportTarget = {reportId: currentReport ? currentReport.id : "", ids: Array.from(selected)};
    $("#exportTitle").textContent = "Exportar selección (" + exportTarget.ids.length + ")";
    openSheet("exportSheet");
  });
  /* busqueda local */
  bindOnce("#searchInput", "input", (e) => { searchQ = e.target.value.trim(); renderRecords(); });
  bindOnce("#btnGlobalSearch", "click", () => {
    openSheet("searchSheet");
    setTimeout(() => { const i = $("#globalSearchInput"); if (i) i.focus(); }, 80);
  });
  bindOnce("#globalSearchInput", "input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => runGlobalSearch(e.target.value), 300);
  });
  const gres = $("#globalSearchResults");
  if (gres) gres.addEventListener("click", async (e) => {
    const item = e.target.closest("[data-search-rec]");
    if (!item) return;
    closeSheet("searchSheet");
    await openReport(item.dataset.searchReport, true);
    show606Detail();
    const rec = findRecord(item.dataset.searchRec);
    if (rec) openRecordDetail(rec);
  });
  /* cabecera / reportes */
  bindOnce("#btnRefresh", "click", () => reloadCurrent());
  bindOnce("#btnOpen606", "click", goTo606);
  bindOnce("#btnBackReports", "click", show606List);
  bindOnce("#btnBackImpuestosList", "click", goHub);
  bindOnce("#btnSoon607", "click", () => toast("El 607 llegará en una próxima versión."));
  bindOnce("#btnSoon608", "click", () => toast("El 608 llegará en una próxima versión."));
  const addMenu = $("#addInvoiceMenuSheet");
  if (addMenu) addMenu.addEventListener("click", (e) => {
    const b = e.target.closest("[data-add-action]");
    if (!b) return;
    closeSheet("addInvoiceMenuSheet");
    const act = b.dataset.addAction;
    if (act === "manual") startAddRow();
    else if (act === "scan") { openSheet("scanSheet"); setTimeout(startLocalScan, 350); }
    else if (act === "import") { setImpTab("csv"); openSheet("importSheet"); }
  });
  bindOnce("#btnAddRecordFab", "click", () => {
    const det = $("#view606Detail");
    const inDetail = activeTabId === "606" && det && !det.classList.contains("hidden");
    if (inDetail) { if (currentReport) openSheet("addInvoiceMenuSheet"); else createReportFlow(); }
    else createReportFlow();
  });
  bindOnce("#settingsForm", "submit", saveSettings);
  /* menus Exportar / Acciones del detalle */
  $$('[data-action="export-menu"],[data-action="actions-menu"]').forEach((btn) => btn.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleMenu(btn.dataset.action === "export-menu" ? $("#exportMenu") : $("#actionsMenu"), btn);
  }));
  document.addEventListener("click", (e) => { if (e.target.closest && !e.target.closest(".export-wrap")) closeMenus(); });
  $$("#exportMenu [data-export]").forEach((el) => el.addEventListener("click", () => {
    closeMenus();
    if (!currentReport) { toast("Selecciona un reporte primero.", true); return; }
    doExport(el.dataset.export, currentReport.id, null);
  }));
  $$("#actionsMenu [data-report-action]").forEach((el) => el.addEventListener("click", () => {
    closeMenus();
    const kind = el.dataset.reportAction;
    const rep = currentReport ? (reportsCache.find((r) => r.id === currentReport.id) || currentReport) : null;
    if (kind === "manual") startAddRow();
    else if (kind === "scan") { openSheet("scanSheet"); setTimeout(startLocalScan, 350); }
    else if (kind === "import") { setImpTab("csv"); openSheet("importSheet"); }
    else if (kind === "share") { if (shareCode) onShareLeaveClick(); else createShareFlow(); }
    else if (kind === "settings") openSettings();
    else if (kind === "rename") { if (rep) renameReportFlow(rep); }
    else if (kind === "delete") { if (rep) deleteReportFlow(rep); }
  }));
  const expSheet = $("#exportSheet");
  if (expSheet) expSheet.addEventListener("click", (e) => {
    const b = e.target.closest("[data-export]");
    if (!b || !exportTarget) return;
    closeSheet("exportSheet");
    doExport(b.dataset.export, exportTarget.reportId, exportTarget.ids);
  });
  const repList = $("#reportList");
  if (repList) repList.addEventListener("click", (e) => {
    const menuBtn = e.target.closest("[data-report-menu]");
    const card = e.target.closest("[data-report-card]");
    const id = menuBtn ? menuBtn.dataset.reportMenu : (card ? card.dataset.reportCard : "");
    if (!id) return;
    const rep = reportsCache.find((r) => r.id === id);
    if (!rep) return;
    if (menuBtn) {
      reportActionId = id;
      $("#reportActionsTitle").textContent = "Reporte " + periodLabel(rep.period);
      openSheet("reportActionsSheet");
    } else openReport(id);
  });
  const repAct = $("#reportActionsSheet");
  if (repAct) repAct.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-rep-action]");
    if (!b) return;
    const rep = reportsCache.find((r) => r.id === reportActionId);
    closeSheet("reportActionsSheet");
    if (!rep) return;
    const act = b.dataset.repAction;
    if (act === "ver") openReport(rep.id);
    else if (act === "txt" || act === "csv" || act === "xlsx") doExport(act, rep.id, null);
    else if (act === "rename") renameReportFlow(rep);
    else if (act === "share") { await openReport(rep.id, true); createShareFlow(); }
    else if (act === "delete") deleteReportFlow(rep);
  });
  /* escaneo */
  bindOnce("#btnScanStart", "click", startLocalScan);
  bindOnce("#btnScanStop", "click", stopLocalScan);
  bindOnce("#btnFlash", "click", async () => {
    if (!scanCam) return;
    flashOnLocal = await scanCam.toggleFlash();
    flashOn = flashOnLocal;
    $("#btnFlash").textContent = flashOnLocal ? "Flash: sí" : "Flash";
  });
  bindOnce("#btnPairMobile", "click", startPairing);
  bindOnce("#btnPairClose", "click", closePairing);
  bindOnce("#btnCopyPair", "click", () => copyText($("#pairUrl").value));
  bindOnce("#btnPasteFill", "click", () => {
    const rec = parseFacturaUrl($("#scanPasteUrl").value);
    if (!rec) { toast("No se reconocieron datos en la URL pegada.", true); return; }
    closeSheet("scanSheet");
    fillFormFromScanned(rec);
  });
  bindOnce("#btnDgiiLookup", "click", async () => {
    const url = $("#scanPasteUrl").value.trim();
    if (!url) { toast("Pega primero la URL del timbre.", true); return; }
    try {
      const r = await api(API + "/606/dgii-lookup", {method: "POST", body: {url: url, fetch: true}});
      closeSheet("scanSheet");
      fillFormFromScanned(r.fields || {});
      toast(r.fetched ? "Datos consultados en la DGII." : "Datos tomados de la URL.");
    } catch (e) { toast(e.message, true); }
  });
  const scanSheetEl = $("#scanSheet");
  if (scanSheetEl) {
    const obs = new MutationObserver(() => {
      if (scanSheetEl.classList.contains("hidden")) { stopLocalScan(); }
    });
    obs.observe(scanSheetEl, {attributes: true, attributeFilter: ["class"]});
  }
  /* importar */
  bindOnce("#impTabTxt", "click", () => setImpTab("txt"));
  bindOnce("#impTabCsv", "click", () => setImpTab("csv"));
  bindOnce("#btnImportTxtList", "click", () => { setImpTab("txt"); openSheet("importSheet"); });
  bindOnce("#impTxtFile", "change", async (e) => {
    const f = e.target.files && e.target.files[0];
    if (!f) return;
    impImportTxt(await f.text());
    e.target.value = "";
  });
  bindOnce("#impCsvFile", "change", (e) => {
    const f = e.target.files && e.target.files[0];
    if (!f) return;
    const rd = new FileReader();
    rd.onload = () => {
      const text = String(rd.result || "").replace(/^\uFEFF/, "");
      const lines = text.split(/\r?\n/).filter((l) => l.trim() !== "").slice(0, 5);
      if (!lines.length) { $("#impCsvStatus").textContent = "El archivo está vacío."; return; }
      impRefreshFromRaw(impParseCsv(text, impDetectDelimiter(lines)));
    };
    rd.readAsText(f);
    e.target.value = "";
  });
  bindOnce("#impPasteBtn", "click", () => {
    const text = $("#impCsvPaste").value;
    if (!text.trim()) { $("#impCsvStatus").textContent = "Pega contenido CSV primero."; return; }
    const lines = text.split(/\r?\n/).filter((l) => l.trim() !== "").slice(0, 5);
    impRefreshFromRaw(impParseCsv(text, impDetectDelimiter(lines)));
  });
  bindOnce("#impHasHeader", "change", () => { if (impState.rawRows) impRefreshFromRaw(impState.rawRows); });
  bindOnce("#impDoImport", "click", impDoImportCsv);
  /* respaldo */
  bindOnce("#btnBackupExport", "click", async () => {
    try { await downloadBlob(API + "/606/backup", "impuestos-606-backup.json"); toast("Respaldo exportado."); }
    catch (e) { toast(e.message, true); }
  });
  bindOnce("#backupFile", "change", async (e) => {
    const f = e.target.files && e.target.files[0];
    if (!f) return;
    try {
      const data = JSON.parse(await f.text());
      const r = await api(API + "/606/backup/import", {method: "POST", body: data});
      await reloadCurrent();
      toast("Respaldo importado: " + r.reports + " reporte(s) nuevo(s), " + r.records + " factura(s) nueva(s)" + (r.skipped ? " · omitidos (ya existían): " + r.skipped : "") + (r.verified === false ? " (respaldo sin firma: no verificado)" : "") + ".");
    } catch (err) { toast(err.message, true); }
    e.target.value = "";
  });
  init();
});
