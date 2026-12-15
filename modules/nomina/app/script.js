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
const API = "/erp/api/modules/nomina";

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
  moreVertical: '<circle cx="12" cy="5" r="1.8" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.8" fill="currentColor" stroke="none"/><circle cx="12" cy="19" r="1.8" fill="currentColor" stroke="none"/>',
  lock: '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
  unlock: '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 9.9-1"/>',
  eye: '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>',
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


/* ================= NOMINA (modulo independiente) ================= */
let me = null, currency = "RD$";
let employeesCache = [], periodsCache = [], periodDetail = null, periodFull = null, holidaysCache = [], paySettings = null;
let periodFilter = ""; /* "" | "pendientes" | "pagadas" (cards de resumen) */
let empFilter = "activos"; /* por defecto solo activos; inactivos/todos con el filtro */
let editingEmployee = null, entryEmpId = null, detailOpen = false;
const pendingEmployees = new Set(), pendingPeriods = new Set(), pendingEntries = new Set(), pendingDeductions = new Set();
const MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
function fmtC(cents) { return currency + " " + (Number(cents || 0) / 100).toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2}); }
function fmtMoney(cents) { return fmtC(cents); }
function dmy(iso) { if (!iso) return ""; const p = String(iso).slice(0, 10).split("-"); return p.length === 3 ? p[2] + "/" + p[1] + "/" + p[0] : String(iso); }
function tipoPagoLabel(t) {
  return {nomina: "Nómina", regalia: "Regalía de Navidad", bonificacion: "Bonificación", gratificacion: "Gratificación", otro: "Pago especial"}[t] || "Pago";
}
function periodLabel(p) {
  if (p.tipo && p.tipo !== "nomina") return p.titulo || (tipoPagoLabel(p.tipo) + " " + p.year);
  return (p.half === 1 ? "1ra quincena" : "2da quincena") + " · " + MESES[p.month - 1] + " " + p.year;
}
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
    paySettings = p;
    if ($("#payDias")) $("#payDias").value = (p.dias_mes == null ? "" : p.dias_mes);
    if ($("#payHoras")) $("#payHoras").value = (p.horas_jornada == null ? "" : p.horas_jornada);
    if ($("#payRecExtra")) $("#payRecExtra").value = (p.rec_extra == null ? "" : p.rec_extra);
    if ($("#payRec100")) $("#payRec100").value = (p.rec_100 == null ? "" : p.rec_100);
    if ($("#payRecNoct")) $("#payRecNoct").value = (p.rec_noct == null ? "" : p.rec_noct);
    if ($("#payVacPolicy")) $("#payVacPolicy").value = p.vacation_policy === "advance" ? "advance" : "strict";
  } catch (e) {}
}
$("#btnSavePaySettings").addEventListener("click", async () => {
  try {
    await api(API + "/settings", {method: "POST", body: {
      dias_mes: $("#payDias").value, horas_jornada: $("#payHoras").value,
      rec_extra: $("#payRecExtra").value, rec_100: $("#payRec100").value, rec_noct: $("#payRecNoct").value,
      vacation_policy: $("#payVacPolicy") ? $("#payVacPolicy").value : "strict"}});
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
  const shown = periodFilter === "pendientes" ? pend : periodFilter === "pagadas" ? pag : list;
  const activeEmps = employeesCache.filter((e) => e.estado === "activo").length;
  $("#nomSummary").innerHTML =
    '<button type="button" class="sum-card filterable' + (periodFilter === "pendientes" ? " active" : "") + '" data-period-filter="pendientes" aria-pressed="' + (periodFilter === "pendientes") + '"><span class="sum-label">Pendientes</span><span class="sum-amount">' + pend.length + '</span><span class="sum-sub">corridas abiertas</span></button>' +
    '<button type="button" class="sum-card ok filterable' + (periodFilter === "pagadas" ? " active" : "") + '" data-period-filter="pagadas" aria-pressed="' + (periodFilter === "pagadas") + '"><span class="sum-label">Pagadas</span><span class="sum-amount">' + pag.length + "</span></button>" +
    '<div class="sum-card"><span class="sum-label">Empleados</span><span class="sum-amount">' + activeEmps + '</span><span class="sum-sub">activos</span></div>' +
    '<div class="sum-card"><span class="sum-label">Total pendientes</span><span class="sum-amount">' + esc(fmtC(pend.reduce((s, p) => s + (p.total_cents || 0), 0))) + "</span></div>";
  $$("#nomSummary [data-period-filter]").forEach((b) => b.addEventListener("click", () => {
    periodFilter = periodFilter === b.dataset.periodFilter ? "" : b.dataset.periodFilter;
    renderPeriodsList(periodsCache);
  }));
  $("#periodList").innerHTML = shown.map((p) => {
    const esEsp = p.tipo && p.tipo !== "nomina";
    const meta = [(esEsp ? esc(tipoPagoLabel(p.tipo)) + " · " + esc(dmy(p.fecha)) : null),
      (p.employees == null ? "" : p.employees + " empleado(s)"),
      esc(fmtC(p.total_cents || 0)),
      p.pagada ? "pagada " + esc(dmy(p.fecha_pago)) : "pendiente"].filter(Boolean).join(" · ");
    return '<article class="report-card period-card' + (p.pagada ? " period-paid" : "") + '">' +
      '<div class="period-card-main" data-open-period="' + p.id + '" tabindex="0" role="button" aria-label="Abrir ' + esc(periodLabel(p)) + '">' +
      '<div class="report-title">' + esc(periodLabel(p)) + (p.pagada ? ' <span class="badge badge-paid">Pagada</span>' : "") + "</div>" +
      '<div class="report-period">' + meta + "</div></div>" +
      '<div class="period-card-actions">' +
      '<button type="button" class="btn-ghost btn-sm" data-period-actions="' + p.id + '" aria-haspopup="menu" aria-expanded="false" aria-label="Acciones de la corrida">' +
      '<span class="acc-gear">' + icon("settings") + '</span><span class="acc-label"> Acciones</span><span class="acc-caret"> ▾</span><span class="acc-dots">' + icon("moreVertical") + "</span></button>" +
      '<div class="export-menu period-actions-menu hidden" role="menu">' +
      '<button type="button" class="export-item" role="menuitem" data-pa="view" data-pa-id="' + p.id + '"><span class="ei-ico">' + icon("eye") + '</span><span class="ei-main"><span class="ei-title">Ver detalle</span><span class="ei-sub">Abrir la corrida</span></span></button>' +
      '<button type="button" class="export-item" role="menuitem" data-pa="toggle" data-pa-id="' + p.id + '"><span class="ei-ico">' + icon(p.pagada ? "unlock" : "lock") + '</span><span class="ei-main"><span class="ei-title">' + (p.pagada ? "Reabrir corrida" : "Marcar pagada") + '</span><span class="ei-sub">' + (p.pagada ? "Quitar el bloqueo de solo lectura" : "Cerrarla en solo lectura con fecha de pago") + "</span></span></button>" +
      '<button type="button" class="export-item" role="menuitem" data-pa="pdf" data-pa-id="' + p.id + '"><span class="ei-ico">' + icon("download") + '</span><span class="ei-main"><span class="ei-title">Descargar reporte</span><span class="ei-sub">' + (esEsp ? "PDF general de la corrida" : "Nómina general (PDF)") + "</span></span></button>" +
      '<button type="button" class="export-item danger" role="menuitem" data-pa="delete" data-pa-id="' + p.id + '"><span class="ei-ico">' + icon("trash") + '</span><span class="ei-main"><span class="ei-title">Eliminar</span><span class="ei-sub">Borra la corrida y todos sus registros</span></span></button>' +
      "</div></div></article>";
  }).join("");
  $("#periodEmpty").classList.toggle("hidden", shown.length > 0);
  const eps = $$("#periodEmpty p");
  if (eps[0]) eps[0].textContent = periodFilter === "pendientes" ? "Sin corridas pendientes." : periodFilter === "pagadas" ? "Sin corridas pagadas." : "Aún no hay quincenas.";
  if (eps[1]) eps[1].classList.toggle("hidden", !!periodFilter);
  /* la apertura de tarjeta y las acciones del menu van por delegacion (ver abajo) */
}
async function loadPeriods() {
  try {
    const r = await api(API + "/periods");
    periodsCache = r.periods.filter((p) => !pendingPeriods.has(p.id));
    renderPeriodsList(periodsCache);
  } catch (e) { toast(e.message, true); }
}
function perTipoSync() {
  const esNomina = $("#perTipo").value === "nomina";
  $("#perNominaFields").classList.toggle("hidden", !esNomina);
  $("#perSpecialFields").classList.toggle("hidden", esNomina);
}
function openPeriodSheet() {
  const d = new Date();
  $("#perTipo").value = "nomina";
  perTipoSync();
  $("#perYear").value = d.getFullYear();
  $("#perMonth").innerHTML = MESES.map((m, i) => '<option value="' + (i + 1) + '"' + (i === d.getMonth() ? " selected" : "") + ">" + m + "</option>").join("");
  $("#perHalf").value = d.getDate() <= 15 ? "1" : "2";
  $("#perTitulo").value = "";
  $("#perFecha").value = todayISO();
  showErr("perErr", null); openSheet("periodSheet");
}
$("#perTipo").addEventListener("change", perTipoSync);
$("#btnCancelPeriod").addEventListener("click", () => closeSheet("periodSheet"));
$("#periodForm").addEventListener("submit", async (e) => {
  e.preventDefault(); showErr("perErr", null);
  try {
    const tipo = $("#perTipo").value;
    const payload = tipo === "nomina"
      ? {tipo: "nomina", year: +$("#perYear").value, month: +$("#perMonth").value, half: +$("#perHalf").value}
      : {tipo: tipo, titulo: $("#perTitulo").value.trim(), fecha: $("#perFecha").value};
    const r = await api(API + "/periods", {method: "POST", body: payload});
    closeSheet("periodSheet"); toast("Corrida creada."); loadPeriods(); openPeriod(r.period.id);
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
  $("#view-vacation-detail").classList.add("hidden");
  $("#view-nomina").classList.remove("hidden");
  renderModuleTabbar(); updateFab();
}
/* ---------- menus Exportar / Acciones de la quincena (mismo patron que Gastos) ---------- */
function closePeriodMenus() {
  ["periodExportMenu", "periodActionsMenu"].forEach((id) => { const m = document.getElementById(id); if (m) m.classList.add("hidden"); });
  $$('#periodDetail [data-action="period-export-menu"], #periodDetail [data-action="period-actions-menu"]').forEach((b) => b.setAttribute("aria-expanded", "false"));
}
function togglePeriodMenu(menu, btn) {
  if (!menu || !btn) return;
  const willOpen = menu.classList.contains("hidden");
  closePeriodMenus();
  if (willOpen) { menu.classList.remove("hidden"); btn.setAttribute("aria-expanded", "true"); }
}
document.addEventListener("click", (e) => { if (!e.target.closest(".export-wrap")) closePeriodMenus(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closePeriodMenus(); });

function renderSpecialPeriod(p, pagos, locked) {
  const empCount = new Set(pagos.map((x) => x.empleado_id)).size;
  const items =
    (!locked ? '<button type="button" class="export-item" data-sp-action="mark-paid" role="menuitem"><span class="ei-ico">' + icon("check-square") + '</span><span class="ei-main"><span class="ei-title">Marcar pagada</span><span class="ei-sub">Cerrar la corrida en solo lectura</span></span></button>' : "") +
    (!locked ? '<button type="button" class="export-item" data-sp-action="add" role="menuitem"><span class="ei-ico">＋</span><span class="ei-main"><span class="ei-title">Agregar pago</span><span class="ei-sub">Un empleado, con su monto</span></span></button>' : "") +
    (p.tipo === "regalia" && !locked ? '<button type="button" class="export-item" data-sp-action="regalia" role="menuitem"><span class="ei-ico">' + icon("banknote") + '</span><span class="ei-main"><span class="ei-title">Calcular regalía para todos</span><span class="ei-sub">Promedio según contratos, prorrateada si aplica</span></span></button>' : "") +
    (locked ? '<button type="button" class="export-item" data-sp-action="reopen" role="menuitem"><span class="ei-ico">' + icon("undo") + '</span><span class="ei-main"><span class="ei-title">Reabrir corrida</span><span class="ei-sub">Volver a editable</span></span></button>' : "") +
    (!locked ? '<button type="button" class="export-item danger" data-sp-action="delete" role="menuitem"><span class="ei-ico">' + icon("trash") + '</span><span class="ei-main"><span class="ei-title">Eliminar corrida</span><span class="ei-sub">Borra la corrida y todos sus pagos</span></span></button>' : "");
  $("#periodDetail").innerHTML =
    '<article class="report-card"><div class="rc-top"><div><div class="report-title">' + esc(periodLabel(p)) + '</div><div class="report-period">' +
    esc(tipoPagoLabel(p.tipo)) + " · " + esc(dmy(p.fecha)) + (locked ? " · Pagada el " + esc(dmy(p.fecha_pago)) + " · solo lectura" : " · Pendiente") + "</div></div>" +
    '<span class="badge ' + (locked ? "badge-paid" : "badge-submitted") + '">' + (locked ? "Pagada" : "Pendiente") + "</span></div>" +
    '<div class="report-total">' + esc(fmtC(p.total_cents || 0)) + '</div><div class="report-sub">' + pagos.length + " pago(s) · " + empCount + " empleado(s)</div></article>" +
    '<div class="detail-actions">' +
    '<div class="export-wrap"><button type="button" class="btn-primary" data-action="period-export-menu" aria-haspopup="menu" aria-expanded="false">' + icon("upload") + ' Exportar ▾</button>' +
    '<div class="export-menu align-left hidden" id="periodExportMenu" role="menu">' +
    '<button type="button" class="export-item" data-sp-export="csv" role="menuitem"><span class="ei-ico">' + icon("download") + '</span><span class="ei-main"><span class="ei-title">CSV</span><span class="ei-sub">Descargar para Excel</span></span></button>' +
    '<button type="button" class="export-item" data-sp-export="bhd" role="menuitem"><span class="ei-ico">' + icon("download") + '</span><span class="ei-main"><span class="ei-title">Nómina BHD (TXT)</span><span class="ei-sub">Por empleado, solo cuentas BHD</span></span></button>' +
    '<button type="button" class="export-item" data-sp-export="pdf" role="menuitem"><span class="ei-ico">' + icon("download") + '</span><span class="ei-main"><span class="ei-title">PDF general</span><span class="ei-sub">Resumen completo de la corrida</span></span></button>' +
    "</div></div>" +
    '<div class="export-wrap"><button type="button" class="btn-ghost" data-action="period-actions-menu" aria-haspopup="menu" aria-expanded="false">' + icon("settings") + ' Acciones ▾</button>' +
    '<div class="export-menu hidden" id="periodActionsMenu" role="menu">' + items + "</div></div>" +
    "</div>" +
    (pagos.length ? '<div class="payment-list">' + pagos.map((pg) => {
      const en = pg.empleado || {};
      return '<div class="payment-item sp-item" data-sp-row="' + pg.pago_id + '"><span class="payment-main"><strong>' + esc(en.nombre || pg.empleado_id) + '</strong><br><span class="sp-concept">' + esc(pg.concepto) + '</span><br><span class="user-meta">' + esc(dmy(pg.fecha)) + (pg.nota ? " · " + esc(pg.nota) : "") + "</span></span>" +
        '<span class="sp-foot"><span class="expense-amount">' + esc(fmtC(pg.monto_cents)) + '</span><span class="sp-btns"><button type="button" class="btn-mini" data-sp-volante="' + pg.pago_id + '">Volante</button>' +
        (locked ? "" : '<button type="button" class="remove-btn" data-sp-delpago="' + pg.pago_id + '" aria-label="Quitar pago">✕</button>') + "</span></span></div>";
    }).join("") + "</div>"
      : '<p class="hint">Sin pagos todavía.' + (p.tipo === "regalia" ? ' Usa «Calcular regalía para todos» en Acciones.' : ' Agrégalos con Acciones → Agregar pago.') + "</p>");
  $$("#periodDetail [data-action]").forEach((btn) => btn.addEventListener("click", () => {
    togglePeriodMenu(btn.dataset.action === "period-export-menu" ? $("#periodExportMenu") : $("#periodActionsMenu"), btn);
  }));
  $$("#periodDetail [data-sp-export]").forEach((el) => el.addEventListener("click", () => {
    closePeriodMenus();
    const kind = el.dataset.spExport;
    if (kind === "csv") download(API + "/periods/" + p.id + "/special-csv");
    else if (kind === "bhd") download(API + "/periods/" + p.id + "/special-bhd");
    else if (kind === "pdf") download(API + "/periods/" + p.id + "/special-pdf");
  }));
  $$("#periodDetail [data-sp-action]").forEach((el) => el.addEventListener("click", async () => {
    const kind = el.dataset.spAction;
    closePeriodMenus();
    if (kind === "mark-paid") {
      if (!(await confirmDialog({title: "Marcar pagada", message: "¿Cerrar y marcar pagada esta corrida? Quedará en solo lectura (puedes reabrirla).", confirmText: "Marcar pagada"}))) return;
      try { await api(API + "/periods/" + p.id, {method: "PATCH", body: {pagada: true, fecha_pago: todayISO()}}); toast("Corrida pagada."); openPeriod(p.id, true); loadPeriods(); }
      catch (e) { toast(e.message, true); }
    } else if (kind === "reopen") {
      try { await api(API + "/periods/" + p.id, {method: "PATCH", body: {pagada: false}}); toast("Corrida reabierta."); openPeriod(p.id, true); loadPeriods(); }
      catch (e) { toast(e.message, true); }
    } else if (kind === "add") {
      openSpecialSheet(null, p);
    } else if (kind === "regalia") {
      const year = parseInt((p.fecha || "").slice(0, 4), 10) || new Date().getFullYear();
      if (!(await confirmDialog({title: "Regalía " + year, message: "Se calculará la regalía para todos los empleados activos y se omitirán quienes ya la tengan este año.", confirmText: "Calcular regalía"}))) return;
      try {
        const r = await api(API + "/special-payments/regalia", {method: "POST", body: {year: year, fecha: p.fecha, period_id: p.id}});
        toast("Regalía creada para " + r.created + " empleado(s) · " + fmtC(r.total_cents) + (r.skipped ? " · omitidos: " + r.skipped : ""));
        openPeriod(p.id, true); loadPeriods();
      } catch (e) { toast(e.message, true); }
    } else if (kind === "delete") {
      await undoableDelete({
        title: "Eliminar corrida", message: "Se eliminará la corrida y todos sus pagos.", confirmText: "Eliminar", doneText: "Corrida eliminada",
        optimistic: () => { pendingPeriods.add(p.id); periodsCache = periodsCache.filter((x) => x.id !== p.id); showListView(); setActiveTab("quincenas"); renderPeriodsList(periodsCache); },
        restore: () => { pendingPeriods.delete(p.id); loadPeriods(); },
        execute: async () => { await api(API + "/periods/" + p.id, {method: "DELETE"}); },
        onDone: () => { pendingPeriods.delete(p.id); loadPeriods(); },
      });
    }
  }));
  $$("#periodDetail [data-sp-volante]").forEach((b) => b.addEventListener("click", () => download(API + "/periods/" + p.id + "/volante-especial?pago_id=" + encodeURIComponent(b.dataset.spVolante))));
  $$("#periodDetail [data-sp-delpago]").forEach((b) => b.addEventListener("click", async () => {
    const pagoId = b.dataset.spDelpago;
    await undoableDelete({
      title: "Quitar pago", message: "Se quitará este pago de la corrida.", confirmText: "Quitar", doneText: "Pago quitado.",
      optimistic: () => { pendingSpecials.add(pagoId); const row = b.closest("[data-sp-row]"); if (row) row.remove(); },
      restore: () => { pendingSpecials.delete(pagoId); openPeriod(p.id, true); },
      execute: async () => { await api(API + "/special-payments/" + pagoId, {method: "DELETE"}); },
      onDone: () => { pendingSpecials.delete(pagoId); openPeriod(p.id, true); loadPeriods(); },
    });
  }));
}

async function openPeriod(id, keep) {
  try {
    const r = await api(API + "/periods/" + id);
    periodDetail = r.period;
    periodFull = r;
    r.entries = (r.entries || []).filter((en) => !pendingEntries.has(en.id));
    r.deductions = (r.deductions || []).filter((dd) => !pendingDeductions.has(dd.id));
    if (!keep) showDetailView();
    const p = r.period, locked = p.pagada;
    if (p.tipo && p.tipo !== "nomina") { renderSpecialPeriod(p, r.payments || r.lines || [], locked); return; }
    const totExtraH = r.lines.reduce((s, l) => s + l.horas.e35 + l.horas.e100, 0);
    const rg = periodRange(p);
    const periodActionItems =
      (!locked ? '<button type="button" class="export-item" data-period-action="mark-paid" role="menuitem"><span class="ei-ico">' + icon("check-square") + '</span><span class="ei-main"><span class="ei-title">Marcar pagada</span><span class="ei-sub">Cerrar la quincena en solo lectura</span></span></button>' : "") +
      (!locked ? '<button type="button" class="export-item" data-period-action="add-ded" role="menuitem"><span class="ei-ico">＋</span><span class="ei-main"><span class="ei-title">Descuento manual</span><span class="ei-sub">Agregar un descuento a un empleado</span></span></button>' : "") +
      '<button type="button" class="export-item" data-period-action="daily" role="menuitem"><span class="ei-ico">' + icon("calendar") + '</span><span class="ei-main"><span class="ei-title">Registro diario</span><span class="ei-sub">Horas por día, feriados y edición rápida</span></span></button>' +
      (locked ? '<button type="button" class="export-item" data-period-action="reopen" role="menuitem"><span class="ei-ico">' + icon("undo") + '</span><span class="ei-main"><span class="ei-title">Reabrir quincena</span><span class="ei-sub">Volver a editable</span></span></button>' : "") +
      (!locked ? '<button type="button" class="export-item danger" data-period-action="delete" role="menuitem"><span class="ei-ico">' + icon("trash") + '</span><span class="ei-main"><span class="ei-title">Eliminar quincena</span><span class="ei-sub">Borra la quincena y todos sus registros</span></span></button>' : "");
    $("#periodDetail").innerHTML =
      '<article class="report-card"><div class="rc-top"><div><div class="report-title">' + esc(periodLabel(p)) + (locked ? " ✓" : "") + '</div><div class="report-period">' +
      (locked ? "Pagada el " + esc(dmy(p.fecha_pago)) + " · solo lectura" : "Pendiente · rango " + esc(dmy(rg.from)) + " – " + esc(dmy(rg.to))) + "</div></div>" +
      '<span class="badge ' + (locked ? "badge-paid" : "badge-submitted") + '">' + (locked ? "Pagada" : "Pendiente") + "</span></div>" +
      '<div class="report-total">' + esc(fmtC(p.total_cents || 0)) + '</div><div class="report-sub">' + r.lines.length + " empleado(s) · horas extra/100%: " + totExtraH.toFixed(2) + "h</div></article>" +
      '<div class="detail-actions">' +
      '<div class="export-wrap"><button type="button" class="btn-primary" data-action="period-export-menu" aria-haspopup="menu" aria-expanded="false">' + icon("upload") + ' Exportar ▾</button>' +
      '<div class="export-menu align-left hidden" id="periodExportMenu" role="menu">' +
      '<button type="button" class="export-item" data-period-export="csv" role="menuitem"><span class="ei-ico">' + icon("download") + '</span><span class="ei-main"><span class="ei-title">CSV</span><span class="ei-sub">Descargar para Excel</span></span></button>' +
      '<button type="button" class="export-item" data-period-export="bhd" role="menuitem"><span class="ei-ico">' + icon("download") + '</span><span class="ei-main"><span class="ei-title">Nómina BHD (TXT)</span><span class="ei-sub">Archivo para el banco</span></span></button>' +
      '<button type="button" class="export-item" data-period-export="pdf" role="menuitem"><span class="ei-ico">' + icon("download") + '</span><span class="ei-main"><span class="ei-title">Nómina general (PDF)</span><span class="ei-sub">Resumen completo de la quincena</span></span></button>' +
      "</div></div>" +
      '<div class="export-wrap"><button type="button" class="btn-ghost" data-action="period-actions-menu" aria-haspopup="menu" aria-expanded="false">' + icon("settings") + ' Acciones ▾</button>' +
      '<div class="export-menu hidden" id="periodActionsMenu" role="menu">' + periodActionItems + "</div></div>" +
      "</div>" +
      '<div class="table-wrap"><table class="data"><thead><tr><th>Empleado</th><th class="num">Sueldo fijo</th><th class="num">H. extra</th><th class="num">H. 100%</th><th class="num">Noct.</th><th class="num">Aus.</th><th class="num">Desc.</th><th class="num">Total</th>' + (!locked ? "<th></th>" : "") + "</tr></thead><tbody>" +
      (r.lines.length ? r.lines.map((l) => {
        const emp = l.empleado;
        const cell = (h, m) => h ? esc(h.toFixed(2)) + "h · " + esc(fmtC(m)) : "—";
        return '<tr><td data-label="Empleado"><strong>' + esc(emp.nombre) + "</strong></td>" +
          '<td class="num" data-label="Sueldo fijo">' + esc(fmtC(l.fijo_cents)) + "</td>" +
          '<td class="num" data-label="H. extra">' + cell(l.horas.e35, l.m_extra_cents) + "</td>" +
          '<td class="num" data-label="H. 100%">' + cell(l.horas.e100, l.m100_cents) + "</td>" +
          '<td class="num" data-label="Noct.">' + cell(l.horas.noct, l.m_noct_cents) + "</td>" +
          '<td class="num" data-label="Aus.">' + (l.horas.aus ? esc(l.horas.aus.toFixed(2)) + "h · " + esc(fmtC(l.m_aus_cents)) : "—") + "</td>" +
          '<td class="num" data-label="Desc.">' + (l.otros_desc_cents ? esc(fmtC(l.otros_desc_cents)) : "—") + "</td>" +
          '<td class="num total-cell" data-label="Total">' + esc(fmtC(l.total_cents)) + "</td>" +
          '<td class="row-actions"><button type="button" class="btn-mini" data-volante="' + emp.id + '">Volante</button> <button type="button" class="btn-mini" data-detalle="' + emp.id + '">Detalle</button>' +
          (!locked ? ' <button type="button" class="btn-mini" data-hours="' + emp.id + '">Horas</button>' : "") + "</td></tr>";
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
    /* menus Exportar / Acciones de la quincena */
    $$("#periodDetail [data-action]").forEach((btn) => btn.addEventListener("click", () => {
      togglePeriodMenu(btn.dataset.action === "period-export-menu" ? $("#periodExportMenu") : $("#periodActionsMenu"), btn);
    }));
    $$("#periodDetail [data-period-export]").forEach((el) => el.addEventListener("click", () => {
      closePeriodMenus();
      const kind = el.dataset.periodExport;
      if (kind === "csv") download(API + "/periods/" + p.id + "/csv");
      else if (kind === "bhd") download(API + "/periods/" + p.id + "/bhd");
      else if (kind === "pdf") download(API + "/periods/" + p.id + "/nomina-pdf");
    }));
    $$("#periodDetail [data-period-action]").forEach((el) => el.addEventListener("click", async () => {
      const kind = el.dataset.periodAction;
      closePeriodMenus();
      if (kind === "mark-paid") {
        if (!(await confirmDialog({title: "Marcar pagada", message: "¿Cerrar y marcar pagada la quincena? Quedará en solo lectura (puedes reabrirla).", confirmText: "Marcar pagada"}))) return;
        try { await api(API + "/periods/" + p.id, {method: "PATCH", body: {pagada: true, fecha_pago: todayISO()}}); toast("Quincena pagada."); openPeriod(p.id, true); loadPeriods(); }
        catch (e) { toast(e.message, true); }
      } else if (kind === "reopen") {
        try { await api(API + "/periods/" + p.id, {method: "PATCH", body: {pagada: false}}); toast("Quincena reabierta."); openPeriod(p.id, true); loadPeriods(); }
        catch (e) { toast(e.message, true); }
      } else if (kind === "add-ded") {
        $("#dedEmp").innerHTML = r.lines.map((l) => '<option value="' + l.empleado.id + '">' + esc(l.empleado.nombre) + "</option>").join("");
        $("#dedMonto").value = ""; $("#dedNota").value = ""; showErr("dedErr", null); openSheet("dedSheet");
      } else if (kind === "daily") {
        openDailyGrid();
      } else if (kind === "delete") {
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
      }
    }));
    $$("#periodDetail [data-volante]").forEach((b) => b.addEventListener("click", () => download(API + "/periods/" + p.id + "/volante-pdf?empleado_id=" + encodeURIComponent(b.dataset.volante))));
    $$("#periodDetail [data-detalle]").forEach((b) => b.addEventListener("click", () => openDetalleModal(p.id, b.dataset.detalle)));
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
let entryReturnDay = ""; // dia del registro diario al que volver al cerrar el sheet de horas
let entryEmpSel = new Set();
let entryEmpListIds = [];
let entryEditingEmp = "";
function entrySelectedEmps() {
  return employeesCache.filter((e) => entryEmpSel.has(e.id)).map((e) => e.id);
}
function renderEntryEmpList(filter) {
  const box = $("#enMsList");
  if (!box) return;
  const q = (filter || "").trim().toLowerCase();
  const list = employeesCache.filter((e) => entryEmpListIds.indexOf(e.id) > -1 && (!q || e.nombre.toLowerCase().indexOf(q) > -1));
  if (!list.length) { box.innerHTML = '<div class="ms-empty">Sin coincidencias.</div>'; return; }
  box.innerHTML = list.map((e) => {
    const on = entryEmpSel.has(e.id);
    const dis = !!entryEditingEmp && e.id !== entryEditingEmp;
    return '<button type="button" class="ms-row' + (on ? " on" : "") + '" data-msemp="' + e.id + '"' + (dis ? " disabled" : "") + ">" +
      '<span class="ms-check">' + (on ? "✓" : "") + "</span>" +
      '<span class="ms-main"><span class="ms-empname">' + esc(e.nombre) + '</span><span class="ms-rate">hora ' + esc(fmtC(Math.round(_empRates(e).hora * 100))) + "</span></span></button>";
  }).join("");
  box.querySelectorAll("[data-msemp]").forEach((b) => b.addEventListener("click", () => {
    const id = b.getAttribute("data-msemp");
    if (entryEmpSel.has(id)) entryEmpSel.delete(id); else entryEmpSel.add(id);
    refreshEntryMs();
  }));
}
function updateEntryPreview() {
  const box = $("#enPreview");
  if (!box) return;
  const ids = entrySelectedEmps();
  if (!ids.length) { box.textContent = "Selecciona al menos un empleado."; return; }
  const e35 = parseFloat(($("#enE35") || {}).value) || 0;
  const e100 = parseFloat(($("#enE100") || {}).value) || 0;
  const noct = parseFloat(($("#enNoct") || {}).value) || 0;
  const f = ($("#enFecha") || {}).value || "";
  const dbl = f && isDouble(f);
  let total = 0;
  ids.forEach((id) => {
    const emp = employeesCache.find((x) => x.id === id);
    if (!emp) return;
    const r = _empRates(emp);
    total += dbl ? (e35 + e100 + noct) * r.v100 : e35 * r.vExtra + e100 * r.v100 + noct * r.vNoct;
  });
  box.textContent = "≈ " + fmtC(Math.round(total * 100)) + " en total (" + ids.length + " empleado(s))" + (dbl ? " · día doble: todo al 100%" : "");
}
function refreshEntryMs() {
  const ids = entrySelectedEmps();
  const cnt = $("#enMsCount");
  if (cnt) cnt.textContent = ids.length;
  const label = $("#enMsLabel");
  if (label) {
    const one = ids.length === 1 ? employeesCache.find((e) => e.id === ids[0]) : null;
    label.textContent = !ids.length ? "Seleccionar empleados…" : (one ? one.nombre : ids.length + " seleccionados");
  }
  const srch = $("#enMsSearch");
  renderEntryEmpList(srch ? srch.value : "");
  updateEntryPreview();
}
function toggleEntryMsDrop() {
  const drop = $("#enMsDrop");
  if (!drop) return;
  const willOpen = drop.classList.contains("hidden");
  drop.classList.toggle("hidden", !willOpen);
  if (willOpen) {
    const srch = $("#enMsSearch");
    if (srch) { srch.value = ""; renderEntryEmpList(""); setTimeout(() => { try { srch.focus(); } catch (e) {} }, 0); }
  }
}
async function returnToDayDetail() {
  const iso = entryReturnDay;
  entryReturnDay = "";
  if (!iso || !periodDetail) return;
  try {
    await openPeriod(periodDetail.id, true);
    renderDailyGrid();
    openSheet("dailySheet");
    openDayDetail(iso);
  } catch (e) {}
}
function openEntrySheet(empId, existing, presetFecha) {
  entryEmpId = empId || (existing && existing.empleado_id) || null;
  const dailyEl = $("#dailySheet");
  const dailyOpen = !!(dailyEl && !dailyEl.classList.contains("hidden"));
  entryReturnDay = dailyOpen ? (existing ? existing.fecha : (presetFecha || "")) : "";
  entryEditingEmp = existing ? existing.empleado_id : "";
  const activos = employeesCache.filter((e) => e.estado === "activo");
  entryEmpListIds = (activos.length ? activos : employeesCache).map((e) => e.id);
  entryEmpSel = new Set(existing ? [existing.empleado_id] : (entryEmpId ? [entryEmpId] : []));
  const srch0 = $("#enMsSearch"); if (srch0) srch0.value = "";
  const drop0 = $("#enMsDrop"); if (drop0) drop0.classList.add("hidden");
  const allRow = $("#enMsAllRow"); if (allRow) allRow.style.display = existing ? "none" : "";
  refreshEntryMs();
  const emp = employeesCache.find((e) => e.id === entryEmpId);
  $("#entryTitle").textContent = existing || entryEmpId ? ("Horas — " + (emp ? emp.nombre : "")) : "Registrar horas";
  const rg = periodDetail ? periodRange(periodDetail) : {from: todayISO(), to: todayISO()};
  $("#enFecha").value = existing ? existing.fecha : (presetFecha || rg.from);
  $("#enE35").value = existing ? existing.extra35 : "";
  $("#enE100").value = existing ? existing.extra100 : "";
  $("#enNoct").value = existing ? existing.noct : "";
  $("#enAus").value = existing ? existing.aus_horas : "";
  $("#enAusPag").checked = existing ? !!existing.aus_pagadas : false;
  $("#enNota").value = existing ? existing.nota : "";
  const updHint = () => {
    const f = $("#enFecha").value;
    $("#enDoubleHint").textContent = f && isDouble(f) ? "Día al 100% (domingo/feriado): toda hora trabajada se paga al 100%." : "";
    updateEntryPreview();
  };
  $("#enFecha").onchange = updHint; updHint();
  showErr("enErr", null);
  if (dailyOpen) closeSheet("dailySheet");
  openSheet("entrySheet");
}
$("#enMsBtn").addEventListener("click", toggleEntryMsDrop);
$("#enMsSearch").addEventListener("input", (e) => renderEntryEmpList(e.target.value));
$("#enMsAll").addEventListener("click", () => { if (entryEditingEmp) return; entryEmpListIds.forEach((id) => entryEmpSel.add(id)); refreshEntryMs(); });
$("#enMsNone").addEventListener("click", () => { if (entryEditingEmp) return; entryEmpSel.clear(); refreshEntryMs(); });
$("#enMsDone").addEventListener("click", () => { const d = $("#enMsDrop"); if (d) d.classList.add("hidden"); });
document.addEventListener("click", (e) => {
  const d = $("#enMsDrop");
  if (d && !d.classList.contains("hidden") && e.target.closest && !e.target.closest(".ms-wrap")) d.classList.add("hidden");
});
["enE35", "enE100", "enNoct"].forEach((id) => { const el = $("#" + id); if (el) el.addEventListener("input", updateEntryPreview); });
$("#btnCancelEntry").addEventListener("click", () => closeSheet("entrySheet"));
$("#entryForm").addEventListener("submit", async (e) => {
  e.preventDefault(); showErr("enErr", null);
  const empIds = entrySelectedEmps();
  if (!empIds.length) { showErr("enErr", {message: "Selecciona al menos un empleado."}); return; }
  const base = {
    fecha: $("#enFecha").value,
    extra35: parseFloat($("#enE35").value) || 0, extra100: parseFloat($("#enE100").value) || 0,
    noct: parseFloat($("#enNoct").value) || 0, aus_horas: parseFloat($("#enAus").value) || 0,
    aus_pagadas: $("#enAusPag").checked, nota: $("#enNota").value.trim()};
  let ok = 0, fail = 0, firstErr = null;
  for (let i = 0; i < empIds.length; i++) {
    try { await api(API + "/periods/" + periodDetail.id + "/entries", {method: "POST", body: Object.assign({empleado_id: empIds[i]}, base)}); ok++; }
    catch (err) { fail++; if (!firstErr) firstErr = err; }
  }
  if (!ok) { showErr("enErr", firstErr); return; }
  const backToDay = entryReturnDay;
  closeSheet("entrySheet"); // el observer devuelve al detalle del dia si venia del registro diario
  toast(fail ? ("Horas guardadas en " + ok + " empleado(s); fallaron " + fail + ".") : (ok > 1 ? "Horas guardadas para " + ok + " empleados." : "Horas guardadas."));
  if (!backToDay) openPeriod(periodDetail.id, true);
});
/* Al cerrarse el sheet de horas (guardar, cancelar, X, arrastrar o Esc) se vuelve
   al detalle del dia del registro diario, que se habia ocultado al abrirlo. */
if ($("#entrySheet")) {
  const _entryObs = new MutationObserver(() => {
    if ($("#entrySheet").classList.contains("hidden") && entryReturnDay && $("#dailySheet").classList.contains("hidden")) returnToDayDetail();
  });
  _entryObs.observe($("#entrySheet"), {attributes: true, attributeFilter: ["class"]});
}
$("#btnCancelDed").addEventListener("click", () => closeSheet("dedSheet"));
$("#dedForm").addEventListener("submit", async (e) => {
  e.preventDefault(); showErr("dedErr", null);
  try {
    await api(API + "/periods/" + periodDetail.id + "/deductions", {method: "POST", body: {empleado_id: $("#dedEmp").value, monto: parseFloat($("#dedMonto").value), nota: $("#dedNota").value.trim()}});
    closeSheet("dedSheet"); toast("Descuento agregado."); openPeriod(periodDetail.id, true);
  } catch (err) { showErr("dedErr", err); }
});

/* ---------- cards de corridas: menu de acciones (3 puntos en movil) + abrir al tocar ---------- */
function closePeriodCardMenus() {
  $$(".period-actions-menu").forEach((m) => m.classList.add("hidden"));
  $$("[data-period-actions]").forEach((b) => b.setAttribute("aria-expanded", "false"));
}
document.addEventListener("click", (e) => {
  const btn = e.target.closest ? e.target.closest("[data-period-actions]") : null;
  if (btn) {
    e.stopPropagation();
    const wrap = btn.parentElement;
    const menu = wrap ? wrap.querySelector(".period-actions-menu") : null;
    const willOpen = !!(menu && menu.classList.contains("hidden"));
    closePeriodCardMenus();
    if (menu && willOpen) { menu.classList.remove("hidden"); btn.setAttribute("aria-expanded", "true"); }
    return;
  }
  if (!e.target.closest || !e.target.closest(".period-actions-menu")) closePeriodCardMenus();
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closePeriodCardMenus(); });
$("#periodList").addEventListener("click", async (e) => {
  const item = e.target.closest ? e.target.closest("[data-pa]") : null;
  if (item) {
    e.preventDefault();
    closePeriodCardMenus();
    const pid = item.dataset.paId;
    const per = periodsCache.find((x) => x.id === pid);
    if (!per) return;
    const kind = item.dataset.pa;
    if (kind === "view") { openPeriod(pid); return; }
    if (kind === "pdf") {
      download(per.tipo && per.tipo !== "nomina" ? API + "/periods/" + pid + "/special-pdf" : API + "/periods/" + pid + "/nomina-pdf");
      return;
    }
    if (kind === "toggle") {
      if (!per.pagada) {
        if (!(await confirmDialog({title: "Marcar pagada", message: "¿Cerrar y marcar pagada esta corrida? Quedará en solo lectura (puedes reabrirla).", confirmText: "Marcar pagada"}))) return;
        try { await api(API + "/periods/" + pid, {method: "PATCH", body: {pagada: true, fecha_pago: todayISO()}}); toast("Corrida pagada."); }
        catch (err) { toast(err.message, true); return; }
      } else {
        try { await api(API + "/periods/" + pid, {method: "PATCH", body: {pagada: false}}); toast("Corrida reabierta."); }
        catch (err) { toast(err.message, true); return; }
      }
      loadPeriods();
      return;
    }
    if (kind === "delete") {
      await undoableDelete({
        title: "Eliminar corrida", message: "Se eliminará la corrida y todos sus registros.", confirmText: "Eliminar", doneText: "Corrida eliminada",
        optimistic: () => { pendingPeriods.add(pid); periodsCache = periodsCache.filter((x) => x.id !== pid); renderPeriodsList(periodsCache); },
        restore: () => { pendingPeriods.delete(pid); loadPeriods(); },
        execute: async () => { await api(API + "/periods/" + pid, {method: "DELETE"}); },
        onDone: () => { pendingPeriods.delete(pid); loadPeriods(); },
      });
    }
    return;
  }
  const main = e.target.closest ? e.target.closest("[data-open-period]") : null;
  if (main) openPeriod(main.dataset.openPeriod);
});
$("#periodList").addEventListener("keydown", (e) => {
  const main = e.target.closest ? e.target.closest("[data-open-period]") : null;
  if (main && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); openPeriod(main.dataset.openPeriod); }
});

/* ---------- empleados ---------- */
function empMatchesFilter(e) {
  return empFilter === "todos" || (empFilter === "activos" ? e.estado === "activo" : e.estado === "inactivo");
}
function syncEmpFilterUI() {
  $$("#empFilterSeg [data-emp-filter]").forEach((b) => b.classList.toggle("active", b.dataset.empFilter === empFilter));
  const counts = {activos: 0, inactivos: 0, todos: employeesCache.length};
  employeesCache.forEach((e) => { if (e.estado === "activo") counts.activos++; else counts.inactivos++; });
  $$("#empFilterSeg [data-emp-count]").forEach((el) => { el.textContent = counts[el.dataset.empCount]; });
}
function renderEmployeesList(list) {
  const box = $("#employeeList");
  const display = list.filter(empMatchesFilter);
  box.innerHTML = display.map((e) => {
    const ini = (e.nombre || "?").split(/\s+/).slice(0, 2).map((w) => w.charAt(0)).join("").toUpperCase();
    const st = paySettings || {dias_mes: 23.83, horas_jornada: 8};
    const horaC = (st.dias_mes && st.horas_jornada) ? Math.round(e.salario_cents / st.dias_mes / st.horas_jornada) : 0;
    const bits = [esc(fmtC(e.salario_cents)) + " mensual"];
    if (horaC) bits.push("hora " + esc(fmtC(horaC)));
    if (e.cedula) bits.push("Céd. " + esc(e.cedula));
    if (e.telefono) bits.push(esc(e.telefono));
    if (e.banco) bits.push(esc(e.banco + (e.cuenta ? " ··" + String(e.cuenta).slice(-4) : "")));
    const exitBits = [];
    if (e.estado !== "activo" && e.salida) {
      if (e.salida.tipo_salida) exitBits.push(esc(e.salida.tipo_salida));
      if (e.salida.fin) exitBits.push(esc(dmy(e.salida.fin)));
      else if (e.salida.inicio) exitBits.push("desde " + esc(dmy(e.salida.inicio)));
      if (e.salida.motivo_salida) exitBits.push(esc(e.salida.motivo_salida));
    }
    const badge = e.estado === "activo" ? "" : '<span class="badge badge-draft">Inactivo' + (exitBits.length ? " · " + exitBits.join(" · ") : "") + "</span>";
    return '<div class="expense-item emp-card">' +
      '<span class="profile-avatar" style="width:48px;height:48px;font-size:1rem;flex:none;border-radius:50%;background:var(--brand);color:#fff;display:flex;align-items:center;justify-content:center;font-weight:800">' + esc(ini) + "</span>" +
      '<span class="emp-main" data-emp="' + e.id + '" role="button" tabindex="0" aria-label="Editar ' + esc(e.nombre) + '">' +
      '<span class="emp-name">' + esc(e.nombre) + badge + "</span>" +
      '<span class="emp-meta" style="display:block">' + bits.join(" · ") + "</span></span>" +
      '<span class="emp-actions"><button type="button" class="btn-mini" data-emp-contracts="' + e.id + '">' + icon("file") + " Contratos</button></span></div>";
  }).join("");
  $("#employeeEmpty").classList.toggle("hidden", display.length > 0);
  const ep = $("#employeeEmpty p");
  if (ep) ep.textContent = !display.length && list.length
    ? "Sin empleados " + (empFilter === "inactivos" ? "inactivos" : "activos") + "."
    : "Sin empleados todavía.";
  box.querySelectorAll("[data-emp]").forEach((el) => {
    const go = () => { const emp = list.find((x) => x.id === el.dataset.emp); if (emp) openEmployeeSheet(emp); };
    el.addEventListener("click", go);
    el.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); go(); } });
  });
  box.querySelectorAll("[data-emp-contracts]").forEach((el) => el.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const emp = list.find((x) => x.id === el.dataset.empContracts);
    if (emp) openContractsSheet(emp);
  }));
  syncEmpFilterUI();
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
$$("#empFilterSeg [data-emp-filter]").forEach((b) => b.addEventListener("click", () => {
  empFilter = b.dataset.empFilter;
  syncEmpFilterUI();
  renderEmployeesList(employeesCache);
}));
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
  const hasCt = !!(emp && emp.tiene_contratos);
  $("#empPuesto").readOnly = hasCt;
  $("#empSalario").readOnly = hasCt;
  $("#empPuestoLbl").textContent = hasCt ? "Puesto (del contrato vigente)" : "Puesto";
  $("#empSalarioLbl").textContent = hasCt ? "Salario mensual (del contrato vigente)" : "Salario mensual";
  $("#empContractHint").classList.toggle("hidden", !hasCt);
  $("#btnEmpContracts").classList.toggle("hidden", !emp);
  $("#btnDeleteEmployee").classList.toggle("hidden", !emp);
  showErr("empErr", null);
  openSheet("empSheet");
}
$("#btnNewEmployee").addEventListener("click", () => openEmployeeSheet());
$("#btnCancelEmp").addEventListener("click", () => closeSheet("empSheet"));
$("#btnEmpContracts").addEventListener("click", () => {
  const emp = editingEmployee;
  if (!emp) return;
  closeSheet("empSheet");
  openContractsSheet(emp);
});

/* ---------- contratos (como la app original: el vigente rige salario y puesto) ---------- */
let ctEmpId = null, ctEditingId = null, ctCache = [], ctVigenteId = "";
function ctResetForm() {
  ctEditingId = null;
  $("#ctSalario").value = ""; $("#ctPuesto").value = ""; $("#ctInicio").value = ""; $("#ctFin").value = "";
  $("#ctTipoSalida").value = ""; $("#ctNota").value = "";
  $("#ctOk").textContent = "Agregar contrato";
  $("#ctCancelEdit").classList.add("hidden");
  showErr("ctErr", null);
}
function renderContractsList() {
  const box = $("#ctList");
  if (!box) return;
  const today = todayISO();
  box.innerHTML = ctCache.length ? ctCache.map((c) => {
    let badge = "";
    if (c.id === ctVigenteId) badge = (c.fin && c.fin < today) ? ' <span class="badge badge-submitted">FINALIZADO</span>' : ' <span class="badge badge-paid">VIGENTE</span>';
    const meta = ["desde " + (c.inicio ? dmy(c.inicio) : "—"), c.fin ? "hasta " + dmy(c.fin) : "", c.tipo_salida, c.motivo_salida, c.nota].filter(Boolean).join(" · ");
    return '<div class="expense-item emp-card" data-ct-row="' + c.id + '">' +
      '<span class="emp-main"><span class="emp-name">' + esc(fmtC(c.salario_cents)) + (c.puesto ? " · " + esc(c.puesto) : "") + badge + "</span>" +
      '<span class="emp-meta" style="display:block">' + esc(meta) + "</span></span>" +
      '<span class="emp-actions"><button type="button" class="btn-mini" data-ct-edit="' + c.id + '">Editar</button><button type="button" class="btn-mini danger" data-ct-del="' + c.id + '">Borrar</button></span></div>';
  }).join("") : '<p class="hint">Sin contratos. Se usa el salario base del empleado.</p>';
  $$("#ctList [data-ct-edit]").forEach((b) => b.addEventListener("click", () => {
    const c = ctCache.find((x) => x.id === b.dataset.ctEdit);
    if (!c) return;
    ctEditingId = c.id;
    $("#ctSalario").value = (c.salario_cents / 100).toFixed(2);
    $("#ctPuesto").value = c.puesto || "";
    $("#ctInicio").value = c.inicio || "";
    $("#ctFin").value = c.fin || "";
    $("#ctTipoSalida").value = c.tipo_salida || "";
    $("#ctNota").value = c.nota || c.motivo_salida || "";
    $("#ctOk").textContent = "Guardar cambios";
    $("#ctCancelEdit").classList.remove("hidden");
  }));
  $$("#ctList [data-ct-del]").forEach((b) => b.addEventListener("click", async () => {
    const did = b.dataset.ctDel;
    await undoableDelete({
      title: "Borrar contrato", message: "Se quitará este contrato del empleado.", confirmText: "Borrar", doneText: "Contrato borrado.",
      optimistic: () => { ctCache = ctCache.filter((x) => x.id !== did); const row = b.closest("[data-ct-row]"); if (row) row.remove(); },
      restore: () => { loadContracts(ctEmpId); },
      execute: async () => { await api(API + "/employees/" + ctEmpId + "/contracts/" + did, {method: "DELETE"}); },
      onDone: () => { loadContracts(ctEmpId); loadEmployees(); loadPeriods(); },
    });
  }));
}
async function loadContracts(empId) {
  const r = await api(API + "/employees/" + empId + "/contracts");
  ctCache = r.contracts || [];
  ctVigenteId = r.vigente_id || "";
  renderContractsList();
}
function openContractsSheet(emp) {
  ctEmpId = emp.id;
  $("#ctTitle").textContent = "Contratos · " + emp.nombre;
  ctResetForm();
  openSheet("contractsSheet");
  loadContracts(emp.id).catch((e) => toast(e.message, true));
}

/* ---------- pagos especiales: regalía (promedio según contratos, prorrateada), bonificaciones, etc. ---------- */
const SP_TIPO_LABEL = {regalia: "Regalía de Navidad", bonificacion: "Bonificación", gratificacion: "Gratificación", otro: "Pago especial"};
let editingSpecial = null, pendingSpecials = new Set(), spPeriodoId = "";
function spFillEmpSelect() {
  const sel = $("#spEmp");
  const cur = sel.value;
  sel.innerHTML = employeesCache.map((e) => '<option value="' + e.id + '">' + esc(e.nombre) + (e.estado === "inactivo" ? " (inactivo)" : "") + "</option>").join("");
  if (cur) sel.value = cur;
}
async function spPreview() {
  const empId = $("#spEmp").value, tipo = $("#spTipo").value;
  const prev = $("#spPreview");
  $("#spYearRow").classList.toggle("hidden", tipo !== "regalia");
  if (tipo !== "regalia" || !empId) { prev.classList.add("hidden"); return; }
  try {
    const year = $("#spYear").value || String(new Date().getFullYear());
    const r = await api(API + "/special-payments/preview?empleado_id=" + encodeURIComponent(empId) + "&year=" + encodeURIComponent(year));
    const frac = (r.days_in_year) ? Math.round(1000 * r.days / r.days_in_year) / 10 : 0;
    const segs = (r.segments || []).map((sg) => dmy(sg.desde) + "–" + dmy(sg.hasta) + ": " + fmtC(sg.salario_cents) + " (" + sg.dias + "d" + (sg.puesto ? ", " + esc(sg.puesto) : "") + ")").join(" · ");
    prev.innerHTML = "Promedio salarial " + r.year + ": <strong>" + esc(fmtC(r.avg_cents)) + "</strong> · trabajó " + r.days + " días (" + frac + "%)" + (r.days < r.days_in_year ? " → prorrateado" : "") +
      "<br>Regalía: <strong>" + esc(fmtC(r.regal_cents)) + "</strong>" + (segs ? "<br>" + esc(segs) : "");
    prev.classList.remove("hidden");
    if (!editingSpecial) $("#spMonto").value = (r.regal_cents / 100).toFixed(2);
  } catch (e) { prev.classList.add("hidden"); }
}
function openSpecialSheet(sp, ctxPeriod) {
  editingSpecial = sp || null;
  spPeriodoId = sp ? (sp.period_id || "") : (ctxPeriod ? ctxPeriod.id : "");
  spFillEmpSelect();
  $("#spTitle").textContent = sp ? "Editar pago especial" : "Nuevo pago especial";
  if (sp) $("#spEmp").value = sp.empleado_id;
  $("#spTipo").value = sp ? sp.tipo : (ctxPeriod ? ctxPeriod.tipo : "bonificacion");
  $("#spYear").value = String(new Date().getFullYear());
  $("#spConcepto").value = sp ? sp.concepto : "";
  $("#spMonto").value = sp ? (sp.monto_cents / 100).toFixed(2) : "";
  $("#spFecha").value = sp ? sp.fecha : (ctxPeriod && ctxPeriod.fecha ? ctxPeriod.fecha : todayISO());
  $("#spNota").value = sp ? sp.nota || "" : "";
  $("#btnDeleteSpecial").classList.toggle("hidden", !sp);
  $("#spOk").textContent = sp ? "Guardar pago" : "Agregar pago";
  showErr("spErr", null);
  openSheet("specialSheet");
  spPreview();
}
$("#btnCancelSpecial").addEventListener("click", () => closeSheet("specialSheet"));
$("#spTipo").addEventListener("change", () => {
  if (!$("#spConcepto").value) {
    const t = $("#spTipo").value;
    $("#spConcepto").value = t === "regalia" ? "Regalía de Navidad " + ($("#spYear").value || new Date().getFullYear()) : (SP_TIPO_LABEL[t] || "");
  }
  spPreview();
});
$("#spEmp").addEventListener("change", spPreview);
$("#spYear").addEventListener("change", spPreview);
$("#spForm").addEventListener("submit", async (e) => {
  e.preventDefault(); showErr("spErr", null);
  const montoVal = parseFloat($("#spMonto").value);
  const payload = {
    empleado_id: $("#spEmp").value, tipo: $("#spTipo").value,
    concepto: $("#spConcepto").value.trim(),
    monto: isNaN(montoVal) ? null : montoVal,
    fecha: $("#spFecha").value, nota: $("#spNota").value.trim(),
    year: parseInt($("#spYear").value || "0", 10) || undefined,
    period_id: spPeriodoId || undefined
  };
  try {
    if (editingSpecial) { await api(API + "/special-payments/" + editingSpecial.id, {method: "PATCH", body: payload}); toast("Pago especial actualizado."); }
    else { await api(API + "/special-payments", {method: "POST", body: payload}); toast("Pago especial agregado."); }
    closeSheet("specialSheet");
    if (spPeriodoId) { openPeriod(spPeriodoId, true); loadPeriods(); }
  } catch (err) { showErr("spErr", err); }
});
$("#btnDeleteSpecial").addEventListener("click", async () => {
  const sp = editingSpecial;
  if (!sp) return;
  closeSheet("specialSheet");
  await undoableDelete({
    title: "Quitar pago especial", message: "Se quitará este pago de la lista.", confirmText: "Quitar", doneText: "Pago quitado.",
    optimistic: () => { pendingSpecials.add(sp.id); },
    restore: () => { pendingSpecials.delete(sp.id); if (sp.period_id) { openPeriod(sp.period_id, true); loadPeriods(); } },
    execute: async () => { await api(API + "/special-payments/" + sp.id, {method: "DELETE"}); },
    onDone: () => { pendingSpecials.delete(sp.id); if (sp.period_id) { openPeriod(sp.period_id, true); loadPeriods(); } },
  });
});
$("#ctCancelEdit").addEventListener("click", ctResetForm);
$("#ctForm").addEventListener("submit", async (e) => {
  e.preventDefault(); showErr("ctErr", null);
  const salario = parseFloat($("#ctSalario").value);
  if (!(salario > 0)) return showErr("ctErr", new Error("El salario debe ser mayor a 0."));
  if (!$("#ctInicio").value) return showErr("ctErr", new Error("Indica la fecha de inicio."));
  const payload = {
    salario: salario, puesto: $("#ctPuesto").value.trim(),
    inicio: $("#ctInicio").value, fin: $("#ctFin").value,
    tipo_salida: $("#ctTipoSalida").value, nota: $("#ctNota").value.trim()
  };
  try {
    if (ctEditingId) { await api(API + "/employees/" + ctEmpId + "/contracts/" + ctEditingId, {method: "PATCH", body: payload}); toast("Contrato actualizado."); }
    else { await api(API + "/employees/" + ctEmpId + "/contracts", {method: "POST", body: payload}); toast("Contrato agregado."); }
    ctResetForm();
    loadContracts(ctEmpId); loadEmployees(); loadPeriods();
  } catch (err) { showErr("ctErr", err); }
});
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
    closeSheet("empSheet"); toast("Empleado guardado.");
    empFilter = payload.estado === "inactivo" ? "inactivos" : "activos"; /* verlo recien guardado */
    syncEmpFilterUI(); loadEmployees(); loadPeriods();
  } catch (err) { showErr("empErr", err); }
});

/* ---------- registro diario (rejilla dias x empleados) ---------- */
function _empRates(emp) {
  const s = paySettings || {dias_mes: 23.83, horas_jornada: 8, rec_extra: 35, rec_100: 100, rec_noct: 54};
  const mensual = emp.salario_cents / 100;
  const diario = mensual / (s.dias_mes || 23.83);
  const hora = diario / (s.horas_jornada || 8);
  return {diario, hora, vExtra: hora * (1 + (s.rec_extra || 0) / 100), v100: hora * (1 + (s.rec_100 || 0) / 100), vNoct: hora * (1 + (s.rec_noct || 0) / 100)};
}
function _entryAmount(en) {
  const emp = employeesCache.find((x) => x.id === en.empleado_id);
  if (!emp) return 0;
  const r = _empRates(emp);
  const e35 = en.extra35 || 0, e100 = en.extra100 || 0, nc = en.noct || 0;
  return isDouble(en.fecha) ? (e35 + e100 + nc) * r.v100 : e35 * r.vExtra + e100 * r.v100 + nc * r.vNoct;
}
function _isoAddDays(iso, n) {
  const d = parseISO(iso); d.setDate(d.getDate() + n);
  return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
}
function _dayList(p) {
  const rg = periodRange(p);
  const out = [];
  for (let iso = rg.from; iso <= rg.to; iso = _isoAddDays(iso, 1)) out.push(iso);
  return out;
}
let showDayTotals = false;
try { showDayTotals = localStorage.getItem("nomina-show-totals") === "1"; } catch (e) {}
async function openDailyGrid() {
  if (!periodDetail) return;
  await loadHolidays();
  renderDailyGrid();
  $("#dailyDayView").classList.add("hidden");
  $("#dailyGridView").classList.remove("hidden");
  openSheet("dailySheet");
}
function renderDailyGrid() {
  const p = periodDetail;
  if (!p || !periodFull) return;
  const emps = employeesCache.filter((e) => e.estado === "activo");
  const WD = ["DOM", "LUN", "MAR", "MIÉ", "JUE", "VIE", "SÁB"];
  const holMap = {};
  holidaysCache.forEach((h) => { holMap[h.fecha] = h; });
  const findEn = (fecha, empId) => (periodFull.entries || []).find((x) => x.fecha === fecha && x.empleado_id === empId);
  const cell = (fecha, empId) => {
    const en = findEn(fecha, empId);
    if (!en) return '<span style="color:var(--ink-soft)">·</span>';
    const parts = [];
    if (en.extra35) parts.push(en.extra35 + "h");
    if (en.extra100) parts.push(en.extra100 + "h100");
    if (en.noct) parts.push(en.noct + "hn");
    if (en.aus_horas) parts.push("aus." + en.aus_horas + "h");
    return "<b>" + esc(parts.join(" ") || "·") + "</b>";
  };
  const dayTotal = (fecha) => (periodFull.entries || []).filter((x) => x.fecha === fecha).reduce((s, en) => s + _entryAmount(en), 0);
  $("#dailyGridView").innerHTML =
    "<h3 style='margin:0 0 4px'>" + icon("calendar") + " Registro diario · " + esc(periodLabel(p)) + "</h3>" +
    '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px">' +
    '<div class="hint" style="margin:0">Toca un día para ver/editar sus registros y marcar feriados. Doble clic en una celda: edición rápida.</div>' +
    '<label class="check-row" style="margin:0"><input type="checkbox" id="dgTotals"' + (showDayTotals ? " checked" : "") + '><span>Totales</span></label></div>' +
    '<div style="display:flex;gap:12px;font-size:11px;color:var(--ink-soft);margin-bottom:8px"><span><span class="day-tag day-sunday">DOM</span> domingo (hora doble)</span><span><span class="day-tag day-holiday">FER</span> feriado (hora doble)</span></div>' +
    '<div style="overflow-x:auto;max-height:55vh;overflow-y:auto"><table class="daily-table"><thead><tr><th style="text-align:left">Día</th>' +
    emps.map((e) => "<th>" + esc(e.nombre.split(" ")[0]) + "</th>").join("") +
    (showDayTotals ? "<th>Total extra</th>" : "") + "</tr></thead><tbody>" +
    _dayList(p).map((iso) => {
      const d = parseISO(iso);
      const hol = holMap[iso];
      const sun = isSunday(iso);
      const tot = dayTotal(iso);
      return '<tr class="' + (hol ? "day-row-holiday" : sun ? "day-row-sunday" : "") + '">' +
        '<td style="text-align:left;white-space:nowrap"><button type="button" class="btn-ghost btn-sm" data-day="' + iso + '">' + d.getDate() + ' <span style="font-size:10px">' + WD[d.getDay()] + "</span></button>" +
        (hol ? '<div style="font-size:10px" title="' + esc(hol.nombre || "Feriado") + '">' + icon("ban") + ' ' + esc((hol.nombre || "FERIADO").slice(0, 12)) + "</div>" : "") + "</td>" +
        emps.map((e) => '<td class="daycell" data-entry-day="' + iso + '" data-entry-emp="' + e.id + '" title="Doble clic para registrar / editar">' + cell(iso, e.id) + "</td>").join("") +
        (showDayTotals ? "<td>" + (tot > 0 ? "<b>" + esc(fmtC(Math.round(tot * 100))) + "</b>" : '<span style="color:var(--ink-soft)">·</span>') + "</td>" : "") +
        "</tr>";
    }).join("") + "</tbody></table></div>" +
    '<div class="sheet-actions"><span class="spacer"></span><button type="button" class="btn-ghost" id="dgClose">Cerrar</button></div>';
  $("#dgClose").addEventListener("click", () => closeSheet("dailySheet"));
  const tot = $("#dgTotals");
  if (tot) tot.addEventListener("change", () => {
    showDayTotals = tot.checked;
    try { localStorage.setItem("nomina-show-totals", showDayTotals ? "1" : "0"); } catch (e) {}
    renderDailyGrid();
  });
  $$("#dailyGridView [data-day]").forEach((b) => b.addEventListener("click", () => openDayDetail(b.dataset.day)));
  if (!p.pagada) {
    $$("#dailyGridView .daycell").forEach((td) => td.addEventListener("dblclick", () => startInlineEdit(td, td.dataset.entryDay, td.dataset.entryEmp)));
  }
}
function startInlineEdit(td, fecha, empId) {
  const p = periodDetail;
  if (!p || p.pagada || td.querySelector("input")) return;
  const dbl = isDouble(fecha);
  const field = dbl ? "extra100" : "extra35";
  const ex = (periodFull.entries || []).find((x) => x.fecha === fecha && x.empleado_id === empId);
  const cur = ex ? (Number(ex[field]) || 0) : 0;
  td.innerHTML = '<input type="number" step="0.25" min="0" placeholder="' + (dbl ? "h100" : "h35") + '" value="' + (cur || "") + '">';
  const inp = td.querySelector("input");
  inp.focus();
  try { inp.select(); } catch (e) {}
  let done = false;
  const commit = async (save) => {
    if (done) return;
    done = true;
    if (save) {
      const v = Math.max(0, parseFloat(inp.value) || 0);
      if (v > 0 || ex) {
        try { await api(API + "/periods/" + p.id + "/entries", {method: "POST", body: {empleado_id: empId, fecha, [field]: v}}); }
        catch (e) { toast(e.message, true); }
      }
    }
    await openPeriod(p.id, true);
    renderDailyGrid();
  };
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); commit(true); }
    else if (e.key === "Escape") commit(false);
  });
  inp.addEventListener("blur", () => commit(true));
  inp.addEventListener("click", (e) => e.stopPropagation());
  inp.addEventListener("dblclick", (e) => e.stopPropagation());
}
/* ---------- detalle de horas por empleado (modal como en la app original) ---------- */
let detPeriodId = "", detEmpId = "", detBound = false;
function hideDetMenu() {
  const m = $("#detMenu");
  if (m) m.classList.add("hidden");
  const b = $("#detActionsBtn");
  if (b) b.setAttribute("aria-expanded", "false");
}
function bindDetalleSheet() {
  if (detBound) return;
  detBound = true;
  const btn = $("#detActionsBtn");
  if (btn) btn.addEventListener("click", (e) => {
    e.stopPropagation();
    const m = $("#detMenu");
    const willOpen = m.classList.contains("hidden");
    hideDetMenu();
    if (willOpen) { m.classList.remove("hidden"); btn.setAttribute("aria-expanded", "true"); }
  });
  const v = $("#detVolante");
  if (v) v.addEventListener("click", () => { hideDetMenu(); if (detPeriodId) download(API + "/periods/" + detPeriodId + "/volante-pdf?empleado_id=" + encodeURIComponent(detEmpId)); });
  const dpdf = $("#detPdf");
  if (dpdf) dpdf.addEventListener("click", () => { hideDetMenu(); if (detPeriodId) download(API + "/periods/" + detPeriodId + "/detalle-pdf?empleado_id=" + encodeURIComponent(detEmpId)); });
  document.addEventListener("click", (e) => {
    const m = $("#detMenu");
    if (m && !m.classList.contains("hidden") && e.target.closest && !e.target.closest(".det-export-wrap")) hideDetMenu();
  });
}
function openDetalleModal(periodId, empleadoId) {
  const p = periodDetail;
  const emp = employeesCache.find((e) => e.id === empleadoId) || null;
  if (!p || !emp || !periodFull) return;
  detPeriodId = periodId;
  detEmpId = empleadoId;
  const rates = _empRates(emp);
  const rows = (periodFull.entries || []).filter((en) => en.empleado_id === empleadoId).map((en) => {
    const e35 = Number(en.extra35) || 0, e100 = Number(en.extra100) || 0;
    const nc = Number(en.noct) || 0, aus = Number(en.aus_horas) || 0;
    const dbl = isDouble(en.fecha);
    const parts = [];
    if (e35) parts.push(e35 + "h" + (dbl ? "100" : " ext"));
    if (e100) parts.push(e100 + "h100");
    if (nc) parts.push(nc + "h" + (dbl ? "100" : " noct"));
    if (aus) parts.push("aus. " + aus + "h");
    const amt = dbl ? (e35 + e100 + nc) * rates.v100 : e35 * rates.vExtra + e100 * rates.v100 + nc * rates.vNoct;
    return {fecha: en.fecha, parts: parts.join(" + ") || "—", amt: amt, nota: en.nota || ""};
  }).sort((a, b) => a.fecha < b.fecha ? -1 : a.fecha > b.fecha ? 1 : 0);
  const tot = rows.reduce((sm, x) => sm + x.amt, 0);
  $("#empDetalleSub").textContent = emp.nombre + " · " + periodLabel(p);
  $("#empDetalleBody").innerHTML =
    '<div style="overflow-x:auto;max-height:50vh;overflow-y:auto;margin-bottom:10px"><table class="emp-det-table"><thead><tr>' +
    '<th>Fecha</th><th>Detalle</th><th class="r">Monto</th></tr></thead><tbody>' +
    (rows.length ? rows.map((x) => "<tr><td style=\"white-space:nowrap\">" + esc(dmy(x.fecha)) + "</td><td>" + esc(x.parts) + (x.nota ? '<div style="font-size:11px;color:var(--ink-soft)">' + esc(x.nota) + "</div>" : "") + '</td><td class="r mono">' + esc(fmtC(Math.round(x.amt * 100))) + "</td></tr>").join("")
      : '<tr><td colspan="3" style="padding:12px;text-align:center;color:var(--ink-soft)">Sin registros en esta quincena.</td></tr>') +
    "</tbody></table></div>" +
    '<div style="display:flex;justify-content:space-between;font-size:14px;padding:6px 0 2px"><b>Total horas extra</b><b style="font-family:ui-monospace,Menlo,Consolas,monospace">' + esc(fmtC(Math.round(tot * 100))) + "</b></div>";
  hideDetMenu();
  bindDetalleSheet();
  openSheet("empDetalleSheet");
}
async function openDayDetail(iso) {
  const p = periodDetail;
  if (!p) return;
  const readonly = !!p.pagada;
  const hol = holidaysCache.find((h) => h.fecha === iso);
  const list = (periodFull.entries || []).filter((x) => x.fecha === iso);
  const badge = hol ? ' <span class="day-tag day-holiday">FERIADO · ' + esc(hol.nombre || "") + "</span>"
    : isSunday(iso) ? ' <span class="day-tag day-sunday">DOMINGO</span>' : "";
  $("#dailyGridView").classList.add("hidden");
  const dv = $("#dailyDayView");
  dv.classList.remove("hidden");
  dv.innerHTML =
    "<h3 style='margin:0 0 4px'>Día " + esc(dmy(iso)) + " · " + esc(periodLabel(p)) + badge + "</h3>" +
    '<div class="hint">' + list.length + " registro(s)" + ((hol || isSunday(iso)) ? " · las horas trabajadas aplican al 100%" : "") + "</div>" +
    (readonly ? "" : '<button type="button" class="btn-ghost" id="ddHoliday" style="width:100%;margin-bottom:12px">' + (hol ? icon("ban") + " Quitar feriado" : icon("ban") + " Marcar como feriado") + "</button>") +
    (list.length ? list.map((en) => {
        const emp = employeesCache.find((x) => x.id === en.empleado_id);
        return '<div class="report-card" style="display:flex;gap:10px;align-items:flex-start"><div style="flex:1;min-width:0">' +
          '<div class="report-title">' + esc(emp ? emp.nombre : en.empleado_id) + "</div>" +
          '<div class="report-sub">extra ' + (en.extra35 || 0) + "h · 100% " + (en.extra100 || 0) + "h · noct. " + (en.noct || 0) + "h · aus. " + (en.aus_horas || 0) + "h" + (en.aus_pagadas ? " (pagadas)" : "") + (en.nota ? " · " + esc(en.nota) : "") + "</div></div>" +
          (readonly ? "" : '<button type="button" class="btn-ghost btn-sm" data-edit-en="' + en.id + '">Editar</button><button type="button" class="remove-btn" data-del-en="' + en.id + '" aria-label="Borrar">✕</button>') +
          "</div>";
      }).join("") : '<div class="empty"><p>Sin registros este día.</p></div>') +
    '<div class="sheet-actions">' +
    (readonly ? "" : '<button type="button" class="btn-primary" id="ddAdd" style="flex:1">+ Agregar</button>') +
    '<button type="button" class="btn-ghost" id="ddBack" style="flex:1">Volver al calendario</button></div>';
  $("#ddBack").addEventListener("click", () => { dv.classList.add("hidden"); $("#dailyGridView").classList.remove("hidden"); renderDailyGrid(); });
  if (readonly) return;
  const holBtn = $("#ddHoliday");
  if (holBtn) holBtn.addEventListener("click", async () => {
    try {
      if (hol) await api(API + "/holidays/" + hol.id, {method: "DELETE"});
      else {
        const nombre = await promptDialog({title: "Marcar feriado", label: "Nombre del feriado", placeholder: "Ej.: Día de la Constitución"});
        if (nombre === null) return;
        await api(API + "/holidays", {method: "POST", body: {fecha: iso, nombre: nombre || "Feriado"}});
      }
      await loadHolidays();
      await openPeriod(p.id, true);
      renderDailyGrid();
      openDayDetail(iso);
    } catch (e) { toast(e.message, true); }
  });
  const addBtn = $("#ddAdd");
  if (addBtn) addBtn.addEventListener("click", () => openEntrySheet(null, null, iso));
  dv.querySelectorAll("[data-edit-en]").forEach((b) => b.addEventListener("click", () => {
    const en = (periodFull.entries || []).find((x) => x.id === b.dataset.editEn);
    if (en) openEntrySheet(en.empleado_id, en);
  }));
  dv.querySelectorAll("[data-del-en]").forEach((b) => b.addEventListener("click", async () => {
    const enId = b.dataset.delEn;
    await undoableDelete({
      title: "Borrar registro", message: "Se quitará este registro de horas del día.", confirmText: "Borrar", doneText: "Registro borrado",
      optimistic: () => { pendingEntries.add(enId); const row = b.closest(".report-card"); if (row) row.remove(); },
      restore: () => { pendingEntries.delete(enId); openPeriod(p.id, true).then(() => openDayDetail(iso)); },
      execute: async () => { await api(API + "/entries/" + enId, {method: "DELETE"}); },
      onDone: () => { pendingEntries.delete(enId); openPeriod(p.id, true).then(() => { renderDailyGrid(); openDayDetail(iso); }); loadPeriods(); },
    });
  }));
}

/* ---------- vacaciones ---------- */
function fmtDays(n) { return String(Math.round((Number(n) || 0) * 2) / 2); }
let vacShowInactive = false, vacDetailEmpId = null;
const pendingVacations = new Set(), pendingPayouts = new Set();
function vacationWorkdaysClient(inicioIso, finIso) {
  const a = parseISO(inicioIso), b = parseISO(finIso);
  if (!a || !b || b < a) return 0;
  const hol = new Set(holidaysCache.map((h) => h.fecha));
  let total = 0;
  for (let d = new Date(a); d <= b; d.setDate(d.getDate() + 1)) {
    const dow = d.getDay();
    const iso = d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
    if (dow === 0 || hol.has(iso)) continue;
    total += dow === 6 ? 0.5 : 1;
  }
  return Math.round(total * 2) / 2;
}
async function loadVacations() {
  try {
    const sel = $("#vacEmp");
    const cur = sel.value || "all";
    sel.innerHTML = '<option value="all">Todos los empleados</option>' + employeesCache.map((e) => '<option value="' + e.id + '">' + esc(e.nombre) + "</option>").join("");
    sel.value = cur;
    const params = new URLSearchParams();
    if (vacShowInactive) params.set("show_inactive", "1");
    if (cur && cur !== "all") params.set("empleado_id", cur);
    const r = await api(API + "/vacations/balance?" + params.toString());
    const chip = $("#vacShowInactive");
    chip.textContent = "Mostrar inactivos";
    chip.classList.toggle("active", vacShowInactive);
    $("#vacationList").innerHTML = r.balances.map((b) => {
      const e = b.empleado;
      const neg = b.balance < 0;
      return '<article class="report-card"><div class="rc-top"><div><div class="report-title">' + esc(e.nombre) +
        (e.estado === "inactivo" ? ' <span class="badge badge-draft">inactivo</span>' : "") + "</div>" +
        '<div class="report-period">' + esc([e.fecha_ingreso ? "Ingreso: " + dmy(e.fecha_ingreso) : "", b.years + " año(s) cumplidos", "Corresponde: " + fmtDays(b.accrued), "Tomados: " + fmtDays(b.taken), "Pagados: " + fmtDays(b.paid), (b.anticipado_pendiente ? "Anticipo pend.: " + fmtDays(b.anticipado_pendiente) : ""), "Saldo: " + fmtDays(b.balance)].filter(Boolean).join(" · ")) + "</div></div>" +
        '<span class="badge ' + (neg ? "badge-aging" : "badge-paid") + '">' + (neg ? "Saldo negativo" : "Al día") + "</span></div>" +
        '<div class="report-actions"><button type="button" class="btn-primary btn-sm" data-vac-detail="' + e.id + '">Ver detalle</button></div></article>';
    }).join("");
    $("#vacationEmpty").classList.toggle("hidden", r.balances.length > 0);
    $$("#vacationList [data-vac-detail]").forEach((el) => el.addEventListener("click", () => openVacationDetail(el.dataset.vacDetail)));
  } catch (e) { toast(e.message, true); }
}
$("#vacEmp").addEventListener("change", loadVacations);
$("#btnVacPdf").addEventListener("click", () => { const v = $("#vacEmp").value; download(API + "/vacations/pdf" + (v && v !== "all" ? "?empleado_id=" + encodeURIComponent(v) : "")); });
$("#btnVacCsv").addEventListener("click", () => { const v = $("#vacEmp").value; download(API + "/vacations/csv" + (v && v !== "all" ? "?empleado_id=" + encodeURIComponent(v) : "")); });
$("#vacShowInactive").addEventListener("click", () => { vacShowInactive = !vacShowInactive; loadVacations(); });
function showVacationDetailView() {
  $("#view-nomina").classList.add("hidden");
  $("#view-nomina-period").classList.add("hidden");
  $("#view-vacation-detail").classList.remove("hidden");
  renderModuleTabbar(); updateFab();
  window.scrollTo({top: 0});
}
$("#btnBackVacations").addEventListener("click", () => {
  $("#view-vacation-detail").classList.add("hidden");
  showListView(); setActiveTab("vacaciones"); loadVacations();
});
async function openVacationDetail(empId) {
  try {
    const r = await api(API + "/vacations/employees/" + empId);
    vacDetailEmpId = empId;
    const emp = r.empleado, b = r.balance;
    const diarioCents = paySettings ? Math.round((emp.salario_cents / 100) / (paySettings.dias_mes || 23.83) * 100) : 0;
    const badge = (iso) => {
      const d = parseISO(iso);
      return d ? '<div class="date-badge"><span class="d">' + d.getDate() + '</span><span class="m">' + esc(d.toLocaleDateString("es", {month: "short"}).replace(".", "")) + "</span></div>" : "";
    };
    const _asg = (arr) => (arr || []).map((a) => fmtDays(a.days) + "d \u2192 " + a.year + "\u00b0 a\u00f1o").join(" \u00b7 ");
    const _ant = (it) => {
      if (!it || !it.anticipado) return "";
      const abs = _asg(it.anticipos_absorbidos);
      return " · anticipo " + fmtDays(it.anticipado) + "d" + (abs ? " absorbido: " + abs : "") + ((it.anticipado_pendiente || 0) > 0 ? " · pendiente " + fmtDays(it.anticipado_pendiente) + "d" : "");
    };
    const vacCard = (v) =>
      '<div class="report-card vac-card">' + badge(v.inicio) + '<div class="vac-main">' +
      '<span class="report-title">' + fmtDays(v.dias_taken) + " día(s)" +
      ' <span class="badge vac-status" style="background:' + esc(v.status.color) + ';color:#fff">' + esc(v.status.label) + "</span></span>" +
      '<span class="report-sub" style="display:block">' + esc(v.fin ? "desde " + dmy(v.inicio) + " → " + dmy(v.fin) : "desde " + dmy(v.inicio)) + (_asg(v.asignaciones) ? " · " + esc(_asg(v.asignaciones)) : "") + _ant(v) + (v.nota ? " · " + esc(v.nota) : "") + "</span>" +
      '<span class="sp-foot"><span class="expense-amount vac-amount">' + esc(fmtC(Math.round(v.dias_taken * diarioCents))) + '</span><span class="vac-btns"><button type="button" class="btn-mini icon-btn-act" data-vac-edit="' + v.id + '" aria-label="Editar" title="Editar">' + icon("edit") + '</button><button type="button" class="btn-mini icon-btn-act danger" data-vac-del="' + v.id + '" aria-label="Eliminar" title="Eliminar">' + icon("trash") + "</button></span></span></div></div>";
    const payCard = (p) =>
      '<div class="report-card vac-card">' + badge(p.fecha) + '<div class="vac-main">' +
      '<span class="report-title">' + fmtDays(p.dias) + " día(s)" +
      ' <span class="badge vac-status" style="background:' + esc(p.status.color) + ';color:#fff">' + esc(p.status.label) + "</span></span>" +
      '<span class="report-sub" style="display:block">pagado ' + esc(dmy(p.fecha)) + (_asg(p.asignaciones) ? " · " + esc(_asg(p.asignaciones)) : "") + _ant(p) + (p.nota ? " · " + esc(p.nota) : "") + "</span>" +
      '<span class="sp-foot"><span class="expense-amount vac-amount">' + esc(fmtC(p.monto_cents)) + '</span><span class="vac-btns"><button type="button" class="btn-mini icon-btn-act" data-pay-edit="' + p.id + '" aria-label="Editar" title="Editar">' + icon("edit") + '</button><button type="button" class="btn-mini icon-btn-act danger" data-pay-del="' + p.id + '" aria-label="Eliminar" title="Eliminar">' + icon("trash") + "</button></span></span></div></div>";
    $("#vacationDetail").innerHTML =
      '<article class="report-card"><div class="rc-top"><div><div class="report-title">' + esc(emp.nombre) + "</div>" +
      '<div class="report-period">Ingreso: ' + esc(emp.fecha_ingreso ? dmy(emp.fecha_ingreso) : "—") + (emp.fecha_ingreso ? " · " + b.years + " año(s) cumplidos" : " · sin fecha de ingreso") + (b.anticipado_pendiente ? " · Anticipo pendiente: " + fmtDays(b.anticipado_pendiente) + "d" : "") + "</div></div></div>" +
      '<div class="summary" style="grid-template-columns:repeat(4,minmax(0,1fr));margin-top:10px">' +
      '<div class="sum-card"><span class="sum-label">Corresp.</span><span class="sum-amount">' + fmtDays(b.accrued) + "</span></div>" +
      '<div class="sum-card"><span class="sum-label">Tomados</span><span class="sum-amount">' + fmtDays(b.taken) + "</span></div>" +
      '<div class="sum-card"><span class="sum-label">Pagados</span><span class="sum-amount">' + fmtDays(b.paid) + "</span></div>" +
      '<div class="sum-card' + (b.balance < 0 ? " warn" : " ok") + '"><span class="sum-label">Saldo</span><span class="sum-amount">' + fmtDays(b.balance) + "</span></div></div>" +
      '<div class="vac-actions"><button type="button" class="btn-primary btn-sm" id="btnVacAdd">＋ Días disfrutados</button>' +
      '<button type="button" class="btn-ghost btn-sm" id="btnPayAdd">' + icon("banknote") + ' Días pagados</button>' +
      '<button type="button" class="btn-ghost btn-sm" id="btnVacDetailCsv">' + icon("download") + ' CSV</button>' +
      '<button type="button" class="btn-ghost btn-sm" id="btnVacDetailPdf">' + icon("download") + ' PDF</button></div></article>' +
      "<h3>" + icon("umbrella") + " Días disfrutados (" + fmtDays(r.vacations.reduce((s, v) => s + v.dias_taken, 0)) + ")</h3>" +
      (r.vacations.length ? r.vacations.map(vacCard).join("") : '<div class="empty"><p>Sin días disfrutados todavía.</p></div>') +
      "<h3 style='margin-top:14px'>" + icon("banknote") + " Días pagados (" + fmtDays(r.payouts.reduce((s, p) => s + (Number(p.dias) || 0), 0)) + ")</h3>" +
      (r.payouts.length ? r.payouts.map(payCard).join("") : '<div class="empty"><p>Sin días pagados todavía.</p></div>');
    showVacationDetailView();
    const on = (sel, fn) => { const el = $(sel); if (el) el.addEventListener("click", fn); };
    on("#btnVacAdd", () => openVacSheet(emp.id));
    on("#btnPayAdd", () => openPayoutSheet(emp.id));
    on("#btnVacDetailCsv", () => download(API + "/vacations/csv?empleado_id=" + encodeURIComponent(emp.id)));
    on("#btnVacDetailPdf", () => download(API + "/vacations/pdf?empleado_id=" + encodeURIComponent(emp.id)));
    $$("#vacationDetail [data-vac-edit]").forEach((el) => el.addEventListener("click", () => {
      const v = r.vacations.find((x) => x.id === el.dataset.vacEdit);
      if (v) openVacSheet(emp.id, v);
    }));
    $$("#vacationDetail [data-vac-del]").forEach((el) => el.addEventListener("click", async () => {
      const vid = el.dataset.vacDel;
      await undoableDelete({
        title: "Eliminar vacaciones", message: "Se eliminará este registro de vacaciones.", confirmText: "Eliminar", doneText: "Vacaciones eliminadas",
        optimistic: () => { pendingVacations.add(vid); const row = el.closest(".report-card"); if (row) row.remove(); },
        restore: () => { pendingVacations.delete(vid); openVacationDetail(emp.id); },
        execute: async () => { await api(API + "/vacations/" + vid, {method: "DELETE"}); },
        onDone: () => { pendingVacations.delete(vid); openVacationDetail(emp.id); loadVacations(); },
      });
    }));
    $$("#vacationDetail [data-pay-edit]").forEach((el) => el.addEventListener("click", () => {
      const p = r.payouts.find((x) => x.id === el.dataset.payEdit);
      if (p) openPayoutSheet(emp.id, p);
    }));
    $$("#vacationDetail [data-pay-del]").forEach((el) => el.addEventListener("click", async () => {
      const pid = el.dataset.payDel;
      await undoableDelete({
        title: "Eliminar pago", message: "El saldo del empleado se recalculará.", confirmText: "Eliminar", doneText: "Pago eliminado",
        optimistic: () => { pendingPayouts.add(pid); const row = el.closest(".report-card"); if (row) row.remove(); },
        restore: () => { pendingPayouts.delete(pid); openVacationDetail(emp.id); },
        execute: async () => { await api(API + "/vacation-payouts/" + pid, {method: "DELETE"}); },
        onDone: () => { pendingPayouts.delete(pid); openVacationDetail(emp.id); loadVacations(); },
      });
    }));
  } catch (e) { toast(e.message, true); }
}
let editingVacation = null, editingPayout = null;
function _fillEmpSelect(sel, fixedId, currentId) {
  sel.innerHTML = employeesCache.map((e) => '<option value="' + e.id + '">' + esc(e.nombre) + (e.estado === "inactivo" ? " (inactivo)" : "") + "</option>").join("");
  if (currentId) sel.value = currentId;
  else if (fixedId) sel.value = fixedId;
}
function openVacSheet(fixedEmpId, vac) {
  editingVacation = vac || null;
  $("#vacSheetTitle").textContent = vac ? "Editar vacaciones" : "Registrar vacaciones";
  const fixedLabel = $("#vcEmpFixed");
  if (fixedEmpId) {
    const emp = employeesCache.find((e) => e.id === fixedEmpId);
    $("#vcEmpWrap").classList.add("hidden");
    fixedLabel.textContent = "Empleado: " + (emp ? emp.nombre : "");
    fixedLabel.classList.remove("hidden");
    _fillEmpSelect($("#vcEmp"), fixedEmpId, fixedEmpId);
  } else {
    $("#vcEmpWrap").classList.remove("hidden");
    fixedLabel.classList.add("hidden");
    _fillEmpSelect($("#vcEmp"), null, vac ? vac.empleado_id : null);
  }
  $("#vcInicio").value = vac ? vac.inicio : "";
  $("#vcFin").value = vac ? vac.fin : "";
  $("#vcNota").value = vac ? vac.nota : "";
  $("#btnDeleteVacation").classList.toggle("hidden", !vac);
  const prev = () => {
    const ini = $("#vcInicio").value, fin = $("#vcFin").value;
    const el = $("#vcPreview");
    if (!ini || !fin) { el.textContent = vac && !vac.fin ? "Registro anterior: " + fmtDays(vac.dias) + " día(s) · indica fin para recalcular o déjalo vacío para conservar." : ""; return; }
    const emp = employeesCache.find((e) => e.id === $("#vcEmp").value);
    const dias = vacationWorkdaysClient(ini, fin);
    const s = paySettings || {dias_mes: 23.83};
    el.textContent = dias > 0 ? "≈ " + fmtDays(dias) + " día(s) hábiles" + (emp ? " · ≈ " + fmtC(Math.round(dias * (emp.salario_cents / 100) / (s.dias_mes || 23.83) * 100)) : "") : "El rango no incluye días laborables.";
  };
  $("#vcInicio").onchange = prev; $("#vcFin").onchange = prev; prev();
  showErr("vcErr", null);
  openSheet("vacSheet");
}
$("#btnNewVacation").addEventListener("click", () => openVacSheet(null));
$("#btnCancelVac").addEventListener("click", () => closeSheet("vacSheet"));
$("#vacForm").addEventListener("submit", async (e) => {
  e.preventDefault(); showErr("vcErr", null);
  const payload = {empleado_id: $("#vcEmp").value, inicio: $("#vcInicio").value, fin: $("#vcFin").value, nota: $("#vcNota").value.trim()};
  try {
    if (editingVacation) await api(API + "/vacations/" + editingVacation.id, {method: "PATCH", body: payload});
    else await api(API + "/vacations", {method: "POST", body: payload});
    closeSheet("vacSheet"); toast(editingVacation ? "Vacaciones actualizadas." : "Vacaciones registradas.");
    if (vacDetailEmpId) openVacationDetail(vacDetailEmpId);
    loadVacations();
  } catch (err) { showErr("vcErr", err); }
});
$("#btnDeleteVacation").addEventListener("click", async () => {
  const v = editingVacation;
  if (!v) return;
  closeSheet("vacSheet");
  await undoableDelete({
    title: "Eliminar vacaciones", message: "Se eliminará este registro de vacaciones.", confirmText: "Eliminar", doneText: "Vacaciones eliminadas",
    optimistic: () => { pendingVacations.add(v.id); },
    restore: () => { pendingVacations.delete(v.id); if (vacDetailEmpId) openVacationDetail(vacDetailEmpId); },
    execute: async () => { await api(API + "/vacations/" + v.id, {method: "DELETE"}); },
    onDone: () => { pendingVacations.delete(v.id); if (vacDetailEmpId) openVacationDetail(vacDetailEmpId); loadVacations(); },
  });
});
function openPayoutSheet(fixedEmpId, payout) {
  editingPayout = payout || null;
  $("#payoutSheetTitle").textContent = payout ? "Editar pago de vacaciones" : "Pagar días de vacaciones";
  const fixedLabel = $("#vpEmpFixed");
  if (fixedEmpId) {
    const emp = employeesCache.find((e) => e.id === fixedEmpId);
    $("#vpEmpWrap").classList.add("hidden");
    fixedLabel.textContent = "Empleado: " + (emp ? emp.nombre : "");
    fixedLabel.classList.remove("hidden");
    _fillEmpSelect($("#vpEmp"), fixedEmpId, fixedEmpId);
  } else {
    $("#vpEmpWrap").classList.remove("hidden");
    fixedLabel.classList.add("hidden");
    _fillEmpSelect($("#vpEmp"), null, payout ? payout.empleado_id : null);
  }
  $("#vpFecha").value = payout ? payout.fecha : todayISO();
  $("#vpDias").value = payout ? payout.dias : "";
  $("#vpNota").value = payout ? payout.nota : "";
  $("#btnDeletePayout").classList.toggle("hidden", !payout);
  const prev = async () => {
    const emp = employeesCache.find((e) => e.id === $("#vpEmp").value);
    const el = $("#vpPreview");
    if (!emp) { el.textContent = ""; return; }
    const d = Math.round((parseFloat($("#vpDias").value) || 0) * 2) / 2;
    try {
      const det = await api(API + "/vacations/employees/" + emp.id);
      let disp = det.balance.balance;
      if (editingPayout) disp = Math.round((disp + (Number(editingPayout.dias) || 0)) * 2) / 2;
      const s = paySettings || {dias_mes: 23.83};
      el.textContent = "Disponibles: " + fmtDays(Math.max(0, disp)) + " día(s)" +
        (d > 0 ? " · ≈ " + fmtC(Math.round(d * (emp.salario_cents / 100) / (s.dias_mes || 23.83) * 100)) : "");
    } catch (e) { el.textContent = ""; }
  };
  $("#vpEmp").onchange = prev; $("#vpDias").oninput = prev; prev();
  showErr("vpErr", null);
  openSheet("payoutSheet");
}
$("#btnCancelPayout").addEventListener("click", () => closeSheet("payoutSheet"));
$("#payoutForm").addEventListener("submit", async (e) => {
  e.preventDefault(); showErr("vpErr", null);
  const payload = {empleado_id: $("#vpEmp").value, fecha: $("#vpFecha").value, dias: parseFloat($("#vpDias").value), nota: $("#vpNota").value.trim()};
  try {
    if (editingPayout) await api(API + "/vacation-payouts/" + editingPayout.id, {method: "PATCH", body: payload});
    else await api(API + "/vacation-payouts", {method: "POST", body: payload});
    closeSheet("payoutSheet"); toast(editingPayout ? "Pago actualizado." : "Días pagados. El empleado pierde el derecho a esos días.");
    if (vacDetailEmpId) openVacationDetail(vacDetailEmpId);
    loadVacations();
  } catch (err) { showErr("vpErr", err); }
});
$("#btnDeletePayout").addEventListener("click", async () => {
  const p = editingPayout;
  if (!p) return;
  closeSheet("payoutSheet");
  await undoableDelete({
    title: "Eliminar pago", message: "El saldo del empleado se recalculará.", confirmText: "Eliminar", doneText: "Pago eliminado",
    optimistic: () => { pendingPayouts.add(p.id); },
    restore: () => { pendingPayouts.delete(p.id); if (vacDetailEmpId) openVacationDetail(vacDetailEmpId); },
    execute: async () => { await api(API + "/vacation-payouts/" + p.id, {method: "DELETE"}); },
    onDone: () => { pendingPayouts.delete(p.id); if (vacDetailEmpId) openVacationDetail(vacDetailEmpId); loadVacations(); },
  });
});

/* ---------- FAB + refresco (segun tab activo) ---------- */
function updateFab() {
  const fab = $("#fab");
  let label = "", action = null;
  if (!detailOpen) {
    if (activeTabId === "quincenas") { label = "Nueva nómina"; action = () => openPeriodSheet(); }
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
  setupSheetDrag();
document.addEventListener("click", (e) => { const b = e.target.closest("[data-sheet-close]"); if (b) { const bd = b.closest(".sheet-backdrop"); if (bd) { resetSheetTransform(bd); bd.classList.add("hidden"); } } });
  document.addEventListener("click", (e) => { if (e.target.classList.contains("sheet-backdrop")) e.target.classList.add("hidden"); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { $$(".sheet-backdrop:not(.hidden)").forEach((b) => { resetSheetTransform(b); b.classList.add("hidden"); }); closeCalendar(); } });
  attachCalendars(document);
  loadHolidays().catch(() => {});
  initModuleTabs({
    tabs: [
      {id: "quincenas", label: "Nóminas", icon: "calendar", go: () => { showListView(); setActiveTab("quincenas"); loadPeriods(); }},
      {id: "empleados", label: "Empleados", icon: "users", go: () => { showListView(); setActiveTab("empleados"); }},
      {id: "vacaciones", label: "Vacaciones", icon: "umbrella", go: () => { showListView(); setActiveTab("vacaciones"); }},
      {id: "ajustes", label: "Ajustes", icon: "settings", go: () => { showListView(); setActiveTab("ajustes"); }},
    ],
    onTab: (id) => {
      if (id === "empleados") loadEmployees();
      if (id === "vacaciones") loadVacations();
      if (id === "ajustes") { loadHolidays(); loadSettingsIntoNomina(); }
      updateFab();
    },
  });
  const _np = new URLSearchParams(location.search);
  if (_np.get("q")) { $("#empSearch").value = _np.get("q"); empFilter = "todos"; syncEmpFilterUI(); } /* la busqueda global puede traer un inactivo */
  try { await Promise.all([loadPeriods(), loadEmployees()]); }
  finally { const sk = $("#moduleSkeleton"); if (sk) sk.remove(); }
  const accion = new URLSearchParams(location.search).get("accion") || "";
  if (accion === "nueva-quincena") setTimeout(() => { showListView(); setActiveTab("quincenas"); openPeriodSheet(); }, 350);
  else if (accion === "nuevo-empleado") setTimeout(() => { showListView(); setActiveTab("empleados"); openEmployeeSheet(); }, 350);
  else if (accion === "quincenas") setTimeout(() => { showListView(); setActiveTab("quincenas"); }, 150);
  else if (accion === "vacaciones") setTimeout(() => { showListView(); setActiveTab("vacaciones"); }, 150);
  else if (accion === "empleados") setTimeout(() => { showListView(); setActiveTab("empleados"); loadEmployees(); }, 150);
})();
