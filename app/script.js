"use strict";
/* Nucleo ERP: login, Home (apps descubiertas desde modules/) y Cuenta.
   Los modulos son paginas independientes en /modules/<id>/; aqui solo
   se enlazan. La sesion (cookie del nucleo) es la misma en todo el ERP. */
const $ = (s, r) => (r || document).querySelector(s);
const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));

let me = null, currency = "RD$", company = "";
let currentView = "inicio";
/* Borrados/desactivaciones dentro de su ventana de Deshacer: se ocultan. */
const pendingUsers = new Set(), pendingModules = new Set();

const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

/* Indicadores de carga: barra superior en cada llamada; overlay con
   spinner si tarda mas de 350 ms (mismo patron que la plantilla). */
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
      signal: opts.signal,
    });
    let data = null;
    try { data = await res.json(); } catch (e) { /* sin cuerpo */ }
    if (!res.ok) {
      const err = new Error((data && data.error) || ("Error " + res.status));
      err.status = res.status; err.data = data;
      if (res.status === 401 && me && path !== "/erp/api/me" && path !== "/erp/api/login" && path !== "/erp/api/setup") {
        toast("Tu sesión expiró. Vuelve a entrar.");
        setTimeout(() => location.reload(), 700);
      }
      throw err;
    }
    return data;
  } finally {
    loadingEnd(opts.quiet);
  }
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
  grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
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
/* Dialogos del kit: confirmDialog({title,message,danger,confirmText}) -> Promise<bool> */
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
/* Accion destructiva con Deshacer (kit global): confirmar -> optimista ->
   toast Deshacer 6 s -> recien ahi se ejecuta en el servidor. */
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
/* Dialogos del kit: promptDialog({title,label,password}) -> Promise<string|null> */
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
function promptDialog(opts) {
  opts = opts || {};
  return _dialog(
    "<h3>" + esc(opts.title || "Escribir") + "</h3>" +
    "<form><label>" + esc(opts.label || "Texto") +
    '<input data-dlg-input type="' + (opts.password ? "password" : "text") + '" value="' + esc(opts.value || "") + '" placeholder="' + esc(opts.placeholder || "") + '"></label>' +
    '<div class="dialog-actions">' +
    '<button type="button" class="btn-ghost" data-dlg="cancel">Cancelar</button>' +
    '<button type="submit" class="btn-primary">' + esc(opts.confirmText || "Guardar") + "</button></div></form>",
    (dlg, close) => {
      const input = dlg.querySelector("[data-dlg-input]");
      dlg.querySelector('[data-dlg="cancel"]').addEventListener("click", () => close(null));
      dlg.querySelector("form").addEventListener("submit", (e) => { e.preventDefault(); const v = input.value.trim(); close(v === "" ? null : v); });
      setTimeout(() => { try { input.select(); } catch (e) { input.focus(); } }, 60);
    });
}
function showErr(id, err) {
  const el = $("#" + id);
  if (!el) return;
  el.textContent = err ? err.message : "";
  el.classList.toggle("hidden", !err);
}

/* ================= AUTH ================= */
async function init() {
  const [sRes, meRes] = await Promise.allSettled([api("/erp/api/setup-needed"), api("/erp/api/me")]);
  const needed = sRes.status === "fulfilled" && sRes.value.needed;
  $("#setupForm").classList.toggle("hidden", !needed);
  $("#loginForm").classList.toggle("hidden", needed);
  if (meRes.status === "fulfilled" && meRes.value.user) return enterApp(meRes.value);
  $("#authView").classList.remove("hidden");
}
function prefetchModule(m) {
  if (!m) return;
  [m.url, m.icon].forEach((u) => { try { fetch(u, {credentials: "same-origin"}).catch(() => {}); } catch (e) {} });
}
function prefetchModulesIdle(mods) {
  const run = () => (mods || []).forEach(prefetchModule);
  if ("requestIdleCallback" in window) requestIdleCallback(run, {timeout: 1500});
  else setTimeout(run, 600);
}
let logoUrl = "";
function refreshLogoPreview() {
  const img = $("#logoPreview"), rm = $("#btnLogoRemove");
  if (logoUrl) {
    img.src = logoUrl + (logoUrl.includes("?") ? "&" : "?") + "t=" + Date.now();
    img.classList.remove("hidden");
    if (me && me.role === "admin") rm.classList.remove("hidden");
  } else {
    img.classList.add("hidden");
    rm.classList.add("hidden");
  }
  const isAdmin = me && me.role === "admin";
  $("#btnLogoPick").classList.toggle("hidden", !isAdmin);
}
function processLogo(file) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      try {
        const max = 512;
        const s = Math.min(1, max / Math.max(img.width || 1, img.height || 1));
        const c = document.createElement("canvas");
        c.width = Math.max(1, Math.round(img.width * s));
        c.height = Math.max(1, Math.round(img.height * s));
        c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
        URL.revokeObjectURL(url);
        resolve(c.toDataURL("image/jpeg", 0.85));
      } catch (e) { reject(e); }
    };
    img.onerror = reject;
    img.src = url;
  });
}
$("#btnLogoPick").addEventListener("click", () => $("#logoFile").click());
$("#logoFile").addEventListener("change", async (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (!f) return;
  showErr("logoErr", null);
  try {
    const data = await processLogo(f);
    const r = await api("/erp/api/company-logo", {method: "POST", body: {data}});
    logoUrl = r.logo_url || "/erp/api/company-logo";
    refreshLogoPreview();
    toast("Logo actualizado. Ya aparece en los PDF de los módulos.");
  } catch (err) { showErr("logoErr", err); }
});
$("#btnLogoRemove").addEventListener("click", async () => {
  if (!(await confirmDialog({title: "Quitar logo", message: "Los PDF y volantes dejarán de mostrar el logo de la empresa.", danger: true, confirmText: "Quitar"}))) return;
  try {
    await api("/erp/api/company-logo", {method: "DELETE"});
    logoUrl = "";
    refreshLogoPreview();
    toast("Logo eliminado.");
  } catch (err) { showErr("logoErr", err); }
});
function enterApp(r) {
  me = r.user; currency = r.currency || "RD$"; company = r.company || ""; logoUrl = r.logo_url || "";
  if (r.access_mode === "readonly") setTimeout(() => toast(r.access_message || "Tu empresa está en solo lectura por su suscripción.", true), 600);
  $("#authView").classList.add("hidden");
  $("#mainView").classList.remove("hidden");
  const inicial = (me.name || me.username || "?").trim().charAt(0).toUpperCase();
  $("#btnAvatar").textContent = inicial;
  const _ts = $("#tenantSwitch");
  const _mis = (me.memberships || []).filter((mm) => mm.active);
  _ts.innerHTML = _mis.map((mm) => '<option value="' + esc(mm.company_id) + '"' + (mm.company_id === me.company_id ? " selected" : "") + ">" + esc(mm.name || mm.company_id) + "</option>").join("");
  _ts.classList.toggle("hidden", _mis.length < 2);
  $("#profileCard").innerHTML = '<div class="profile-row"><div class="profile-avatar">' + esc(inicial) + "</div><div><div style='font-weight:800'>" + esc(me.name) + (me.is_super ? ' <span class="badge badge-paid">plataforma</span>' : "") + "</div><div class='user-meta'>" + esc(me.username) + " · " + (me.role === "admin" ? "Administrador" : "Miembro") + (company ? " · " + esc(company) : "") + "</div></div></div>";
  $("#companyInput").value = company; $("#currencyInput").value = currency;
  refreshLogoPreview();
  $("#superCard").classList.toggle("hidden", !me.is_super);
  loadUsers().catch(() => {});
  loadCompanies().catch(() => {});
  loadModulesAdmin().catch(() => {});
  loadAISettings().catch(() => {});
  renderChatHistory();
  const startView = new URLSearchParams(location.search).get("view") || "inicio";
  showView(startView === "cuenta" ? "cuenta" : "inicio");
  loadDashboard().catch((e) => toast(e.message, true));
  if (startView === "chat") setTimeout(openAIChat, 400);
}
$("#setupForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  showErr("setupErr", null);
  try {
    const r = await api("/erp/api/setup", {method: "POST", body: {
      name: $("#setupName").value.trim(), email: $("#setupUser").value.trim(), username: $("#setupUser").value.trim(),
      password: $("#setupPass").value, company: $("#setupCompany").value.trim()}});
    enterApp({user: r.user, currency: "RD$"});
  } catch (err) { showErr("setupErr", err); }
});
$("#loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  showErr("loginErr", null);
  try {
    await api("/erp/api/login", {method: "POST", body: {email: $("#loginUser").value.trim(), username: $("#loginUser").value.trim(), password: $("#loginPass").value}});
    enterApp(await api("/erp/api/me"));
  } catch (err) { showErr("loginErr", err); $("#loginPass").value = ""; }
});
$("#btnLogout").addEventListener("click", async () => {
  try { await api("/erp/api/logout", {method: "POST", body: {}}); } catch (e) {}
  location.reload();
});
$("#changePassForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  showErr("cpErr", null);
  if ($("#cpNew").value !== $("#cpConfirm").value) return showErr("cpErr", new Error("La nueva clave no coincide con la confirmación."));
  try {
    await api("/erp/api/change-password", {method: "POST", body: {current: $("#cpCurrent").value, password: $("#cpNew").value}});
    toast("Clave cambiada."); e.target.reset();
  } catch (err) { showErr("cpErr", err); }
});
$("#btnSaveSettings").addEventListener("click", async () => {
  try {
    await api("/erp/api/settings", {method: "POST", body: {company: $("#companyInput").value.trim(), currency: $("#currencyInput").value.trim() || "RD$"}});
    company = $("#companyInput").value.trim(); currency = $("#currencyInput").value.trim() || "RD$";
    toast("Datos guardados."); loadDashboard().catch(() => {});
  } catch (err) { toast(err.message, true); }
});

/* ================= NAVEGACION DEL NUCLEO ================= */
function showView(v) {
  currentView = v === "cuenta" ? "cuenta" : "inicio";
  const isHome = currentView === "inicio";
  $("#view-inicio").classList.toggle("hidden", !isHome);
  $("#view-cuenta").classList.toggle("hidden", currentView !== "cuenta");
  $("#btnHome").classList.toggle("hidden", isHome);
  $("#brandHome").classList.toggle("hidden", !isHome);
  $("#modTitle").classList.toggle("hidden", isHome);
  $("#modTitle").textContent = "Cuenta";
  $("#topTitle").textContent = "ERP";
  if (currentView === "cuenta") loadModulesAdmin().catch(() => {});
  window.scrollTo({top: 0});
}
$("#btnHome").addEventListener("click", () => { showView("inicio"); loadDashboard().catch(() => {}); });
$("#btnAvatar").addEventListener("click", () => showView("cuenta"));
$("#tenantSwitch").addEventListener("change", async (e) => {
  try { await api("/erp/api/switch-company", {method: "POST", body: {company_id: e.target.value}}); location.reload(); }
  catch (err) { toast(err.message, true); }
});
$("#btnRefresh").addEventListener("click", () => {
  if (currentView === "inicio") loadDashboard().catch((e) => toast(e.message, true));
  else { loadModulesAdmin().catch(() => {}); loadUsers().catch(() => {}); }
});

/* ================= HOME (apps descubiertas) ================= */
let homeModulesById = {};
let homeOrder = []; /* orden personalizado de iconos (persistido por usuario/empresa) */
let homeEditing = false;
function homeTileKey(el) { return el.dataset.module || el.dataset.homeKey || ""; }
function applyHomeOrder(items) {
  if (!homeOrder.length) return items;
  const pos = {}; homeOrder.forEach((id, i) => { pos[id] = i; });
  return items.slice().sort((x, y) => {
    const px = homeTileKey(x) in pos ? pos[homeTileKey(x)] : 9999;
    const py = homeTileKey(y) in pos ? pos[homeTileKey(y)] : 9999;
    return px - py;
  });
}
async function saveHomeOrder() {
  const order = $$("#appGrid .app-tile").map(homeTileKey).filter(Boolean);
  homeOrder = order;
  try {
    await api("/erp/api/home-order", {method: "POST", body: {order}, quiet: true});
    toast("Orden guardado.");
  } catch (e) { toast("No se pudo guardar el orden: " + e.message, true); }
}
function setHomeEditing(on) {
  homeEditing = on;
  const _sub = $("#dashSub");
  if (_sub) {
    if (on) { _sub._origTxt = _sub.textContent; _sub.textContent = "Modo organización: arrastra los iconos para reorganizarlos y pulsa Listo para guardar."; }
    else if (_sub._origTxt) _sub.textContent = _sub._origTxt;
  }
  const grid = $("#appGrid");
  if (grid) grid.classList.toggle("editing", on);
  const btn = $("#btnOrganizeHome");
  if (btn) { btn.textContent = on ? "Listo" : "Organizar"; btn.classList.toggle("btn-primary", on); btn.classList.toggle("btn-ghost", !on); }
  if (!on && window.ERP && ERP.closeShortcutMenu) ERP.closeShortcutMenu();
}
const _btnOrg = $("#btnOrganizeHome"); if (_btnOrg) _btnOrg.addEventListener("click", () => setHomeEditing(!homeEditing));
async function loadDashboard() {
  const d = await api("/erp/api/dashboard");
  company = d.company || company;
  homeModulesById = {};
  (d.modules || []).forEach((m) => { homeModulesById[m.id] = m; });
  $("#dashTitle").textContent = company || "Inicio";
  $("#dashSub").textContent = "Hola, " + esc((me && me.name) || "") + " — toca un icono para abrir el módulo. Manténlo presionado para atajos.";
  try { homeOrder = ((await api("/erp/api/home-order", {quiet: true})).order) || []; } catch (e) { homeOrder = []; }
  /* Tiles como <button>, no <a>: en iOS un enlace con long-press abre la
     previsualizacion nativa y pelea con nuestro menu de atajos. */
  const tiles = (d.modules || []).filter((m) => !pendingModules.has(m.id)).map((m) =>
    '<button type="button" class="app-tile" data-module="' + esc(m.id) + '" data-url="' + esc(m.url) + '" aria-label="' + esc(m.name) + '">' +
    '<span class="app-icon has-img"><img class="app-icon-img" src="' + esc(m.icon) + '" alt="" draggable="false" onerror="this.style.display=\'none\'">' +
    (m.badge > 0 ? '<span class="app-badge">' + (m.badge > 99 ? "99+" : m.badge) + "</span>" : "") + "</span>" +
    '<span class="app-name">' + esc(m.name) + "</span>" +
    (m.sub ? '<span class="app-sub">' + esc(m.sub) + "</span>" : "") +
    "</button>").join("");
  const cuenta = '<button type="button" class="app-tile" id="tileCuenta" data-home-key="__cuenta" aria-label="Cuenta">' +
    '<span class="app-icon has-img"><img class="app-icon-img" src="/erp/app/icon-512.png" alt="" draggable="false" onerror="this.style.display=\'none\'"></span>' +
    '<span class="app-name">Cuenta</span><span class="app-sub">Usuarios y ajustes</span></button>';
  $("#appGrid").innerHTML = tiles + cuenta || '<p class="hint" style="grid-column:1/-1">No hay módulos instalados todavía. Agrega una carpeta en <code>modules/</code> (ver <code>modules/_template</code>) y aparecerá aquí.</p>';
  const tc = $("#tileCuenta");
  if (tc) tc.addEventListener("click", () => { if (!homeEditing) showView("cuenta"); });
  const aiTile = document.createElement("button");
  aiTile.type = "button";
  aiTile.className = "app-tile";
  aiTile.setAttribute("aria-label", "Asistente IA");
  aiTile.dataset.homeKey = "__ai";
  aiTile.innerHTML = '<span class="app-icon" style="background:linear-gradient(145deg,#c084fc,#0f766e)">' + icon("sparkles") + '</span>' +
    '<span class="app-name">Asistente IA</span><span class="app-sub">Pregúntale al ERP</span>';
  aiTile.addEventListener("click", () => { if (!homeEditing) openAIChat(); });
  $("#appGrid").appendChild(aiTile);
  applyHomeOrder($$("#appGrid .app-tile")).forEach((el) => $("#appGrid").appendChild(el));
  if (homeEditing) { const g = $("#appGrid"); if (g) g.classList.add("editing"); }
  prefetchModulesIdle(d.modules || []);
}

/* ================= MENU DE ATAJOS (long-press en el Home) =================
   Cada modulo declara "shortcuts" en su module.json; el nucleo agrega
   "Desactivar modulo" (solo admin, con Deshacer). */
async function desactivarModulo(m) {
  await undoableDelete({
    title: "Desactivar módulo",
    message: "«" + m.name + "» dejará de aparecer en el Home y su API/página no responderán. Su carpeta y sus datos quedan intactos.",
    confirmText: "Desactivar", doneText: "Módulo desactivado.",
    optimistic: () => { pendingModules.add(m.id); loadModulesAdmin().catch(() => {}); loadDashboard().catch(() => {}); },
    restore: () => { pendingModules.delete(m.id); loadModulesAdmin().catch(() => {}); loadDashboard().catch(() => {}); },
    execute: async () => { await api("/erp/api/modules/" + m.id + "/toggle", {method: "POST", body: {enabled: false}}); },
    onDone: () => { pendingModules.delete(m.id); loadModulesAdmin().catch(() => {}); loadDashboard().catch(() => {}); },
  });
}
if (window.ERP && ERP.bindHomeMenu) ERP.bindHomeMenu($("#appGrid"), {
  resolve: (id) => homeModulesById[id],
  editing: () => homeEditing,
  prefetch: (m) => prefetchModule(m),
  menuFor: (m) => ({showDisable: !!(me && me.role === "admin"), onDisable: () => desactivarModulo(m)}),
  onTileClick: (tile) => { location.href = tile.dataset.url; },
});
let homeDrag = null;
$("#appGrid").addEventListener("pointerdown", (e) => {
  if (!homeEditing) return;
  const tile = e.target.closest(".app-tile");
  if (!tile) return;
  e.preventDefault();
  const r = tile.getBoundingClientRect();
  const slot = document.createElement("div");
  slot.className = "app-tile app-slot";
  slot.style.height = r.height + "px";
  slot.setAttribute("aria-hidden", "true");
  tile.parentNode.insertBefore(slot, tile.nextSibling);
  homeDrag = { tile, slot, pointerId: e.pointerId, baseL: r.left, baseT: r.top, x0: e.clientX, y0: e.clientY };
  tile.classList.add("drag-src");
  tile.style.position = "fixed";
  tile.style.left = r.left + "px"; tile.style.top = r.top + "px";
  tile.style.width = r.width + "px"; tile.style.zIndex = "60"; tile.style.pointerEvents = "none";
});
document.addEventListener("pointermove", (e) => {
  if (!homeDrag || e.pointerId !== homeDrag.pointerId) return;
  const {tile, slot, baseL, baseT} = homeDrag;
  tile.style.left = (baseL + e.clientX - homeDrag.x0) + "px";
  tile.style.top = (baseT + e.clientY - homeDrag.y0) + "px";
  const grid = $("#appGrid");
  if (!grid) return;
  const others = $$("#appGrid .app-tile").filter((el) => el !== tile && el !== slot);
  let before = null;
  for (const el of others) {
    const r = el.getBoundingClientRect();
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    if (e.clientY < cy - r.height / 2 || (Math.abs(e.clientY - cy) <= r.height / 2 && e.clientX < cx)) { before = el; break; }
  }
  if (before) grid.insertBefore(slot, before); else grid.appendChild(slot);
});
document.addEventListener("pointerup", (e) => {
  if (!homeDrag || e.pointerId !== homeDrag.pointerId) return;
  const {tile, slot} = homeDrag;
  slot.replaceWith(tile);
  tile.classList.remove("drag-src");
  tile.style.cssText = "";
  homeDrag = null;
  saveHomeOrder();
});
document.addEventListener("pointercancel", (e) => {
  if (!homeDrag || e.pointerId !== homeDrag.pointerId) return;
  const {tile, slot} = homeDrag;
  slot.replaceWith(tile);
  tile.classList.remove("drag-src");
  tile.style.cssText = "";
  homeDrag = null;
});
/* cierre por click fuera / Escape: lo registra ERP.bindHomeMenu (app/homemenu.js) */

/* ================= MODULOS INSTALADOS (admin) ================= */
async function loadModulesAdmin() {
  const r = await api("/erp/api/modules");
  const box = $("#moduleList");
  const isAdmin = me && me.role === "admin";
  const mods = r.modules.filter((x) => !pendingModules.has(x.id));
  box.innerHTML = mods.length ? mods.map((m) =>
    '<div class="user-row"><div class="user-main"><div class="user-name">' + esc(m.name) +
    ' <span class="badge badge-draft">v' + esc(m.version || "?") + "</span>" +
    (m.enabled ? '<span class="badge badge-paid">activo</span>' : '<span class="badge badge-draft">desactivado</span>') +
    (!m.loaded ? '<span class="badge badge-submitted">con error</span>' : "") +
    '</div><div class="user-meta"><code>modules/' + esc(m.id) + "</code> · " + esc(m.description || "") +
    (m.error ? "<br>Error al cargar: " + esc(m.error) : "") + "</div></div>" +
    (isAdmin ? '<button type="button" class="btn-mini" data-modtoggle="' + esc(m.id) + '">' + (m.enabled ? "Desactivar" : "Activar") + "</button>" : "") +
    "</div>").join("")
    : '<p class="hint">Sin módulos en <code>modules/</code>. Copia <code>modules/_template</code>, renómbrala y complétala: el núcleo la descubre al arrancar.</p>';
  box.querySelectorAll("[data-modtoggle]").forEach((b) => b.addEventListener("click", async () => {
    const m = mods.find((x) => x.id === b.dataset.modtoggle);
    if (!m.enabled) { // activar: inmediato, sin ventana
      try { await api("/erp/api/modules/" + m.id + "/toggle", {method: "POST", body: {enabled: true}}); loadModulesAdmin(); loadDashboard().catch(() => {}); toast("Módulo activado."); }
      catch (err) { toast(err.message, true); }
      return;
    }
    await desactivarModulo(m);
  }));
}

/* ================= EMPRESAS (solo super-admin de la plataforma) ================= */
let companiesById = {};
async function loadCompanies() {
  if (!me || !me.is_super) return;
  const r = await api("/erp/api/companies");
  $("#platformCard").classList.remove("hidden");
  companiesById = {};
  (r.companies || []).forEach((c) => { companiesById[c.id] = c; });
  const box = $("#companyList");
  box.innerHTML = (r.companies || []).length ? r.companies.map((c) =>
    '<div class="user-row"><div class="user-main"><div class="user-name">' + esc(c.name) +
    (c.active ? '<span class="badge badge-paid">activa</span>' : '<span class="badge badge-draft">desactivada</span>') +
    '</div><div class="user-meta"><code>' + esc(c.slug || c.id) + "</code> · " + (c.users || 0) + " usuario(s) · creada " + esc((c.created_at || "").slice(0, 10)) + "</div></div>" +
    '<button type="button" class="btn-mini" data-company-toggle="' + esc(c.id) + '">' + (c.active ? "Desactivar" : "Activar") + "</button>" +
    "</div>").join("")
    : '<p class="hint">Sin empresas todavía.</p>';
  box.querySelectorAll("[data-company-toggle]").forEach((b) => b.addEventListener("click", async () => {
    const c = companiesById[b.dataset.companyToggle];
    if (!c) return;
    try {
      await api("/erp/api/companies/" + c.id, {method: "PATCH", body: {active: !c.active}});
      toast(c.active ? "Empresa desactivada: sus usuarios ya no pueden entrar." : "Empresa activada.");
      loadCompanies(); loadUsers().catch(() => {});
    } catch (err) { toast(err.message, true); }
  }));
  const sel = $("#nuCompany");
  if (sel) {
    sel.innerHTML = (r.companies || []).map((c) => '<option value="' + esc(c.id) + '">' + esc(c.name) + "</option>").join("");
    $("#nuCompanyRow").classList.toggle("hidden", !(r.companies || []).length);
    if (me.company_id && companiesById[me.company_id]) sel.value = me.company_id;
  }
}
$("#createCompanyForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const r = await api("/erp/api/companies", {method: "POST", body: {name: $("#ncName").value.trim()}});
    e.target.reset();
    toast("Empresa creada: " + ((r.company && r.company.name) || ""));
    loadCompanies();
  } catch (err) { toast(err.message, true); }
});

/* ================= USUARIOS (solo admin los ve; acotados a su empresa) ================= */
async function loadUsers() {
  const r = await api("/erp/api/users");
  $("#usersCard").classList.remove("hidden");
  const box = $("#userList");
  const users = r.users.filter((x) => !pendingUsers.has(x.id));
  box.innerHTML = users.map((u) => {
    const self = u.id === me.id;
    return '<div class="user-row"><div class="user-main"><div class="user-name">' + esc(u.name) + (self ? ' <span class="badge badge-paid">tú</span>' : "") +
      '</div><div class="user-meta">' + esc(u.username) + " · " + (u.role === "admin" ? "Administrador" : "Miembro") + (me.is_super && companiesById[u.company_id] ? " · " + esc(companiesById[u.company_id].name) : "") + (u.active ? "" : " · desactivado") + "</div></div>" +
      (self ? "" : '<button type="button" class="btn-mini" data-user-role="' + u.id + '">' + (u.role === "admin" ? "Hacer miembro" : "Hacer admin") + "</button>") +
      (self ? "" : '<button type="button" class="btn-mini" data-user-active="' + u.id + '">' + (u.active ? "Desactivar" : "Activar") + "</button>") +
      (self ? "" : '<button type="button" class="btn-mini danger" data-user-pass="' + u.id + '">Clave</button>') +
      "</div>";
  }).join("");
  box.querySelectorAll("[data-user-role]").forEach((b) => b.addEventListener("click", async () => {
    const u = users.find((x) => x.id === b.dataset.userRole);
    await api("/erp/api/users/" + u.id, {method: "PATCH", body: {role: u.role === "admin" ? "member" : "admin"}});
    loadUsers();
  }));
  box.querySelectorAll("[data-user-active]").forEach((b) => b.addEventListener("click", async () => {
    const u = users.find((x) => x.id === b.dataset.userActive);
    if (!u.active) { // reactivar: inmediato, sin ventana
      try { await api("/erp/api/users/" + u.id, {method: "PATCH", body: {active: true}}); loadUsers(); toast("Usuario reactivado."); }
      catch (err) { toast(err.message, true); }
      return;
    }
    await undoableDelete({
      title: "Desactivar usuario",
      message: "«" + u.name + "» no podrá entrar al ERP. Puedes reactivarlo cuando quieras.",
      confirmText: "Desactivar", doneText: "Usuario desactivado.",
      optimistic: () => {
        pendingUsers.add(u.id);
        const row = b.closest(".user-row"); if (row) row.remove(); // fuera al instante
      },
      restore: () => { pendingUsers.delete(u.id); loadUsers(); },
      execute: async () => { await api("/erp/api/users/" + u.id, {method: "PATCH", body: {active: false}}); },
      onDone: () => { pendingUsers.delete(u.id); loadUsers(); },
    });
  }));
  box.querySelectorAll("[data-user-pass]").forEach((b) => b.addEventListener("click", async () => {
    const pw = await promptDialog({title: "Restablecer clave", label: "Nueva clave temporal (mínimo 8 caracteres)", password: true, confirmText: "Guardar clave"});
    if (!pw) return;
    try { await api("/erp/api/users/" + b.dataset.userPass + "/password", {method: "POST", body: {password: pw}}); toast("Clave restablecida."); }
    catch (err) { toast(err.message, true); }
  }));
}
$("#createUserForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const body = {name: $("#nuName").value.trim(), email: $("#nuUser").value.trim(), username: $("#nuUser").value.trim(), password: $("#nuPass").value, role: $("#nuRole").value};
    if (me.is_super && $("#nuCompany").value) body.company_id = $("#nuCompany").value;
    await api("/erp/api/users", {method: "POST", body});
    e.target.reset(); toast("Usuario creado."); loadUsers();
  } catch (err) { toast(err.message, true); }
});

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
setupSheetDrag();
document.addEventListener("click", (e) => { const b = e.target.closest("[data-sheet-close]"); if (b) { const bd = b.closest(".sheet-backdrop"); if (bd) { resetSheetTransform(bd); bd.classList.add("hidden"); } } });
document.addEventListener("click", (e) => { if (e.target.classList && e.target.classList.contains("sheet-backdrop")) e.target.classList.add("hidden"); });

/* ---------- palette de comandos (Ctrl/Cmd+K) ---------- */
function openCommandPalette() {
  if (!me) return;
  const localItems = [];
  Object.values(homeModulesById).forEach((m) => {
    if (pendingModules.has(m.id)) return;
    localItems.push({label: m.name, sub: "Módulo", go: () => { location.href = m.url; }});
    (m.shortcuts || []).forEach((s) => localItems.push({label: m.name + ": " + s.label, sub: "Atajo", go: () => { location.href = s.url; }}));
  });
  localItems.push({label: "Asistente IA", sub: "Núcleo", go: () => openAIChat()});
  localItems.push({label: "Cuenta", sub: "Núcleo", go: () => showView("cuenta")});
  _dialog(
    "<h3>Buscar</h3><label>Módulos, acciones, contenido o pregúntale a la IA<input data-pal-input placeholder='Escribe para buscar…' autocomplete='off'></label><div data-pal-list></div>",
    (dlg, close) => {
      const input = dlg.querySelector("[data-pal-input]");
      const list = dlg.querySelector("[data-pal-list]");
      let filtered = localItems, sel = 0, timer = null;
      const aiItem = (q) => ({label: "Preguntar a la IA: «" + q + "»", sub: "IA", go: () => { openAIChat(); sendChat(q); }});
      const runItem = (it) => { if (!it) return; close(null); it.go(); };
      const render = () => {
        sel = Math.max(0, Math.min(sel, filtered.length - 1));
        list.innerHTML = filtered.length ? filtered.map((it, i) =>
          '<button type="button" class="pal-item' + (i === sel ? " sel" : "") + '" data-pal="' + i + '">' + esc(it.label) + '<span class="pal-kind">' + esc(it.sub || it.kind || "") + "</span></button>").join("")
          : '<p class="hint">Sin resultados.</p>';
        list.querySelectorAll("[data-pal]").forEach((b) => b.addEventListener("click", () => runItem(filtered[+b.dataset.pal])));
      };
      input.addEventListener("input", () => {
        const q = input.value.trim();
        clearTimeout(timer);
        if (!q) { filtered = localItems; sel = 0; render(); return; }
        filtered = [aiItem(q), ...localItems.filter((it) => it.label.toLowerCase().includes(q.toLowerCase()))];
        sel = 0; render();
        timer = setTimeout(async () => {
          try {
            const r = await api("/erp/api/search?q=" + encodeURIComponent(q), {quiet: true});
            const serverItems = (r.items || []).map((it) => ({
              label: it.title, sub: it.kind === "Contenido" ? (it.subtitle || "Contenido") : it.kind,
              go: () => {
                if (it.action === "open-chat") openAIChat();
                else if (it.action === "view-cuenta") showView("cuenta");
                else if (it.url) location.href = it.url;
              },
            }));
            filtered = [aiItem(q), ...serverItems];
            sel = 0; render();
          } catch (e) { /* se queda el filtrado local */ }
        }, 220);
      });
      input.addEventListener("keydown", (e) => {
        if (e.key === "ArrowDown") { e.preventDefault(); sel = Math.min(filtered.length - 1, sel + 1); render(); }
        else if (e.key === "ArrowUp") { e.preventDefault(); sel = Math.max(0, sel - 1); render(); }
        else if (e.key === "Enter") { e.preventDefault(); runItem(filtered[sel]); }
      });
      render();
      setTimeout(() => { try { input.focus(); } catch (e) {} }, 60);
    });
}
$("#btnPalette").addEventListener("click", openCommandPalette);
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openCommandPalette(); }
});

/* ---------- sin conexion ---------- */
function updateOfflineBar() {
  const bar = $("#offlineBar");
  if (bar) bar.classList.toggle("hidden", navigator.onLine !== false);
}
window.addEventListener("online", updateOfflineBar);
window.addEventListener("offline", updateOfflineBar);
updateOfflineBar();

/* ---------- instalar PWA (cuando el navegador lo ofrece) ---------- */
let deferredInstall = null;
window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  deferredInstall = e;
  $("#btnInstall").classList.remove("hidden");
});
$("#btnInstall").addEventListener("click", async () => {
  if (!deferredInstall) return;
  deferredInstall.prompt();
  try { await deferredInstall.userChoice; } catch (e) {}
  deferredInstall = null;
  $("#btnInstall").classList.add("hidden");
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
let aiAbort = null, aiReqId = null;
let aiContinueDepth = 0; /* continuaciones automaticas tras confirmar (tope anti-bucle) */
let aiInFlight = 0, aiUnread = false, aiConvUpdatedAt = "";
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
  const _ctl = new AbortController(); aiAbort = _ctl;
  const reqId = "req_" + Date.now() + "_" + Math.random().toString(36).slice(2, 8); aiReqId = reqId;
  chatScrollBottom();
  try {
    const r = await api("/erp/api/ai/chat", {method: "POST", body: {messages: chatHistory, req_id: reqId}, quiet: true, signal: _ctl.signal});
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
      addChatMsg("system", "Error: " + e.message);
    }
  }
  aiAbort = null; aiReqId = null;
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
  const _ctl = new AbortController(); aiAbort = _ctl;
  const reqId = "req_" + Date.now() + "_" + Math.random().toString(36).slice(2, 8); aiReqId = reqId;
  chatScrollBottom();
  const sysMsg = {role: "user", content: "[Sistema: la acción \"" + label + "\" ya fue confirmada y ejecutada por el usuario. Si la petición original aún tenía acciones pendientes, hazlas ahora (las de escritura volverán a pedir confirmación). No repitas la acción ya ejecutada. Si ya terminaste todo, responde con un resumen breve.]"};
  try {
    const r = await api("/erp/api/ai/chat", {method: "POST", body: {messages: chatHistory.concat([sysMsg]), req_id: reqId}, quiet: true, signal: _ctl.signal});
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

/* ---------- configuracion IA (Cuenta, solo admin guarda) ---------- */
let aiProvidersInfo = {};
function aiProviderChanged() {
  const pid = $("#aiProvider").value;
  const info = aiProvidersInfo[pid] || {};
  $("#aiModels").innerHTML = (info.models || []).map((m) => '<option value="' + esc(m) + '">').join("");
  $("#aiKey").placeholder = info.key_required === false ? "Opcional en este proveedor (Ollama local)" : "Déjala vacía para conservar la actual";
  if (!$("#aiModel").value && info.models && info.models[0]) $("#aiModel").value = info.models[0];
}
async function loadAISettings() {
  try {
    const r = await api("/erp/api/ai/settings");
    aiProvidersInfo = r.providers || {};
    $("#aiCard").classList.toggle("hidden", !(me && me.role === "admin"));
    $("#aiProvider").value = r.provider || "openai";
    $("#aiModel").value = r.model || "";
    $("#aiEnabled").checked = !!r.enabled;
    $("#aiKey").value = "";
    $("#aiKeyStatus").textContent = r.env_key ? "La API key viene de la variable de entorno ERP_AI_API_KEY (esta pantalla no la reemplaza)." :
      (r.key_masked ? "Key guardada: " + r.key_masked + " (déjala vacía para conservarla)" : "Sin API key guardada para este proveedor.");
    $("#aiStatus").textContent = r.configured ? "✓ Asistente activo con " + (aiProvidersInfo[r.provider] || {}).label + " · " + r.model :
      "Todavía no está listo: activa el interruptor y guarda proveedor, modelo y API key.";
    aiProviderChanged();
  } catch (e) { /* sin sesion admin en esta vista */ }
}
$("#aiProvider").addEventListener("change", aiProviderChanged);
$("#btnSaveAI").addEventListener("click", async () => {
  showErr("aiErr", null);
  const body = {provider: $("#aiProvider").value, model: $("#aiModel").value.trim(), enabled: $("#aiEnabled").checked};
  const key = $("#aiKey").value.trim();
  if (key) body.api_key = key;
  try {
    await api("/erp/api/ai/settings", {method: "POST", body});
    toast("Configuración de IA guardada.");
    loadAISettings();
  } catch (e) { showErr("aiErr", e); }
});
$("#btnTestAI").addEventListener("click", async () => {
  showErr("aiErr", null);
  const body = {provider: $("#aiProvider").value, model: $("#aiModel").value.trim()};
  const key = $("#aiKey").value.trim();
  if (key) body.api_key = key;
  try {
    const r = await api("/erp/api/ai/test", {method: "POST", body});
    toast("Conexión OK ✓ " + (r.reply ? "· " + r.reply : ""));
  } catch (e) { showErr("aiErr", e); }
});

init().catch((e) => { $("#authView").classList.remove("hidden"); console.error(e); });
if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "localhost" || location.hostname === "127.0.0.1")) {
  navigator.serviceWorker.register("/erp/sw.js").catch(() => {});
}
