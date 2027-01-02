/* Kit JS compartido de modulos ERP (unica fuente de estos helpers).
   Lo cargan todas las paginas de modulo antes de su script.js; los modulos
   conservan solo su estado y logica propia. api/chat/sheets/dialogos/toast
   viven aqui (antes estaban copiados en cada modulo). */
"use strict";
/* $/$$ buscan primero en la vista SPA activa (ERP.activeViewEl): con varias
   vistas cacheadas los ids se duplican entre ellas y el ambito correcto es la activa. */
const $ = (s, r) => {
  const rootEl = r || (window.ERP && ERP.activeViewEl) || document;
  const el = rootEl.querySelector(s);
  return el || (r ? null : document.querySelector(s));
};
const $$ = (s, r) => {
  const rootEl = r || (window.ERP && ERP.activeViewEl) || document;
  const list = rootEl.querySelectorAll(s);
  return (list.length || r) ? Array.from(list) : Array.from(document.querySelectorAll(s));
};
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const ICONS = {
  "alert": "<path d=\"M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z\"/><path d=\"M12 9v4M12 17h.01\"/>",
  "arrowLeft": "<path d=\"M19 12H5\"/><path d=\"M12 19l-7-7 7-7\"/>",
  "ban": "<circle cx=\"12\" cy=\"12\" r=\"10\"/><path d=\"M4.9 4.9l14.2 14.2\"/>",
  "banknote": "<rect x=\"2\" y=\"6\" width=\"20\" height=\"12\" rx=\"2\"/><circle cx=\"12\" cy=\"12\" r=\"2.5\"/><path d=\"M6 12h.01M18 12h.01\"/>",
  "bulb": "<path d=\"M9 18h6\"/><path d=\"M10 22h4\"/><path d=\"M12 2a7 7 0 0 0-4 12.7c.6.5 1 1.4 1 2.3h6c0-.9.4-1.8 1-2.3A7 7 0 0 0 12 2z\"/>",
  "calendar": "<rect x=\"3\" y=\"4\" width=\"18\" height=\"18\" rx=\"2\"/><path d=\"M16 2v4M8 2v4M3 10h18\"/>",
  "camera": "<path d=\"M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z\"/><circle cx=\"12\" cy=\"13\" r=\"4\"/>",
  "chat": "<path d=\"M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z\"/>",
  "check": "<path d=\"M20 6 9 17l-5-5\"/>",
  "check-square": "<rect x=\"3\" y=\"3\" width=\"18\" height=\"18\" rx=\"3\"/><path d=\"M8.5 12.5l2.5 2.5 4.5-5\"/>",
  "checklist": "<path d=\"M9 11l3 3L22 4\"/><path d=\"M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11\"/>",
  "clock": "<circle cx=\"12\" cy=\"12\" r=\"10\"/><path d=\"M12 6v6l4 2\"/>",
  "copy": "<rect x=\"9\" y=\"9\" width=\"13\" height=\"13\" rx=\"2\"/><path d=\"M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1\"/>",
  "download": "<path d=\"M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4\"/><path d=\"M7 10l5 5 5-5M12 15V3\"/>",
  "edit": "<path d=\"M17 3a2.8 2.8 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5z\"/>",
  "eye": "<path d=\"M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z\"/><circle cx=\"12\" cy=\"12\" r=\"3\"/>",
  "file": "<path d=\"M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 1 2-2V8z\"/><path d=\"M14 2v6h6\"/><path d=\"M16 13H8M16 17H8\"/>",
  "flag": "<path d=\"M13.5 22H18a2 2 0 0 0 2-2V4\"/><path d=\"M6 22V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v4\"/><path d=\"M6 14h12\"/>",
  "folder": "<path d=\"M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z\"/>",
  "folder-open": "<path d=\"M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z\"/><path d=\"M6 19h12\"/>",
  "folder-plus": "<path d=\"M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z\"/><path d=\"M12 10v6M9 13h6\"/>",
  "image": "<rect x=\"3\" y=\"3\" width=\"18\" height=\"18\" rx=\"2\"/><circle cx=\"8.5\" cy=\"8.5\" r=\"1.5\"/><path d=\"M21 15l-5-5L5 21\"/>",
  "kanban": "<rect x=\"3\" y=\"4\" width=\"5\" height=\"16\" rx=\"1\"/><rect x=\"10\" y=\"4\" width=\"5\" height=\"10\" rx=\"1\"/><rect x=\"17\" y=\"4\" width=\"5\" height=\"13\" rx=\"1\"/>",
  "landmark": "<path d=\"M3 22h18\"/><path d=\"M6 18v-7M10 18v-7M14 18v-7M18 18v-7\"/><path d=\"M12 2 3 7h18z\"/>",
  "list": "<path d=\"M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01\"/>",
  "lock": "<rect x=\"3\" y=\"11\" width=\"18\" height=\"11\" rx=\"2\"/><path d=\"M7 11V7a5 5 0 0 1 10 0v4\"/>",
  "message-plus": "<path d=\"M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z\"/><path d=\"M12 7v6M9 10h6\"/>",
  "moreVertical": "<circle cx=\"12\" cy=\"5\" r=\"1.8\" fill=\"currentColor\" stroke=\"none\"/><circle cx=\"12\" cy=\"12\" r=\"1.8\" fill=\"currentColor\" stroke=\"none\"/><circle cx=\"12\" cy=\"19\" r=\"1.8\" fill=\"currentColor\" stroke=\"none\"/>",
  "package": "<path d=\"M21 8 12 3 3 8v8l9 5 9-5z\"/><path d=\"M3 8l9 5 9-5M12 13v8\"/>",
  "plus": "<path d=\"M12 5v14M5 12h14\"/>",
  "power": "<path d=\"M12 2v10\"/><path d=\"M18.4 6.6a9 9 0 1 1-12.8 0\"/>",
  "printer": "<path d=\"M6 9V2h12v7\"/><path d=\"M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2\"/><rect x=\"6\" y=\"14\" width=\"12\" height=\"8\"/>",
  "receipt": "<path d=\"M4 2v20l2-1 2 1 2-1 2 1 2-1 2 1 2-1 2 1V2l-2 1-2-1-2 1-2-1-2 1-2-1-2 1z\"/><path d=\"M8 7h8M8 11h8M8 15h5\"/>",
  "refresh": "<path d=\"M21 12a9 9 0 1 1-9-9c2.5 0 4.8 1 6.4 2.6L21 8\"/><path d=\"M21 3v5h-5\"/>",
  "send": "<path d=\"M22 2 11 13\"/><path d=\"M22 2 15 22l-4-9-9-4z\"/>",
  "settings": "<circle cx=\"12\" cy=\"12\" r=\"3\"/><path d=\"M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.2 2.2M16.9 16.9l2.2 2.2M19.1 4.9l-2.2 2.2M7.1 16.9l-2.2 2.2\"/>",
  "sparkles": "<path d=\"M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z\"/><path d=\"M18.6 15.5l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z\"/>",
  "trash": "<path d=\"M3 6h18\"/><path d=\"M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6\"/><path d=\"M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2\"/>",
  "truck": "<path d=\"M10 17h4V5H2v12h3\"/><path d=\"M20 17h2v-3.34a4 4 0 0 0-1.17-2.83L19 9h-5v8h2\"/><circle cx=\"7.5\" cy=\"17.5\" r=\"2.5\"/><circle cx=\"17.5\" cy=\"17.5\" r=\"2.5\"/>",
  "umbrella": "<path d=\"M12 2a8 8 0 0 1 8 8H4a8 8 0 0 1 8-8z\"/><path d=\"M12 10v6a2 2 0 0 0 4 0\"/>",
  "undo": "<path d=\"M3 7v6h6\"/><path d=\"M21 17a9 9 0 0 0-9-9 9 9 0 0 0-6 2.3L3 13\"/>",
  "unlock": "<rect x=\"3\" y=\"11\" width=\"18\" height=\"11\" rx=\"2\"/><path d=\"M7 11V7a5 5 0 0 1 9.9-1\"/>",
  "upload": "<path d=\"M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4\"/><path d=\"M17 8l-5-5-5 5M12 3v12\"/>",
  "users": "<path d=\"M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2\"/><circle cx=\"9\" cy=\"7\" r=\"4\"/><path d=\"M22 21v-2a4 4 0 0 0-3-3.87\"/><path d=\"M16 3.13a4 4 0 0 1 0 7.75\"/>",
  "x": "<path d=\"M18 6 6 18M6 6l12 12\"/>",
};
function icon(name) {
  return '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || "") + "</svg>";
}
let _apiInFlight = 0, _loaderTimer = null;
/* Estado IA (Cuenta): null=sin conocer, true/false tras /api/me. Declarado
   arriba porque ensureChatDom() se ejecuta durante la evaluacion del kit. */
let _aiEnabled = null;
function loadingStart(quiet) {
  if (quiet) return;
  _apiInFlight++;
  const bar = $("#loadingBar"); if (bar) bar.classList.remove("hidden");
  clearTimeout(_loaderTimer);
  _loaderTimer = setTimeout(() => { const p = $("#pageLoader"); if (p) p.classList.remove("hidden"); }, 900);
}
function finishLoading() {
  /* Oculta barra+overlay ya (shell visible): lo que siga cargando en segundo
     plano re-muestra el overlay solo si pasa el delay de loadingStart. */
  clearTimeout(_loaderTimer);
  const bar = $("#loadingBar"); if (bar) bar.classList.add("hidden");
  const p = $("#pageLoader"); if (p) p.classList.add("hidden");
}
window.ERP = window.ERP || {};
window.ERP.finishLoading = finishLoading;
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
      signal: opts.signal,
    });
    let data = null;
    try { data = await res.json(); } catch (e) { /* sin cuerpo */ }
    if (!res.ok) {
      const err = new Error((data && data.error) || ("Error " + res.status));
      err.status = res.status; err.data = data;
      if (res.status === 401 && typeof me !== "undefined" && me && path !== "/erp/api/me") location.href = "/erp/";
      throw err;
    }
    return data;
  } finally {
    loadingEnd(opts.quiet);
  }
}
function toast(msg, optsOrErr, onAction) {
  const isErr = optsOrErr === true;
  const opts = (optsOrErr && typeof optsOrErr === "object") ? optsOrErr : {};
  const action = opts.onAction || onAction || null;
  const t = $("#toast");
  t.innerHTML = '<span class="toast-msg">' + esc(msg) + "</span>" +
    (action ? '<button type="button" class="toast-undo">' + esc(opts.actionLabel || "Deshacer") + "</button>" : "") +
    (isErr || opts.type ? "" : '<span class="toast-bar"></span>');
  t.className = "toast" + (isErr ? " err" : (opts.type === "success" || opts.type === "warning" || opts.type === "info" ? " " + opts.type : ""));
  clearTimeout(toast._timer);
  const hide = () => t.classList.add("hidden");
  toast._timer = opts.ms === 0 ? null : setTimeout(hide, opts.ms || 3200);
  if (action) {
    const btn = t.querySelector(".toast-undo");
    if (btn) btn.addEventListener("click", () => { clearTimeout(toast._timer); hide(); action(); });
  }
}
/* Capas modales/no modales compartidas. Un solo gestor para dialogos, sheets,
   drawers y popovers: Escape cierra SOLO la capa superior, Tab queda atrapado
   en modales y el foco vuelve al disparador. La API queda disponible para los
   componentes nuevos de kit-ds.js sin duplicar la logica de foco. */
var _erpLayers = [];
function _layerFocusables(panel) {
  return Array.from(panel.querySelectorAll('button:not([disabled]), [href], input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'))
    .filter((el) => el.getClientRects().length && el.getAttribute("aria-hidden") !== "true");
}
function _layerRecord(bd) { return _erpLayers.find((r) => r.bd === bd || r.panel === bd); }
function _layerPrune() {
  /* Si un modulo oculta/retira un overlay por fuera de la API (o la SPA
     invalida un contenedor), no debe quedar una capa fantasma interceptando
     Escape/Tab y el foco. */
  let changed = false;
  _erpLayers.slice().forEach((r) => {
    if (r.closed) return;
    const gone = !r.bd.isConnected || r.bd.classList.contains("hidden");
    if (!gone) return;
    const idx = _erpLayers.indexOf(r);
    if (idx > -1) _erpLayers.splice(idx, 1);
    r.closed = true; changed = true;
    if (r.onClose) { try { r.onClose(null); } catch (e) { console.error(e); } }
  });
  if (changed) document.body.classList.toggle("erp-modal-open", _erpLayers.some((r) => r.modal));
}
function _layerClose(record, value) {
  if (!record || record.closed) return;
  const idx = _erpLayers.indexOf(record);
  if (idx > -1) _erpLayers.splice(idx, 1);
  record.closed = true;
  if (record.removeOnClose) record.bd.remove();
  else record.bd.classList.add("hidden");
  if (record.modal) {
    const anyModal = _erpLayers.some((r) => r.modal);
    document.body.classList.toggle("erp-modal-open", anyModal);
  }
  if (record.onClose) { try { record.onClose(value); } catch (e) { console.error(e); } }
  const opener = record.opener;
  if (opener && opener.isConnected && opener.getClientRects().length) {
    setTimeout(() => { try { opener.focus({preventScroll: true}); } catch (e) {} }, 0);
  }
}
function _layerPush(bd, panel, opts) {
  opts = opts || {};
  const old = _layerRecord(bd);
  if (old) _layerClose(old, null);
  const record = {
    bd: bd, panel: panel, opener: opts.opener || document.activeElement,
    modal: opts.modal !== false, outside: opts.outside !== false,
    escape: opts.escape !== false, removeOnClose: !!opts.removeOnClose,
    onClose: opts.onClose || null, anchor: opts.anchor || null, closed: false,
  };
  _erpLayers.push(record);
  if (record.modal) document.body.classList.add("erp-modal-open");
  if (opts.initialFocus !== false) {
    setTimeout(() => {
      if (record.closed) return;
      const target = opts.initialFocus || panel.querySelector("[autofocus]") || _layerFocusables(panel)[0] || panel;
      try { target.focus({preventScroll: true}); } catch (e) {}
    }, 35);
  }
  return record;
}
ERP._layers = {
  push: _layerPush,
  close: _layerClose,
  forElement: _layerRecord,
  closeElement: (el, value) => { const r = _layerRecord(el); if (r) _layerClose(r, value); },
  top: () => { _layerPrune(); return _erpLayers[_erpLayers.length - 1] || null; },
  closeAll: () => { _erpLayers.slice().reverse().forEach((r) => _layerClose(r, null)); },
  prune: _layerPrune,
  focusables: _layerFocusables,
};
/* Al ocultar una vista SPA, sus overlays y popovers deben desaparecer con
   ella (los singletons del shell viven fuera de [data-spa-view] y persisten). */
document.addEventListener("erp:viewhide", () => {
  _erpLayers.slice().forEach((r) => {
    const view = r.bd.closest && r.bd.closest("[data-spa-view]");
    if (view && view.style.display === "none") _layerClose(r, null);
  });
  if (_dsPopAnchor && _dsPopAnchor.closest) {
    const view = _dsPopAnchor.closest("[data-spa-view]");
    if (view && view.style.display === "none") ERP.closePopover();
  }
  _layerPrune();
});
document.addEventListener("keydown", (e) => {
  const top = ERP._layers.top();
  if (!top || top.closed) {
    if (e.key === "Escape" && typeof window.closeCalendar === "function") { try { window.closeCalendar(); } catch (err) { /* noop */ } }
    return;
  }
  if (e.key === "Escape" && top.escape && !e.defaultPrevented) {
    e.preventDefault(); e.stopPropagation(); _layerClose(top, null); return;
  }
  if (e.key === "Tab" && top.modal) {
    const items = _layerFocusables(top.panel);
    if (!items.length) { e.preventDefault(); try { top.panel.focus(); } catch (err) {} return; }
    const first = items[0], last = items[items.length - 1];
    if (!top.panel.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
    else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }
}, true);
function _dialog(html, onMount) {
  const root = $("#dialogRoot");
  if (!root) return Promise.resolve(null);
  return new Promise((resolve) => {
    root.innerHTML = '<div class="dialog-backdrop"><div class="dialog" role="dialog" aria-modal="true" tabindex="-1">' + html + "</div></div>";
    const bd = root.firstElementChild;
    const panel = bd.querySelector(".dialog");
    let record;
    const close = (v) => _layerClose(record, v);
    record = _layerPush(bd, panel, {removeOnClose: true, onClose: resolve});
    bd.addEventListener("click", (e) => { if (e.target === bd && ERP._layers.top() === record) close(null); });
    root._close = close;
    if (onMount) onMount(panel, close);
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
function resetSheetTransform(backdrop, keepExpanded) {
  const sheet = backdrop.querySelector(".sheet");
  if (!sheet) return;
  sheet.style.transition = ""; sheet.style.transform = "";
  sheet.classList.remove("dragging");
  if (!keepExpanded) sheet.classList.remove("expanded");
}
/* Con vistas SPA cacheadas puede haber ids repetidos: resolver primero en la vista activa. */
function sheetEl(id) {
  const rootEl = window.ERP && ERP.activeViewEl;
  const el = rootEl ? rootEl.querySelector('[id="' + id + '"]') : null;
  return el || document.getElementById(id);
}
function openSheet(id) {
  const bd = sheetEl(id);
  if (!bd) return;
  /* Los sheets creados dinamicamente (laboratorio, patrones, SPA) pueden
     insertarse despues del enlace inicial: enlazar su arrastre al abrir. */
  setupSheetDrag();
  resetSheetTransform(bd);
  bd.classList.remove("hidden");
  const panel = bd.querySelector(".sheet") || bd;
  panel.setAttribute("tabindex", "-1");
  const f = bd.querySelector("input:not([type=hidden]), select, textarea");
  _layerPush(bd, panel, {initialFocus: f || undefined, modal: panel.getAttribute("aria-modal") !== "false"});
}
function closeSheet(id) {
  const bd = sheetEl(id);
  if (!bd) return;
  resetSheetTransform(bd);
  if (_layerRecord(bd)) _layerClose(_layerRecord(bd), null);
  else bd.classList.add("hidden");
}
function setupSheetDrag() {
  document.querySelectorAll(".sheet-backdrop").forEach((backdrop) => {
    /* Idempotente: el SPA re-llama esto al montar cada vista; solo se enlazan
       los backdrops aun no enlazados (los de modulos recien montados). */
    if (backdrop.dataset.erpDragBound) return;
    backdrop.dataset.erpDragBound = "1";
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
        setTimeout(() => { if (_layerRecord(backdrop)) _layerClose(_layerRecord(backdrop), null); else backdrop.classList.add("hidden"); resetSheetTransform(backdrop); }, 210);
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
/* Host unico del shell fuera de las vistas SPA: los singletons (chat, toast,
   dialogos, loading, menu) viven aqui y persisten entre navegaciones sin
   moverse de contenedor en contenedor. display:contents = no genera caja. */
function shellHost() {
  var h = document.getElementById("erpShellHost");
  if (h) return h;
  var host = document.body || document.documentElement;
  if (!host) return null;
  h = document.createElement("div");
  h.id = "erpShellHost";
  host.appendChild(h);
  return h;
}
function ensureShellDom() {
  var host = shellHost();
  if (!host) return;
  if (!$("#loadingBar")) { var lb = document.createElement("div"); lb.id = "loadingBar"; lb.className = "loading-bar hidden"; lb.innerHTML = "<span></span>"; host.insertBefore(lb, host.firstChild); }
  if (!$("#pageLoader")) { var pl = document.createElement("div"); pl.id = "pageLoader"; pl.className = "page-loader hidden"; pl.innerHTML = '<div class="spinner" aria-hidden="true"></div><span>Cargando…</span>'; host.insertBefore(pl, host.firstChild); }
  if (!$("#dialogRoot")) { var dr = document.createElement("div"); dr.id = "dialogRoot"; host.appendChild(dr); }
  if (!$("#toast")) { var ts = document.createElement("div"); ts.id = "toast"; ts.className = "toast hidden"; host.appendChild(ts); }
}
/* Los singletons del shell viven en #erpShellHost (fuera de las vistas): este
   movimiento solo garantiza que esten ahi tras montar/restaurar una vista
   (p. ej. el sheet estatico del Home o de una carga directa de modulo). */
function moveShellDom() {
  var host = shellHost();
  if (!host) return;
  ["loadingBar", "pageLoader", "dialogRoot", "toast", "aiChatSheet", "btnAIChatFloat", "shortcutMenu"].forEach(function (id) {
    var el = document.getElementById(id);
    if (el && el.parentNode !== host) host.appendChild(el);
  });
}
window.ERP = window.ERP || {};
window.ERP.moveShellDom = moveShellDom;
var ERP_CHAT_SHEET_HTML = "<div id=\"aiChatSheet\" class=\"sheet-backdrop hidden\">\n  <div class=\"sheet chat-sheet\" role=\"dialog\" aria-modal=\"true\">\n    <div class=\"sheet-grip\"></div>\n    <div class=\"chat-topbar\">\n      <div class=\"chat-topbar-title\"><span class=\"chat-avatar lg\"><svg class=\"ico\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><path d=\"M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z\"/><path d=\"M18.6 15.5l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z\"/></svg></span><div><div class=\"chat-title\">Asistente IA</div><div class=\"chat-subtitle\" id=\"aiStatusLine\">En línea</div></div></div>\n      <div class=\"chat-top-actions\">\n        <button type=\"button\" class=\"chat-top-icon\" id=\"btnChatHistory\" title=\"Historial\" aria-label=\"Ver historial\"><svg class=\"ico\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><circle cx=\"12\" cy=\"12\" r=\"10\"/><path d=\"M12 6v6l4 2\"/></svg></button>\n        <button type=\"button\" class=\"chat-top-icon\" id=\"btnNewChatTop\" title=\"Nuevo chat\" aria-label=\"Nuevo chat\"><svg class=\"ico\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><path d=\"M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z\"/><path d=\"M12 7v6M9 10h6\"/></svg></button>\n        <button type=\"button\" class=\"sheet-close chat-top-close\" data-sheet-close aria-label=\"Cerrar\"><svg class=\"ico\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><path d=\"M18 6 6 18M6 6l12 12\"/></svg></button>\n      </div>\n    </div>\n    <div id=\"chatHistoryPanel\" class=\"chat-history-panel hidden\">\n      <div class=\"chat-history-head\"><span>Historial</span><button type=\"button\" class=\"icon-btn\" id=\"btnCloseHistory\" aria-label=\"Cerrar historial\"><svg class=\"ico\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><path d=\"M18 6 6 18M6 6l12 12\"/></svg></button></div>\n      <div id=\"chatHistoryList\"></div>\n    </div>\n    <div id=\"chatMessages\" class=\"chat-messages\"></div>\n    <div id=\"chatSuggests\" class=\"chips hidden\" style=\"margin:10px 0 0\">__CHIPS__</div>\n    <form id=\"chatForm\" class=\"chat-form\">\n      <button type=\"button\" id=\"btnSuggests\" class=\"icon-btn\" title=\"Sugerencias\" aria-expanded=\"false\" aria-label=\"Mostrar sugerencias\"><svg class=\"ico\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><path d=\"M9 18h6\"/><path d=\"M10 22h4\"/><path d=\"M12 2a7 7 0 0 0-4 12.7c.6.5 1 1.4 1 2.3h6c0-.9.4-1.8 1-2.3A7 7 0 0 0 12 2z\"/></svg></button>\n      <input id=\"chatInput\" autocomplete=\"off\" placeholder=\"Escribe tu mensaje…\" aria-label=\"Mensaje para la IA\">\n      <button type=\"submit\" class=\"btn-primary chat-send\" id=\"btnChatSend\" aria-label=\"Enviar\">➤</button>\n    </form>\n  </div>\n</div>";
function ensureChatDom() {
  var host = shellHost();
  if (!host) return;
  if (!$("#btnAIChatFloat")) {
    var b = document.createElement("button");
    b.type = "button"; b.id = "btnAIChatFloat"; b.className = "ai-fab" + (_aiEnabled === true ? "" : " hidden");
    b.setAttribute("aria-label", "Abrir asistente IA"); b.title = "Asistente IA";
    b.innerHTML = '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg><span class="ai-fab-badge hidden" id="aiFabBadge"></span>';
    host.appendChild(b);
  }
  if (!$("#chatMessages")) {
    var sugg = (window.ERP && ERP.chatSuggests) || [["Resumen de hoy", "¿Cómo va el negocio hoy? Dame un resumen"], ["Gastos por reportar", "¿Cuánto dinero tengo por reportar en gastos?"], ["Empleados activos", "¿Quiénes son mis empleados activos y cuánto ganan?"]];
    var chips = sugg.map(function (c) { return '<button type="button" class="chip" data-suggest="' + esc(c[1]) + '">' + esc(c[0]) + "</button>"; }).join("");
    var wrap = document.createElement("div");
    wrap.innerHTML = ERP_CHAT_SHEET_HTML.replace("__CHIPS__", chips);
    var sheetEl = wrap.firstElementChild;
    if (sheetEl) host.appendChild(sheetEl);
  }
}
ensureShellDom();
ensureChatDom();
window.ERP = window.ERP || {};
window.ERP.setupSheetDrag = setupSheetDrag;
setupSheetDrag();
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-sheet-close]");
  if (b) {
    const bd = b.closest(".sheet-backdrop");
    if (bd) { resetSheetTransform(bd); ERP._layers.closeElement(bd); }
  }
});
document.addEventListener("click", (e) => {
  if (!e.target.classList || !e.target.classList.contains("sheet-backdrop")) return;
  const r = _layerRecord(e.target);
  if (r && r === ERP._layers.top() && r.outside) { resetSheetTransform(e.target); _layerClose(r, null); }
});
function showErr(id, err) { const el = $("#" + id); if (!el) return; el.textContent = err ? err.message : ""; el.classList.toggle("hidden", !err); }
function todayISO() { const d = new Date(); return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); }
function dmy(iso) { if (!iso) return ""; const p = String(iso).slice(0, 10).split("-"); return p.length === 3 ? p[2] + "/" + p[1] + "/" + p[0] : String(iso); }
function debounce(fn, ms) { let t; return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); }; }
/* ---------- Escaneo QR (compartido; en Impuestos el 606 usa su flujo propio sobre el mismo parseo) ---------- */
let _scanLastRaw = "", _scanLastAt = 0, _scanAudio = null, _scanFlashOn = false;
let _scanActiveHandle = null;
function scanBeep(freq, ms) {
  try {
    if (!_scanAudio) _scanAudio = new (window.AudioContext || window.webkitAudioContext)();
    if (_scanAudio.state === "suspended") _scanAudio.resume();
    const o = _scanAudio.createOscillator(), g = _scanAudio.createGain();
    o.frequency.value = freq; o.type = "sine"; g.gain.value = 0.08;
    o.connect(g); g.connect(_scanAudio.destination);
    o.start(); o.stop(_scanAudio.currentTime + (ms || 120) / 1000);
  } catch (e) {}
}
function scanFeedback(err) {
  try { if (navigator.vibrate) navigator.vibrate(err ? [60, 40, 60] : 40); } catch (e) {}
  /* Flash visual en el reticle/marco del escaner de cada modulo (606 y Gastos). */
  ["scanReticle", "expScanReticle", "scanMobileFrame"].forEach((id) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.remove("flash-ok", "flash-err");
    void el.offsetWidth;
    el.classList.add(err ? "flash-err" : "flash-ok");
    setTimeout(() => el.classList.remove("flash-ok", "flash-err"), 350);
  });
}
/* jsQR vendorizado en el core (/erp/app/jsQR.min.js): se inyecta una sola vez
   y se espera antes de escanear (sin depender de CDN ni del timing SPA). */
let _jsqrPromise = null;
function _ensureJsQR() {
  if (window.jsQR) return Promise.resolve(true);
  if (_jsqrPromise) return _jsqrPromise;
  _jsqrPromise = new Promise((resolve) => {
    const sc = document.createElement("script");
    sc.src = "/erp/app/jsQR.min.js";
    sc.onload = () => resolve(!!window.jsQR);
    sc.onerror = () => resolve(false);
    document.head.appendChild(sc);
  });
  return _jsqrPromise;
}
/* Punto de enfoque real (object-fit: cover): del tap al video, para
   ImageCapture pointsOfInterest. */
function _scanCoverPoint(videoEl, e) {
  const rect = videoEl.getBoundingClientRect();
  const vw = videoEl.videoWidth, vh = videoEl.videoHeight;
  if (!vw || !vh || !rect.width || !rect.height) return null;
  const scale = Math.max(rect.width / vw, rect.height / vh);
  const ox = (rect.width - vw * scale) / 2, oy = (rect.height - vh * scale) / 2;
  const x = Math.round((e.clientX - rect.left - ox) / scale);
  const y = Math.round((e.clientY - rect.top - oy) / scale);
  return {
    x: Math.max(0, Math.min(vw - 1, x)), y: Math.max(0, Math.min(vh - 1, y)),
    px: e.clientX - rect.left, py: e.clientY - rect.top,
  };
}
function _scanDetector() {
  if (window.__bd) return window.__bd;
  if (window.BarcodeDetector) { try { window.__bd = new BarcodeDetector({formats: ["qr_code"]}); } catch (e) { window.__bd = null; } }
  return window.__bd;
}
async function _scanDecode(cv, ctx2) {
  const bd = _scanDetector();
  if (bd) { try { const res = await bd.detect(cv); if (res && res.length) return res[0].rawValue || ""; } catch (e) {} }
  try {
    const img = ctx2.getImageData(0, 0, cv.width, cv.height);
    const code = window.jsQR ? window.jsQR(img.data, cv.width, cv.height, {inversionAttempts: "attemptBoth"}) : null;
    if (code && code.data) return code.data;
  } catch (e) {}
  return "";
}
function _scanContrast(ctx2, w, h) {
  try {
    const img = ctx2.getImageData(0, 0, w, h); const d = img.data;
    let min = 255, max = 0;
    for (let i = 0; i < d.length; i += 4) { const v = (d[i] + d[i + 1] + d[i + 2]) / 3; if (v < min) min = v; if (v > max) max = v; }
    const range = Math.max(1, max - min);
    for (let i = 0; i < d.length; i += 4) {
      const c = Math.max(0, Math.min(255, Math.round(((d[i] + d[i + 1] + d[i + 2]) / 3 - min) / range * 255)));
      d[i] = c; d[i + 1] = c; d[i + 2] = c;
    }
    ctx2.putImageData(img, 0, 0);
  } catch (e) {}
}
/* Parseo del QR de factura electronica (DGII e-CF), igual que el 606:
   devuelve {encf, rnc_emisor, rnc_comprador, fecha, monto_total, itbis, ...} o null. */
/* Si el parametro de fecha viene con otro nombre (o sin nombre), se busca el
   patron de fecha en el texto crudo del QR (ya decodificado). */
function _huntDate(text) {
  let t = String(text || "");
  try { t = decodeURIComponent(t); } catch (e) { /* noop */ }
  const pats = [/\d{4}-\d{2}-\d{2}/, /\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}/, /\b\d{8}\b/];
  for (let i = 0; i < pats.length; i++) {
    const m = t.match(pats[i]);
    if (m) return m[0];
  }
  return "";
}
function parseFacturaQR(text) {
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
    const lower = name.toLowerCase(); let found = "";
    params.forEach((v, kk) => { if (kk.toLowerCase() === lower) found = v; });
    return found;
  };
  const digits = (v) => String(v || "").replace(/\D/g, "");
  const encf = ci("encf");
  const montoStr = ci("montototal") || ci("monto") || ci("total") || ci("totalpagado") || "";
  const montoTotal = parseFloat(String(montoStr).replace(",", ".")) || 0;
  if (!encf && !montoTotal) return null;
  return {
    encf: encf,
    rnc_emisor: digits(ci("rncemisor") || ci("rnc")),
    rnc_comprador: digits(ci("rnccomprador")),
    fecha: ci("fechaemision") || ci("fecha") || ci("fecha_emision") || _huntDate(raw),
    monto_total: montoTotal,
    itbis: montoTotal > 0 ? Math.round(montoTotal / 118 * 18 * 100) / 100 : 0,
    exento: false,
    fecha_firma: ci("fechafirma"),
    codigo_seguridad: ci("codigoseguridad") || ci("codigo"),
    source_url: raw.replace("/eCF/", "/ecf/"),
    raw: raw,
  };
}
async function scanQR(videoEl, opts) {
  opts = opts || {};
  await _ensureJsQR();
  const stream = await navigator.mediaDevices.getUserMedia({video: {facingMode: "environment"}});
  videoEl.srcObject = stream;
  await videoEl.play();
  const track = stream.getVideoTracks()[0];
  try {
    const caps = track.getCapabilities();
    const modes = caps.focusMode || [];
    if (modes.indexOf("continuous") > -1) track.applyConstraints({advanced: [{focusMode: "continuous"}]}).catch(() => {});
    else if (modes.indexOf("single-shot") > -1) track.applyConstraints({advanced: [{focusMode: "single-shot"}]}).catch(() => {});
  } catch (e) {}
  videoEl._scanTrack = track;
  if (!videoEl.dataset.scanTapBound) {
    videoEl.dataset.scanTapBound = "1";
    videoEl.addEventListener("click", (e) => {
      try {
        const tr = videoEl._scanTrack;
        if (!tr || !tr.getCapabilities) return;
        const caps = tr.getCapabilities();
        const modes = caps.focusMode || [];
        const pt = _scanCoverPoint(videoEl, e);
        if (pt && videoEl.parentElement) {
          const rip = document.createElement("span");
          rip.className = "tap-ripple";
          rip.style.left = pt.px + "px";
          rip.style.top = pt.py + "px";
          videoEl.parentElement.appendChild(rip);
          setTimeout(() => rip.remove(), 500);
        }
        const fallback = () => {
          if (modes.indexOf("single-shot") > -1) tr.applyConstraints({advanced: [{focusMode: "single-shot"}]}).catch(() => {});
          else if (modes.indexOf("continuous") > -1) tr.applyConstraints({advanced: [{focusMode: "continuous"}]}).catch(() => {});
        };
        if (pt && typeof ImageCapture !== "undefined") {
          new ImageCapture(tr)
            .setOptions({focusMode: "single-shot", pointsOfInterest: [{x: pt.x, y: pt.y}]})
            .catch(fallback);
        } else fallback();
      } catch (err) {}
    });
  }
  const cv = document.createElement("canvas");
  const ctx2 = cv.getContext("2d", {willReadFrequently: true});
  let alive = true;
  async function loop() {
    if (!alive) return;
    requestAnimationFrame(loop);
    if (videoEl.readyState < videoEl.HAVE_ENOUGH_DATA) return;
    const vw = videoEl.videoWidth, vh = videoEl.videoHeight;
    if (!vw || !vh) return;
    const scale = Math.min(1, 960 / Math.max(vw, vh));
    cv.width = Math.round(vw * scale); cv.height = Math.round(vh * scale);
    try { ctx2.drawImage(videoEl, 0, 0, cv.width, cv.height); } catch (e) { return; }
    _scanContrast(ctx2, cv.width, cv.height);
    const code = await _scanDecode(cv, ctx2);
    const now = Date.now();
    if (code) {
      if (code !== _scanLastRaw || now - _scanLastAt > 4000) {
        _scanLastRaw = code; _scanLastAt = now;
        if (opts.beep !== false) scanBeep(880, 120);
        if (opts.onStatus) opts.onStatus("QR detectado");
        if (opts.onText) opts.onText(code);
      }
    } else if (now - _scanLastAt > 1500) _scanLastRaw = "";
  }
  loop();
  const handle = {
    stop: () => {
      alive = false;
      if (_scanActiveHandle === handle) _scanActiveHandle = null;
      try { if (track.getCapabilities && track.getCapabilities().torch && _scanFlashOn) track.applyConstraints({advanced: [{torch: false}]}).catch(() => {}); } catch (e) {}
      _scanFlashOn = false;
      stream.getTracks().forEach((t) => t.stop());
    },
    toggleFlash: async () => {
      try {
        const caps = track.getCapabilities();
        if (!caps || !caps.torch) { toast("Flash no disponible.", true); return false; }
        _scanFlashOn = !_scanFlashOn;
        await track.applyConstraints({advanced: [{torch: _scanFlashOn}]});
        return _scanFlashOn;
      } catch (e) { toast("No se pudo controlar el flash.", true); return _scanFlashOn; }
    },
  };
  _scanActiveHandle = handle;
  return handle;
}
window.ERP = window.ERP || {};
window.ERP.scanQR = scanQR;
/* Al ocultar la vista (SPA), el escaner no debe seguir en segundo plano. */
document.addEventListener("erp:viewhide", () => { if (_scanActiveHandle) _scanActiveHandle.stop(); });
window.ERP.parseFacturaQR = parseFacturaQR;
window.ERP.scanBeep = scanBeep;
window.ERP.scanFeedback = scanFeedback;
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
  const tables = [];
  s = s.replace(/^(\|[^\n]*\|)\n\|[\s:\-|]+\|\n((?:\|[^\n]*\|\n?)+)/gm, (m, head, body) => {
    const cells = (row, tag) => row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => "<" + tag + ">" + c.trim() + "</" + tag + ">").join("");
    const rows = body.split("\n").filter((r) => r.trim().startsWith("|")).map((r) => "<tr>" + cells(r, "td") + "</tr>").join("");
    tables.push('<table class="chat-table"><thead><tr>' + cells(head, "th") + "</tr></thead><tbody>" + rows + "</tbody></table>");
    return "\u0001TABLE" + (tables.length - 1) + "\u0001";
  });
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
      else if (line.indexOf("<h4>") === 0 || line.indexOf("\u0001CODE") >= 0 || line.indexOf("\u0001TABLE") >= 0) out += line;
      else out += "<p>" + line + "</p>";
    }
  }
  closeLists();
  s = out.replace(/\u0001CODE(\d+)\u0001/g, (m, i) => "<pre><code>" + codes[+i] + "</code></pre>");
  s = s.replace(/\u0001TABLE(\d+)\u0001/g, (m, i) => tables[+i] || "");
  return s;
}
let chatHistory = [];
let aiAbort = null, aiReqId = null;
let lastFailedText = null;
let _chatScrollT = null;
let aiContinueDepth = 0; /* continuaciones automaticas tras confirmar (tope anti-bucle) */
let aiInFlight = 0, aiUnread = false, aiConvUpdatedAt = "";
/* IA desactivada (Cuenta): el chat y sus disparadores desaparecen de la UI.
   _aiEnabled: null=sin conocer aun, true/false tras cargar /api/me (declarado arriba). */
function aiEnabledNow() { return _aiEnabled === true; }
function applyAiVisibility() {
  const on = _aiEnabled === true;
  document.querySelectorAll('[id="btnAIChatFloat"],[id="btnAIChat"],[id="aiTile"]').forEach((el) => {
    el.classList.toggle("hidden", !on);
  });
  if (!on) {
    const bd = document.getElementById("aiChatSheet");
    if (bd) bd.classList.add("hidden");
  }
}
function setAiEnabled(v) {
  _aiEnabled = !!v;
  applyAiVisibility();
}
async function loadAiEnabled() {
  try {
    const r = await api("/erp/api/me", {quiet: true});
    _aiEnabled = !!(r && r.ai_enabled);
  } catch (e) { _aiEnabled = false; }
  applyAiVisibility();
  return _aiEnabled;
}
window.ERP = window.ERP || {};
window.ERP.aiEnabled = aiEnabledNow;
window.ERP.setAiEnabled = setAiEnabled;
window.ERP.applyAiVisibility = applyAiVisibility;
function aiSheetOpen() { const bd = $("#aiChatSheet"); return !!(bd && !bd.classList.contains("hidden")); }
function refreshAiFabBadge() {
  const _stop = $("#btnChatStop"), _send = $("#btnChatSend");
  if (_stop) _stop.classList.toggle("hidden", aiInFlight === 0);
  if (_send) _send.classList.toggle("hidden", aiInFlight > 0);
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
  if (role === "assistant" && text) {
    const cp = document.createElement("button");
    cp.type = "button"; cp.className = "chat-copy"; cp.setAttribute("data-chat-copy", "1");
    cp.setAttribute("aria-label", "Copiar respuesta"); cp.title = "Copiar";
    cp.innerHTML = icon("copy");
    wrap.appendChild(cp);
  }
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
  if (_aiEnabled === false) return;
  text = (text || "").trim();
  if (!text) return;
  if (aiInFlight > 0) { toast("Espera la respuesta actual…"); return; }
  aiContinueDepth = 0;
  lastFailedText = null;
  addChatMsg("user", text);
  chatHistory.push({role: "user", content: text, ts: Date.now()});
  saveChat();
  const typing = addChatMsg("assistant typing", ""); aiInFlight++; refreshAiFabBadge(); typing.innerHTML = '<span class="typing-dots" aria-label="Escribiendo"><span></span><span></span><span></span></span>';
  const _ctl = new AbortController(); aiAbort = _ctl;
  const reqId = "req_" + Date.now() + "_" + Math.random().toString(36).slice(2, 8); aiReqId = reqId;
  chatScrollBottom();
  try {
    const r = await api("/erp/api/ai/chat", {method: "POST", body: {messages: chatHistory, context: {modulo: ((location.pathname.match(/\/modules\/([^\/]+)\//) || [])[1] || "inicio")}, req_id: reqId}, quiet: true, signal: _ctl.signal});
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
    if (e && e.name === "AbortError") {
      addChatMsg("system", "Generación detenida.");
    } else if (e.data && e.data.code === "ai_not_configured") {
      const div = addChatMsg("system", e.message);
      const b = document.createElement("button");
      b.type = "button"; b.className = "btn-primary btn-sm"; b.textContent = "Configurar IA";
      b.style.marginTop = "8px";
      b.addEventListener("click", () => { location.href = "/erp/?view=cuenta"; });
      div.appendChild(document.createElement("br"));
      div.appendChild(b);
    } else {
      lastFailedText = text;
      const div = addChatMsg("system", "Error: " + e.message);
      const b = document.createElement("button");
      b.type = "button"; b.className = "btn-ghost btn-sm"; b.textContent = "Reintentar"; b.setAttribute("data-ai-retry", "1"); b.style.marginTop = "8px";
      div.appendChild(document.createElement("br"));
      div.appendChild(b);
    }
  }
  aiAbort = null; aiReqId = null;
  aiInFlight = Math.max(0, aiInFlight - 1); if (!aiSheetOpen()) aiUnread = true; refreshAiFabBadge();
  chatScroll();
}
function openAIChat() {
  if (_aiEnabled === false) return;
  renderChatHistory(); openSheet("aiChatSheet");
  /* Restaurar scroll guardado (sobrevive recargas); si no hay, al final. */
  var _restoredScroll = false;
  try {
    const _box = $("#chatMessages");
    const _sv = parseInt(localStorage.getItem("erp-ai-scroll") || "0", 10);
    if (_box && _sv > 0) { _box.scrollTop = _sv; _restoredScroll = true; }
  } catch (e) { /* noop */ }
  if (!_restoredScroll) chatScrollBottom();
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
  try { localStorage.removeItem("erp-ai-chat"); localStorage.removeItem("erp-ai-chat-id"); localStorage.removeItem("erp-ai-draft"); localStorage.removeItem("erp-ai-scroll"); } catch (e) {}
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
  if (aiInFlight > 0) return;
  if (aiContinueDepth >= 5) return;
  aiContinueDepth++;
  const typing = addChatMsg("assistant typing", ""); aiInFlight++; refreshAiFabBadge(); typing.innerHTML = '<span class="typing-dots" aria-label="Escribiendo"><span></span><span></span><span></span></span>';
  const _ctl = new AbortController(); aiAbort = _ctl;
  const reqId = "req_" + Date.now() + "_" + Math.random().toString(36).slice(2, 8); aiReqId = reqId;
  chatScrollBottom();
  const sysMsg = {role: "user", content: "[Sistema: la acción \"" + label + "\" ya fue confirmada y ejecutada por el usuario. Si la petición original aún tenía acciones pendientes, hazlas ahora (las de escritura volverán a pedir confirmación). No repitas la acción ya ejecutada. Si ya terminaste todo, responde con un resumen breve.]"};
  try {
    const r = await api("/erp/api/ai/chat", {method: "POST", body: {messages: chatHistory.concat([sysMsg]), context: {modulo: ((location.pathname.match(/\/modules\/([^\/]+)\//) || [])[1] || "inicio")}, req_id: reqId}, quiet: true, signal: _ctl.signal});
    const _trow = typing.closest ? typing.closest(".chat-row") : null; typing.remove(); if (_trow) _trow.remove();
    if (r.reply) { addChatMsg("assistant", r.reply); chatHistory.push({role: "assistant", content: r.reply, ts: Date.now()}); }
    (r.pending_actions && r.pending_actions.length ? r.pending_actions : (r.pending_action ? [r.pending_action] : [])).forEach(renderChatPending);
    if (r.conversation_id) { chatConvId = r.conversation_id; try { localStorage.setItem("erp-ai-chat-id", chatConvId); } catch (e) {} }
    if (r.updated_at) { aiConvUpdatedAt = r.updated_at; if (aiSheetOpen()) { try { localStorage.setItem("erp-ai-seen-ts", aiConvUpdatedAt); } catch (e) {} } }
    saveChat();
  } catch (e) { const _trow = typing.closest ? typing.closest(".chat-row") : null; typing.remove(); if (_trow) _trow.remove(); }
  aiAbort = null; aiReqId = null;
  aiInFlight = Math.max(0, aiInFlight - 1); if (!aiSheetOpen()) aiUnread = true; refreshAiFabBadge();
}
function initAIChat() {
  ensureChatDom();
  if (!$("#chatMessages")) return;
  const _cm = $("#chatMessages");
  if (!_cm.getAttribute("role")) _cm.setAttribute("role", "log");
  if (!_cm.getAttribute("aria-live")) _cm.setAttribute("aria-live", "polite");
  _cm.addEventListener("scroll", () => {
    if (!aiSheetOpen()) return;
    clearTimeout(_chatScrollT);
    _chatScrollT = setTimeout(() => { try { localStorage.setItem("erp-ai-scroll", String(_cm.scrollTop || 0)); } catch (e) {} }, 150);
  });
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
    const copyBtn = e.target.closest("[data-chat-copy]");
    if (copyBtn) {
      const wrapEl = copyBtn.closest(".chat-bubble-wrap");
      const msgEl = wrapEl ? wrapEl.querySelector(".chat-msg") : null;
      const txt = msgEl ? msgEl.textContent : "";
      if (txt && navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(txt).then(() => toast("Copiado.")).catch(() => toast("No se pudo copiar.", true));
      }
      return;
    }
    const retryBtn = e.target.closest("[data-ai-retry]");
    if (retryBtn) {
      const t = lastFailedText;
      lastFailedText = null;
      const row = retryBtn.closest(".chat-row");
      if (row) row.remove();
      if (t) {
        if (chatHistory.length && chatHistory[chatHistory.length - 1].role === "user" && chatHistory[chatHistory.length - 1].content === t) chatHistory.pop();
        sendChat(t);
      }
      return;
    }
    const dismiss = e.target.closest("[data-ai-dismiss]");
    if (dismiss) { const card = dismiss.closest(".chat-pending"); if (card) card.remove(); }
  });
  const form = $("#chatForm");
  if (form) form.addEventListener("submit", (e) => {
    e.preventDefault();
    const v = $("#chatInput").value;
    $("#chatInput").value = "";
    try { localStorage.removeItem("erp-ai-draft"); } catch (e) {}
    const _after = $("#chatInput"); if (_after) _after.style.height = "auto";
    sendChat(v);
  });
  $$("[data-suggest]").forEach((b) => b.addEventListener("click", () => sendChat(b.dataset.suggest)));
  const suggPanel = $("#chatSuggests"), suggBtn = $("#btnSuggests");
  if (suggBtn && suggPanel) suggBtn.addEventListener("click", () => {
    const nowHidden = suggPanel.classList.toggle("hidden");
    suggBtn.setAttribute("aria-expanded", String(!nowHidden));
  });
  const _rawInput = $("#chatInput");
  if (_rawInput && _rawInput.tagName === "INPUT") {
    const ta = document.createElement("textarea");
    ta.id = _rawInput.id; ta.className = _rawInput.className; ta.rows = 1;
    ta.placeholder = _rawInput.placeholder || "Escribe tu mensaje…";
    ta.setAttribute("aria-label", _rawInput.getAttribute("aria-label") || "Mensaje para la IA");
    _rawInput.replaceWith(ta);
  }
  const chatInputEl = $("#chatInput");
  if (chatInputEl) {
    chatInputEl.addEventListener("input", () => {
      try { localStorage.setItem("erp-ai-draft", chatInputEl.value); } catch (e) {}
      chatInputEl.style.height = "auto";
      chatInputEl.style.height = Math.min(chatInputEl.scrollHeight, 120) + "px";
      if (chatInputEl.value && suggPanel && !suggPanel.classList.contains("hidden")) {
        suggPanel.classList.add("hidden");
        if (suggBtn) suggBtn.setAttribute("aria-expanded", "false");
      }
    });
    chatInputEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        const v = chatInputEl.value;
        chatInputEl.value = "";
        try { localStorage.removeItem("erp-ai-draft"); } catch (e) {}
        chatInputEl.style.height = "auto";
        sendChat(v);
      }
    });
    /* Restaurar el borrador guardado (sobrevive recargas y cambios de modulo). */
    try {
      const _draft = localStorage.getItem("erp-ai-draft");
      if (_draft && !chatInputEl.value) {
        chatInputEl.value = _draft;
        chatInputEl.style.height = "auto";
        chatInputEl.style.height = Math.min(chatInputEl.scrollHeight, 120) + "px";
      }
    } catch (e) { /* noop */ }
  }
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
  const open = () => { if (aiSheetOpen()) closeSheet("aiChatSheet"); else openAIChat(); };
  const fab = $("#btnAIChatFloat");
  if (fab) fab.addEventListener("click", open);
  const top = $("#btnAIChat");
  if (top) top.addEventListener("click", open);
  const sendBtn0 = $("#btnChatSend");
  if (sendBtn0 && !$("#btnChatStop")) {
    const stopBtn = document.createElement("button");
    stopBtn.type = "button"; stopBtn.id = "btnChatStop";
    stopBtn.className = "btn-danger chat-send chat-stop hidden";
    stopBtn.setAttribute("aria-label", "Detener generación"); stopBtn.title = "Detener";
    stopBtn.textContent = "■";
    sendBtn0.parentNode.insertBefore(stopBtn, sendBtn0);
    stopBtn.addEventListener("click", () => {
      if (aiAbort) aiAbort.abort();
      if (aiReqId) api("/erp/api/ai/stop", {method: "POST", body: {req_id: aiReqId}, quiet: true}).catch(() => {});
    });
  }
}
initAIChat();
loadAiEnabled();

/* ===== Design System: componentes interactivos compartidos =====
   API reutilizable por catalogo y modulos. Sin estado global salvo el
   popover abierto (unico a la vez). */
ERP.setBtnLoading = function (btn, loading, label) {
  if (!btn) return;
  if (loading) {
    btn._dsOrigHtml = btn.innerHTML;
    btn.disabled = true;
    btn.classList.add("btn-loading");
    btn.innerHTML = '<span class="btn-spin" aria-hidden="true"></span>' + esc(label || "Guardando…");
  } else {
    btn.disabled = false;
    btn.classList.remove("btn-loading");
    if (btn._dsOrigHtml !== undefined) btn.innerHTML = btn._dsOrigHtml;
  }
};
var _dsPopEl = null, _dsPopRecord = null, _dsPopAnchor = null;
function _dsPopOutside(e) {
  if (!_dsPopEl) return;
  if (_dsPopEl.contains(e.target) || (_dsPopAnchor && _dsPopAnchor.contains(e.target))) return;
  ERP.closePopover();
}
function _dsPopCleanup(record) {
  if (record && _dsPopRecord !== record) return;
  _dsPopEl = null; _dsPopRecord = null; _dsPopAnchor = null;
  document.removeEventListener("pointerdown", _dsPopOutside, true);
}
ERP.closePopover = function () {
  const rec = _dsPopRecord;
  if (rec && !rec.closed) _layerClose(rec, null);
  else if (_dsPopEl) _dsPopEl.remove();
  _dsPopCleanup(rec);
};
ERP.popover = function (anchor, html, opts) {
  opts = opts || {};
  if (_dsPopAnchor === anchor && _dsPopEl) { ERP.closePopover(); return null; }
  ERP.closePopover();
  const el = document.createElement("div");
  el.className = "popover";
  el.setAttribute("role", (opts && opts.role) || "dialog");
  el.setAttribute("tabindex", "-1");
  el.innerHTML = html;
  document.body.appendChild(el);
  const place = () => {
    if (!el.isConnected) return;
    const r = anchor.getBoundingClientRect();
    const h = el.offsetHeight, w = el.offsetWidth;
    let top = r.bottom + 6;
    if (top + h > window.innerHeight - 8) top = Math.max(8, r.top - h - 6);
    el.style.top = Math.max(8, Math.min(top, window.innerHeight - h - 8)) + "px";
    el.style.left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8)) + "px";
  };
  place();
  _dsPopEl = el; _dsPopAnchor = anchor;
  const record = _layerPush(el, el, {modal: false, removeOnClose: true, anchor: anchor,
    initialFocus: opts.initialFocus === false ? false : undefined,
    onClose: (v) => { _dsPopCleanup(record); if (opts.onClose) opts.onClose(v); }});
  _dsPopRecord = record;
  setTimeout(() => { if (_dsPopEl === el && !record.closed) document.addEventListener("pointerdown", _dsPopOutside, true); }, 0);
  window.addEventListener("resize", place, {once: true});
  return el;
};
ERP.menu = function (anchor, items, opts) {
  opts = opts || {};
  const html = items.map((it, i) =>
    '<button type="button" role="menuitem" class="menu-item' + (it.danger ? " danger" : "") + '" data-mi="' + i + '"' + (it.disabled ? " disabled" : "") + '>' + esc(it.label) + "</button>").join("");
  let cleaned = false;
  const resetAnchor = () => {
    if (cleaned) return;
    cleaned = true;
    if (anchor && anchor.setAttribute && anchor.getAttribute("aria-haspopup") === "menu") {
      anchor.setAttribute("aria-expanded", "false");
    }
  };
  const el = ERP.popover(anchor, html, {role: "menu", initialFocus: false, onClose: () => {
    resetAnchor();
    if (opts.onClose) opts.onClose();
  }});
  if (!el) { resetAnchor(); return null; }
  if (anchor && anchor.setAttribute && anchor.getAttribute("aria-haspopup") === "menu") {
    anchor.setAttribute("aria-expanded", "true");
  }
  const buttons = Array.from(el.querySelectorAll(".menu-item:not([disabled])"));
  buttons.forEach((b) => b.addEventListener("click", () => {
    const it = items[+b.dataset.mi];
    ERP.closePopover();
    if (it && it.onClick) it.onClick();
  }));
  el.addEventListener("keydown", (e) => {
    const i = buttons.indexOf(document.activeElement);
    if (!buttons.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const n = e.key === "ArrowDown" ? (i + 1) % buttons.length : (i <= 0 ? buttons.length - 1 : i - 1);
      buttons[n].focus();
    } else if (e.key === "Home") { e.preventDefault(); buttons[0].focus(); }
    else if (e.key === "End") { e.preventDefault(); buttons[buttons.length - 1].focus(); }
  });
  if (buttons[0]) buttons[0].focus();
  return el;
};
ERP.openDrawer = function (id, opts) {
  const bd = sheetEl(id);
  if (!bd) return;
  opts = opts || {};
  bd.classList.remove("hidden");
  const panel = bd.querySelector(".drawer") || bd;
  panel.setAttribute("tabindex", "-1");
  _layerPush(bd, panel, {modal: opts.modal === true || panel.getAttribute("aria-modal") === "true",
    outside: opts.outside, initialFocus: opts.initialFocus});
};
ERP.closeDrawer = function (id) {
  const bd = sheetEl(id);
  if (bd) ERP._layers.closeElement(bd);
};
document.addEventListener("click", (e) => {
  const c = e.target.closest ? e.target.closest("[data-drawer-close]") : null;
  if (c) {
    const bd = c.closest(".drawer-backdrop");
    if (bd) ERP._layers.closeElement(bd);
    return;
  }
  if (e.target.classList && e.target.classList.contains("drawer-backdrop")) {
    const r = _layerRecord(e.target);
    if (r && r === ERP._layers.top() && r.outside) _layerClose(r, null);
  }
});
ERP.commandPalette = function (items) {
  items = items || [];
  const bd = document.createElement("div");
  bd.className = "dialog-backdrop";
  bd.innerHTML = '<div class="dialog cmdk" role="dialog" aria-modal="true" aria-label="Buscador de acciones">'
    + '<input class="cmdk-input" type="search" placeholder="Buscar acción…" aria-label="Buscar acción" role="combobox" aria-autocomplete="list" aria-expanded="true">'
    + '<div class="cmdk-list" role="listbox"></div></div>';
  document.body.appendChild(bd);
  const input = bd.querySelector(".cmdk-input");
  const list = bd.querySelector(".cmdk-list");
  let filtered = items.slice();
  let sel = 0;
  const record = _layerPush(bd, bd.querySelector(".dialog"), {removeOnClose: true, initialFocus: input});
  function close() { _layerClose(record, null); }
  function render() {
    list.innerHTML = filtered.length
      ? filtered.map((it, i) => '<button type="button" role="option" aria-selected="' + (i === sel) + '" class="cmdk-item' + (i === sel ? " sel" : "") + '" data-ci="' + i + '">' + esc(it.label) + (it.sub ? '<span class="cmdk-sub">' + esc(it.sub) + "</span>" : "") + "</button>").join("")
      : '<p class="hint" style="padding:10px">Sin resultados.</p>';
    list.querySelectorAll(".cmdk-item").forEach((b) => b.addEventListener("click", () => choose(+b.dataset.ci)));
  }
  function choose(i) {
    const it = filtered[i];
    close();
    if (it && it.onSelect) it.onSelect();
  }
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); sel = Math.min(filtered.length - 1, sel + 1); render(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); sel = Math.max(0, sel - 1); render(); }
    else if (e.key === "Enter") { e.preventDefault(); choose(sel); }
  });
  input.addEventListener("input", () => {
    const q = input.value.trim().toLowerCase();
    filtered = q ? items.filter((it) => (it.label + " " + (it.sub || "")).toLowerCase().includes(q)) : items.slice();
    sel = 0;
    render();
  });
  bd.addEventListener("click", (e) => { if (e.target === bd && ERP._layers.top() === record) close(); });
  render();
  return { close: close };
};
ERP.bindRange = function (input, output, fmt) {
  if (!input) return function () {};
  const upd = () => {
    const v = parseFloat(input.value);
    const txt = fmt ? fmt(v) : String(v);
    if (output && output.nodeType === 1) output.textContent = txt;
    const mn = parseFloat(input.min || 0), mx = parseFloat(input.max || 100);
    if (mx > mn) input.style.setProperty("--fill", ((v - mn) / (mx - mn) * 100) + "%");
  };
  input.addEventListener("input", upd);
  upd();
  return function () { input.removeEventListener("input", upd); };
};
/* API publica estable; la implementacion ampliada (alpha/RGB/HSL/historial)
   vive en kit-ds.js y se carga inmediatamente despues de este archivo. */
ERP.colorPicker = function (el, opts) {
  if (!ERP.createColorPicker) throw new Error("Carga /erp/app/kit-ds.js despues de kit.js");
  return ERP.createColorPicker(el, opts);
};
