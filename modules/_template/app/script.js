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
const API = "/erp/api/modules/mimodulo"; // <-- la de tu modulo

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

/* ---------- demo de la plantilla (borra al copiar) ---------- */
async function init() {
  try { await api("/erp/api/me"); }
  catch (e) { location.href = "/erp/"; return; }
  setupSheetDrag();
document.addEventListener("click", (e) => { const b = e.target.closest("[data-sheet-close]"); if (b) { const bd = b.closest(".sheet-backdrop"); if (bd) { resetSheetTransform(bd); bd.classList.add("hidden"); } } });
  document.addEventListener("click", (e) => { if (e.target.classList.contains("sheet-backdrop")) e.target.classList.add("hidden"); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { $$(".sheet-backdrop:not(.hidden)").forEach((b) => resetSheetTransform(b) || b.classList.add("hidden")); closeCalendar(); } });
  attachCalendars(document);
  initAIChat();
  initModuleTabs({
    tabs: [
      {id: "uno", label: "Uno", icon: "file"},
      {id: "dos", label: "Dos", icon: "list"},
    ],
    onTab: (id) => { /* cargar datos de la sección */ },
  });
  /* Atajos del Home (long-press): ?accion=<tab|accion-propia> */
  const accion = new URLSearchParams(location.search).get("accion") || "";
  if (accion && moduleTabsCfg.some((t) => t.id === accion)) setActiveTab(accion);
  const on = (sel, fn) => { const el = $(sel); if (el) el.addEventListener("click", fn); };
  on("#demoToast", () => toast("Guardado ✔"));
  on("#demoToastErr", () => toast("Algo salió mal", true));
  on("#demoToastUndo", () => toast("Elemento eliminado", {actionLabel: "Deshacer", onAction: () => toast("Restaurado")}));
  on("#demoSheet", () => openSheet("demoSheetEl"));
  on("#demoSheetClose", () => closeSheet("demoSheetEl"));
  on("#demoConfirm", async () => { if (await confirmDialog({title: "¿Eliminar?", message: "Esta acción no se puede deshacer.", danger: true, confirmText: "Eliminar"})) toast("Confirmado"); });
  on("#demoPrompt", async () => { const v = await promptDialog({title: "Nueva clave", label: "Clave temporal", password: true, required: false}); if (v !== null) toast("Valor: " + v); });
  on("#demoCalBtn", (e) => openCalendar(e.currentTarget, {value: $("#demoCal").value, onPick: (iso) => { $("#demoCal").value = iso; }}));
  on("#demoLoad", async () => { try { await api("/erp/api/modules"); } catch (e) { toast(e.message, true); } });
  $$("#demoList [data-demo-del]").forEach((b) => b.addEventListener("click", async () => {
    const item = b.closest(".item");
    await undoableDelete({
      title: "Eliminar elemento", message: "Demo: no se llama a ninguna API.", doneText: "Elemento eliminado (demo)",
      optimistic: () => item.remove(),
      restore: () => { $("#demoList").appendChild(item); },
      execute: async () => { /* en tu modulo: await api(BORRAR, …) */ },
    });
  }));
}
init();
