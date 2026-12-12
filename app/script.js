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
      headers: opts.body !== undefined ? {"Content-Type": "application/json"} : undefined,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      credentials: "same-origin",
    });
    let data = null;
    try { data = await res.json(); } catch (e) { /* sin cuerpo */ }
    if (!res.ok) {
      const err = new Error((data && data.error) || ("Error " + res.status));
      err.status = res.status; err.data = data;
      if (res.status === 401 && me && path !== "/api/me" && path !== "/api/login" && path !== "/api/setup") {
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
  const [sRes, meRes] = await Promise.allSettled([api("/api/setup-needed"), api("/api/me")]);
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
    const r = await api("/api/company-logo", {method: "POST", body: {data}});
    logoUrl = r.logo_url || "/api/company-logo";
    refreshLogoPreview();
    toast("Logo actualizado. Ya aparece en los PDF de los módulos.");
  } catch (err) { showErr("logoErr", err); }
});
$("#btnLogoRemove").addEventListener("click", async () => {
  if (!(await confirmDialog({title: "Quitar logo", message: "Los PDF y volantes dejarán de mostrar el logo de la empresa.", danger: true, confirmText: "Quitar"}))) return;
  try {
    await api("/api/company-logo", {method: "DELETE"});
    logoUrl = "";
    refreshLogoPreview();
    toast("Logo eliminado.");
  } catch (err) { showErr("logoErr", err); }
});
function enterApp(r) {
  me = r.user; currency = r.currency || "RD$"; company = r.company || ""; logoUrl = r.logo_url || "";
  $("#authView").classList.add("hidden");
  $("#mainView").classList.remove("hidden");
  const inicial = (me.name || me.username || "?").trim().charAt(0).toUpperCase();
  $("#btnAvatar").textContent = inicial;
  $("#profileCard").innerHTML = '<div class="profile-row"><div class="profile-avatar">' + esc(inicial) + "</div><div><div style='font-weight:800'>" + esc(me.name) + "</div><div class='user-meta'>@" + esc(me.username) + " · " + (me.role === "admin" ? "Administrador" : "Miembro") + "</div></div></div>";
  $("#companyInput").value = company; $("#currencyInput").value = currency;
  refreshLogoPreview();
  loadUsers().catch(() => {});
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
    const r = await api("/api/setup", {method: "POST", body: {
      name: $("#setupName").value.trim(), username: $("#setupUser").value.trim(),
      password: $("#setupPass").value, company: $("#setupCompany").value.trim()}});
    enterApp({user: r.user, currency: "RD$"});
  } catch (err) { showErr("setupErr", err); }
});
$("#loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  showErr("loginErr", null);
  try {
    await api("/api/login", {method: "POST", body: {username: $("#loginUser").value.trim(), password: $("#loginPass").value}});
    enterApp(await api("/api/me"));
  } catch (err) { showErr("loginErr", err); $("#loginPass").value = ""; }
});
$("#btnLogout").addEventListener("click", async () => {
  try { await api("/api/logout", {method: "POST", body: {}}); } catch (e) {}
  location.reload();
});
$("#changePassForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  showErr("cpErr", null);
  if ($("#cpNew").value !== $("#cpConfirm").value) return showErr("cpErr", new Error("La nueva clave no coincide con la confirmación."));
  try {
    await api("/api/change-password", {method: "POST", body: {current: $("#cpCurrent").value, password: $("#cpNew").value}});
    toast("Clave cambiada."); e.target.reset();
  } catch (err) { showErr("cpErr", err); }
});
$("#btnSaveSettings").addEventListener("click", async () => {
  try {
    await api("/api/settings", {method: "POST", body: {company: $("#companyInput").value.trim(), currency: $("#currencyInput").value.trim() || "RD$"}});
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
$("#btnRefresh").addEventListener("click", () => {
  if (currentView === "inicio") loadDashboard().catch((e) => toast(e.message, true));
  else { loadModulesAdmin().catch(() => {}); loadUsers().catch(() => {}); }
});

/* ================= HOME (apps descubiertas) ================= */
let homeModulesById = {};
async function loadDashboard() {
  const d = await api("/api/dashboard");
  company = d.company || company;
  homeModulesById = {};
  (d.modules || []).forEach((m) => { homeModulesById[m.id] = m; });
  $("#dashTitle").textContent = company || "Inicio";
  $("#dashSub").textContent = "Hola, " + esc((me && me.name) || "") + " — toca un icono para abrir el módulo. Manténlo presionado para atajos.";
  /* Tiles como <button>, no <a>: en iOS un enlace con long-press abre la
     previsualizacion nativa y pelea con nuestro menu de atajos. */
  const tiles = (d.modules || []).filter((m) => !pendingModules.has(m.id)).map((m) =>
    '<button type="button" class="app-tile" data-module="' + esc(m.id) + '" data-url="' + esc(m.url) + '" aria-label="' + esc(m.name) + '">' +
    '<span class="app-icon has-img"><img class="app-icon-img" src="' + esc(m.icon) + '" alt="" draggable="false" onerror="this.style.display=\'none\'">' +
    (m.badge > 0 ? '<span class="app-badge">' + (m.badge > 99 ? "99+" : m.badge) + "</span>" : "") + "</span>" +
    '<span class="app-name">' + esc(m.name) + "</span>" +
    (m.sub ? '<span class="app-sub">' + esc(m.sub) + "</span>" : "") +
    "</button>").join("");
  const cuenta = '<button type="button" class="app-tile" id="tileCuenta" aria-label="Cuenta">' +
    '<span class="app-icon has-img"><img class="app-icon-img" src="/app/icon-512.png" alt="" draggable="false" onerror="this.style.display=\'none\'"></span>' +
    '<span class="app-name">Cuenta</span><span class="app-sub">Usuarios y ajustes</span></button>';
  $("#appGrid").innerHTML = tiles + cuenta || '<p class="hint" style="grid-column:1/-1">No hay módulos instalados todavía. Agrega una carpeta en <code>modules/</code> (ver <code>modules/_template</code>) y aparecerá aquí.</p>';
  const tc = $("#tileCuenta");
  if (tc) tc.addEventListener("click", () => showView("cuenta"));
  const aiTile = document.createElement("button");
  aiTile.type = "button";
  aiTile.className = "app-tile";
  aiTile.setAttribute("aria-label", "Asistente IA");
  aiTile.innerHTML = '<span class="app-icon" style="background:linear-gradient(145deg,#c084fc,#0f766e)">🤖</span>' +
    '<span class="app-name">Asistente IA</span><span class="app-sub">Pregúntale al ERP</span>';
  aiTile.addEventListener("click", () => openAIChat());
  $("#appGrid").appendChild(aiTile);
  prefetchModulesIdle(d.modules || []);
}

/* ================= MENU DE ATAJOS (long-press en el Home) =================
   Cada modulo declara "shortcuts" en su module.json; el nucleo agrega
   "Desactivar modulo" (solo admin, con Deshacer). */
function closeShortcutMenu() {
  const menu = $("#shortcutMenu");
  if (menu) { menu.classList.add("hidden"); menu.innerHTML = ""; }
  $$("#appGrid .longpressing").forEach((el) => el.classList.remove("longpressing"));
}
function showShortcutMenu(moduleId, x, y) {
  const m = homeModulesById[moduleId];
  const menu = $("#shortcutMenu");
  if (!m || !menu) return;
  const items = (m.shortcuts || []).map((s) =>
    '<a class="sc-item" href="' + esc(s.url) + '" role="menuitem"><span class="sc-ico">' + esc(s.icon || "•") + "</span><span>" + esc(s.label) + "</span></a>").join("");
  const admin = me && me.role === "admin";
  menu.innerHTML =
    '<div class="sc-head"><img src="' + esc(m.icon) + '" alt=""><span>' + esc(m.name) + "</span></div>" + items +
    (admin ? '<div class="sc-divider"></div><button type="button" class="sc-item danger" data-sc-disable="' + esc(m.id) + '" role="menuitem"><span class="sc-ico">⏻</span><span>Desactivar módulo</span></button>' : "");
  menu.classList.remove("hidden");
  const w = menu.offsetWidth || 260, hgt = menu.offsetHeight || 160;
  let left = Math.max(8, Math.min(x, window.innerWidth - w - 8));
  let top = y + 8;
  if (top + hgt > window.innerHeight - 8) top = Math.max(8, y - hgt - 8);
  menu.style.left = left + "px";
  menu.style.top = top + "px";
  const dis = menu.querySelector("[data-sc-disable]");
  if (dis) dis.addEventListener("click", () => { closeShortcutMenu(); desactivarModulo(m); });
}
async function desactivarModulo(m) {
  await undoableDelete({
    title: "Desactivar módulo",
    message: "«" + m.name + "» dejará de aparecer en el Home y su API/página no responderán. Su carpeta y sus datos quedan intactos.",
    confirmText: "Desactivar", doneText: "Módulo desactivado.",
    optimistic: () => { pendingModules.add(m.id); loadModulesAdmin().catch(() => {}); loadDashboard().catch(() => {}); },
    restore: () => { pendingModules.delete(m.id); loadModulesAdmin().catch(() => {}); loadDashboard().catch(() => {}); },
    execute: async () => { await api("/api/modules/" + m.id + "/toggle", {method: "POST", body: {enabled: false}}); },
    onDone: () => { pendingModules.delete(m.id); loadModulesAdmin().catch(() => {}); loadDashboard().catch(() => {}); },
  });
}
let lpTimer = null, lpFired = false, lpTile = null, lpStartX = 0, lpStartY = 0;
function clearLongPress() {
  if (lpTimer) { clearTimeout(lpTimer); lpTimer = null; }
  if (lpTile) lpTile.classList.remove("longpressing");
}
$("#appGrid").addEventListener("pointerdown", (e) => {
  const tile = e.target.closest("[data-module]");
  if (!tile) return;
  prefetchModule(homeModulesById[tile.dataset.module]); // calienta pagina+icono antes del click
  lpFired = false; lpTile = tile; lpStartX = e.clientX; lpStartY = e.clientY;
  tile.classList.add("longpressing");
  lpTimer = setTimeout(() => {
    lpTimer = null; lpFired = true;
    tile.classList.remove("longpressing");
    try { if (navigator.vibrate) navigator.vibrate(10); } catch (err) { /* noop */ }
    const r = tile.getBoundingClientRect();
    showShortcutMenu(tile.dataset.module, r.left, r.bottom);
  }, 480);
});
$("#appGrid").addEventListener("pointermove", (e) => {
  if (!lpTimer) return;
  if (Math.hypot(e.clientX - lpStartX, e.clientY - lpStartY) > 12) clearLongPress();
});
$("#appGrid").addEventListener("pointerup", clearLongPress);
$("#appGrid").addEventListener("pointercancel", clearLongPress);
$("#appGrid").addEventListener("pointerleave", clearLongPress);
$("#appGrid").addEventListener("click", (e) => {
  if (lpFired) { e.preventDefault(); e.stopPropagation(); } // no resetea: lo consume el bubble
}, true);
$("#appGrid").addEventListener("click", (e) => {
  if (lpFired) { lpFired = false; return; } // fue long-press: no navegar
  const tile = e.target.closest("[data-module]");
  if (tile) location.href = tile.dataset.url;
});
$("#appGrid").addEventListener("contextmenu", (e) => {
  const tile = e.target.closest("[data-module]");
  if (!tile) return;
  e.preventDefault();
  clearLongPress();
  showShortcutMenu(tile.dataset.module, e.clientX || tile.getBoundingClientRect().left, e.clientY || tile.getBoundingClientRect().bottom);
});
document.addEventListener("pointerdown", (e) => {
  const menu = $("#shortcutMenu");
  if (menu && !menu.classList.contains("hidden") && !menu.contains(e.target) && !e.target.closest("[data-module]")) closeShortcutMenu();
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeShortcutMenu(); });

/* ================= MODULOS INSTALADOS (admin) ================= */
async function loadModulesAdmin() {
  const r = await api("/api/modules");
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
      try { await api("/api/modules/" + m.id + "/toggle", {method: "POST", body: {enabled: true}}); loadModulesAdmin(); loadDashboard().catch(() => {}); toast("Módulo activado."); }
      catch (err) { toast(err.message, true); }
      return;
    }
    await desactivarModulo(m);
  }));
}

/* ================= USUARIOS (solo admin los ve) ================= */
async function loadUsers() {
  const r = await api("/api/users");
  $("#usersCard").classList.remove("hidden");
  const box = $("#userList");
  const users = r.users.filter((x) => !pendingUsers.has(x.id));
  box.innerHTML = users.map((u) => {
    const self = u.id === me.id;
    return '<div class="user-row"><div class="user-main"><div class="user-name">' + esc(u.name) + (self ? ' <span class="badge badge-paid">tú</span>' : "") +
      '</div><div class="user-meta">@' + esc(u.username) + " · " + (u.role === "admin" ? "Administrador" : "Miembro") + (u.active ? "" : " · desactivado") + "</div></div>" +
      (self ? "" : '<button type="button" class="btn-mini" data-user-role="' + u.id + '">' + (u.role === "admin" ? "Hacer miembro" : "Hacer admin") + "</button>") +
      (self ? "" : '<button type="button" class="btn-mini" data-user-active="' + u.id + '">' + (u.active ? "Desactivar" : "Activar") + "</button>") +
      (self ? "" : '<button type="button" class="btn-mini danger" data-user-pass="' + u.id + '">Clave</button>') +
      "</div>";
  }).join("");
  box.querySelectorAll("[data-user-role]").forEach((b) => b.addEventListener("click", async () => {
    const u = users.find((x) => x.id === b.dataset.userRole);
    await api("/api/users/" + u.id, {method: "PATCH", body: {role: u.role === "admin" ? "member" : "admin"}});
    loadUsers();
  }));
  box.querySelectorAll("[data-user-active]").forEach((b) => b.addEventListener("click", async () => {
    const u = users.find((x) => x.id === b.dataset.userActive);
    if (!u.active) { // reactivar: inmediato, sin ventana
      try { await api("/api/users/" + u.id, {method: "PATCH", body: {active: true}}); loadUsers(); toast("Usuario reactivado."); }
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
      execute: async () => { await api("/api/users/" + u.id, {method: "PATCH", body: {active: false}}); },
      onDone: () => { pendingUsers.delete(u.id); loadUsers(); },
    });
  }));
  box.querySelectorAll("[data-user-pass]").forEach((b) => b.addEventListener("click", async () => {
    const pw = await promptDialog({title: "Restablecer clave", label: "Nueva clave temporal (mínimo 8 caracteres)", password: true, confirmText: "Guardar clave"});
    if (!pw) return;
    try { await api("/api/users/" + b.dataset.userPass + "/password", {method: "POST", body: {password: pw}}); toast("Clave restablecida."); }
    catch (err) { toast(err.message, true); }
  }));
}
$("#createUserForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/users", {method: "POST", body: {name: $("#nuName").value.trim(), username: $("#nuUser").value.trim(), password: $("#nuPass").value, role: $("#nuRole").value}});
    e.target.reset(); toast("Usuario creado."); loadUsers();
  } catch (err) { toast(err.message, true); }
});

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
setupSheetDrag();
document.addEventListener("click", (e) => { if (e.target.classList && e.target.classList.contains("sheet-backdrop")) e.target.classList.add("hidden"); });

/* ---------- palette de comandos (Ctrl/Cmd+K) ---------- */
function openCommandPalette() {
  if (!me) return;
  const items = [];
  Object.values(homeModulesById).forEach((m) => {
    if (pendingModules.has(m.id)) return;
    items.push({label: m.name, kind: "Módulo", go: () => { location.href = m.url; }});
    (m.shortcuts || []).forEach((s) => items.push({label: m.name + ": " + s.label, kind: "Atajo", go: () => { location.href = s.url; }}));
  });
  items.push({label: "Asistente IA", kind: "Núcleo", go: () => openAIChat()});
  items.push({label: "Cuenta", kind: "Núcleo", go: () => showView("cuenta")});
  _dialog(
    "<h3>Ir a…</h3><label>Buscar módulo o acción<input data-pal-input placeholder='Escribe para filtrar…' autocomplete='off'></label><div data-pal-list></div>",
    (dlg, close) => {
      const input = dlg.querySelector("[data-pal-input]");
      const list = dlg.querySelector("[data-pal-list]");
      let filtered = items;
      const render = () => {
        list.innerHTML = filtered.length ? filtered.map((it, i) =>
          '<button type="button" class="pal-item' + (i === 0 ? " sel" : "") + '" data-pal="' + i + '">' + esc(it.label) + '<span class="pal-kind">' + esc(it.kind) + "</span></button>").join("")
          : '<p class="hint">Sin resultados.</p>';
        list.querySelectorAll("[data-pal]").forEach((b) => b.addEventListener("click", () => { const it = filtered[+b.dataset.pal]; close(null); if (it) it.go(); }));
      };
      input.addEventListener("input", () => {
        const f = input.value.trim().toLowerCase();
        filtered = items.filter((it) => it.label.toLowerCase().includes(f));
        render();
      });
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && filtered[0]) { const it = filtered[0]; close(null); it.go(); }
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
try {
  const saved = JSON.parse(localStorage.getItem("erp-ai-chat") || "[]");
  if (Array.isArray(saved)) chatHistory = saved.filter((m) => m && (m.role === "user" || m.role === "assistant") && m.content).slice(-40);
} catch (e) { chatHistory = []; }
function saveChat() {
  try { localStorage.setItem("erp-ai-chat", JSON.stringify(chatHistory.slice(-40))); } catch (e) {}
  clearTimeout(saveChat._t);
  saveChat._t = setTimeout(() => { try { api("/api/ai/history", {method: "POST", body: {messages: chatHistory.slice(-40)}, quiet: true}).catch(() => {}); } catch (e) {} }, 800);
}
async function loadChatHistory() {
  try {
    const r = await api("/api/ai/history", {quiet: true});
    if (r.messages && r.messages.length) {
      chatHistory = r.messages.filter((m) => m && (m.role === "user" || m.role === "assistant") && m.content).slice(-40);
      try { localStorage.setItem("erp-ai-chat", JSON.stringify(chatHistory)); } catch (e) {}
    } else if (chatHistory.length) {
      saveChat();
    }
  } catch (e) {}
  renderChatHistory();
}
function chatScroll() { const b = $("#chatMessages"); if (b) b.scrollTop = b.scrollHeight; }
function addChatMsg(role, text, ts) {
  const box = $("#chatMessages");
  const isUser = role === "user";
  const row = document.createElement("div");
  row.className = "chat-row " + (isUser ? "user" : role === "system" ? "system" : "assistant");
  if (!isUser && role !== "system") {
    const av = document.createElement("div");
    av.className = "chat-avatar";
    av.textContent = "🤖";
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
function renderChatPending(pa) {
  const box = $("#chatMessages");
  const div = document.createElement("div");
  div.className = "chat-pending";
  div.innerHTML = "<strong>⚠️ Confirmar: " + esc(pa.label) + "</strong><pre>" + esc(JSON.stringify(pa.args || {}, null, 2)) + "</pre>" +
    '<div style="display:flex;gap:10px;justify-content:flex-end"><button type="button" class="btn-ghost btn-sm" data-ai-cancel="' + esc(pa.token) + '">Cancelar</button>' +
    '<button type="button" class="btn-primary btn-sm" data-ai-confirm="' + esc(pa.token) + '">Ejecutar</button></div>';
  box.appendChild(div);
  chatScroll();
  return div;
}
function renderChatHistory() {
  const box = $("#chatMessages");
  if (!box) return;
  box.innerHTML = "";
  if (!chatHistory.length) {
    box.innerHTML = '<div class="empty" style="align-self:stretch"><p>🤖 Hola, soy el asistente del ERP.</p><p>Puedo consultar tus módulos y, con tu confirmación, crear gastos o empleados, activar módulos y más.</p></div>';
    return;
  }
  chatHistory.forEach((m) => addChatMsg(m.role, m.content, m.ts));
}
async function sendChat(text) {
  text = (text || "").trim();
  if (!text) return;
  addChatMsg("user", text);
  chatHistory.push({role: "user", content: text, ts: Date.now()});
  saveChat();
  const typing = addChatMsg("assistant typing", ""); typing.innerHTML = '<span class="typing-dots" aria-label="Escribiendo"><span></span><span></span><span></span></span>';
  try {
    const r = await api("/api/ai/chat", {method: "POST", body: {messages: chatHistory}, quiet: true});
    typing.remove();
    if (r.reply) {
      addChatMsg("assistant", r.reply);
      chatHistory.push({role: "assistant", content: r.reply, ts: Date.now()});
    }
    if (r.pending_action) renderChatPending(r.pending_action);
    saveChat();
  } catch (e) {
    typing.remove();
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
  chatScroll();
}
function openAIChat() { renderChatHistory(); openSheet("aiChatSheet"); }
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
        const r = await api("/api/ai/confirm", {method: "POST", body: {token: confirmBtn.dataset.aiConfirm}, quiet: true});
        const summary = JSON.stringify(r.result).slice(0, 400);
        card.innerHTML = "<strong>✅ " + esc(r.label || "Acción") + " ejecutada.</strong>";
        chatHistory.push({role: "assistant", content: "Acción ejecutada (" + (r.label || r.tool) + "): " + summary});
        saveChat();
      } catch (err) {
        card.innerHTML = "<strong>Error al ejecutar:</strong> " + esc(err.message) + ' <button type="button" class="btn-ghost btn-sm" data-ai-dismiss>Cerrar</button>';
      }
      return;
    }
    if (cancelBtn) {
      try { await api("/api/ai/cancel", {method: "POST", body: {token: cancelBtn.dataset.aiCancel}, quiet: true}); } catch (err) {}
      const card = cancelBtn.closest(".chat-pending");
      if (card) card.innerHTML = "<strong>Acción cancelada.</strong>";
      chatHistory.push({role: "assistant", content: "La acción propuesta fue cancelada por el usuario."});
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
  if (clearBtn) clearBtn.addEventListener("click", async () => {
    if (!(await confirmDialog({title: "Nueva conversación", message: "Se borrará el historial del chat en este dispositivo y en tu cuenta.", confirmText: "Borrar historial", danger: true}))) return;
    chatHistory = [];
    try { localStorage.removeItem("erp-ai-chat"); } catch (e) {}
    try { await api("/api/ai/history", {method: "DELETE", quiet: true}); } catch (e) {}
    renderChatHistory();
  });
  const open = () => openAIChat();
  const fab = $("#btnAIChatFloat");
  if (fab) fab.addEventListener("click", open);
  const top = $("#btnAIChat");
  if (top) top.addEventListener("click", open);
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
    const r = await api("/api/ai/settings");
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
    await api("/api/ai/settings", {method: "POST", body});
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
    const r = await api("/api/ai/test", {method: "POST", body});
    toast("Conexión OK ✓ " + (r.reply ? "· " + r.reply : ""));
  } catch (e) { showErr("aiErr", e); }
});

init().catch((e) => { $("#authView").classList.remove("hidden"); console.error(e); });
if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "localhost" || location.hostname === "127.0.0.1")) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
