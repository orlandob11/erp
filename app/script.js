"use strict";
/* Nucleo ERP: login, Home (apps descubiertas desde modules/) y Cuenta.
   Los modulos son paginas independientes en /modules/<id>/; aqui solo
   se enlazan. La sesion (cookie del nucleo) es la misma en todo el ERP. */

let me = null, currency = "RD$", company = "";
let currentView = "inicio";
/* Borrados/desactivaciones dentro de su ventana de Deshacer: se ocultan. */
const pendingUsers = new Set(), pendingModules = new Set();


/* Indicadores de carga: barra superior en cada llamada; overlay con
   spinner si tarda mas de 350 ms (mismo patron que la plantilla). */
/* Toast del kit (modules/_template): con accion opcional estilo Deshacer. */
/* Iconos planos (SVG, trazo) del kit: icon("nombre") -> <svg class="ico">… */

/* Dialogos del kit: confirmDialog({title,message,danger,confirmText}) -> Promise<bool> */
/* Accion destructiva con Deshacer (kit global): confirmar -> optimista ->
   toast Deshacer 6 s -> recien ahi se ejecuta en el servidor. */
/* Dialogos del kit: promptDialog({title,label,password}) -> Promise<string|null> */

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
  if (window.ERP && ERP.finishLoading) ERP.finishLoading();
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
  if (currentView === "cuenta") { loadModulesAdmin().catch(() => {}); loadOrg().catch(() => {}); loadContacts().catch(() => {}); loadFiscal().catch(() => {}); }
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
  else { loadModulesAdmin().catch(() => {}); loadUsers().catch(() => {}); loadOrg().catch(() => {}); loadContacts().catch(() => {}); loadFiscal().catch(() => {}); }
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
  const [_dRes, _hoRes] = await Promise.allSettled([api("/erp/api/dashboard"), api("/erp/api/home-order", {quiet: true})]);
  if (_dRes.status !== "fulfilled") throw _dRes.reason;
  const d = _dRes.value;
  company = d.company || company;
  homeModulesById = {};
  (d.modules || []).forEach((m) => { homeModulesById[m.id] = m; });
  $("#dashTitle").textContent = company || "Inicio";
  $("#dashSub").textContent = "Hola, " + esc((me && me.name) || "") + " — toca un icono para abrir el módulo. Manténlo presionado para atajos.";
  homeOrder = (_hoRes.status === "fulfilled" && _hoRes.value.order) || [];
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
  if (window.ERP && ERP.aiEnabled && !ERP.aiEnabled()) aiTile.classList.add("hidden");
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
  onTileClick: (tile) => { if (window.ERP && ERP.spaGo) ERP.spaGo(tile.dataset.url); else location.href = tile.dataset.url; },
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
/* ================= ORGANIZACION (Etapa 2) ================= */
let orgBranches = [], orgWarehouses = [], orgUsers = [];
function orgIsAdmin() { return !!(me && (me.role === "admin" || me.is_super)); }
function orgShowErr(e) { const p = $("#orgErr"); if (p) { p.textContent = e && e.message ? e.message : String(e || ""); p.classList.toggle("hidden", !e); } }
function orgBadges(x) {
  return (x.is_default ? ' <span class="badge badge-paid">predeterminada</span>' : "")
    + (x.active ? "" : ' <span class="badge">inactiva</span>');
}
async function orgReloadLocations() {
  const wid = $("#olWarehouse").value;
  const box = $("#orgLocations");
  if (!wid) { box.innerHTML = '<p class="hint">Sin almacenes accesibles.</p>'; return; }
  const r = await api("/erp/api/org/warehouses/" + wid + "/locations");
  const admin = orgIsAdmin();
  box.innerHTML = (r.locations || []).map((l) =>
    '<div class="user-row"><div class="user-main"><div class="user-name">' + esc(l.name) + orgBadges(l) +
    '</div><div class="user-meta">Código ' + esc(l.code) + "</div></div>" +
    (admin ? '<button type="button" class="btn-mini" data-ol-edit="' + l.id + '">Editar</button>'
      + '<button type="button" class="btn-mini" data-ol-active="' + l.id + '">' + (l.active ? "Desactivar" : "Activar") + "</button>"
      + '<button type="button" class="btn-mini danger" data-ol-del="' + l.id + '">Eliminar</button>' : "") +
    "</div>").join("") || '<p class="hint">Este almacén no tiene ubicaciones.</p>';
  box.querySelectorAll("[data-ol-edit]").forEach((b) => b.addEventListener("click", async () => {
    try {
      const loc = (await api("/erp/api/org/warehouses/" + wid + "/locations")).locations.find((x) => x.id === b.dataset.olEdit);
      const nm = await promptDialog({title: "Editar ubicación", label: "Nombre", value: loc.name});
      if (nm === null) return;
      const cd = await promptDialog({title: "Editar ubicación", label: "Código", value: loc.code});
      if (cd === null) return;
      await api("/erp/api/org/locations/" + loc.id, {method: "PATCH", body: {name: nm, code: cd}});
      await orgReloadLocations();
    } catch (e) { orgShowErr(e); }
  }));
  box.querySelectorAll("[data-ol-active]").forEach((b) => b.addEventListener("click", async () => {
    try {
      const loc = (await api("/erp/api/org/warehouses/" + wid + "/locations")).locations.find((x) => x.id === b.dataset.olActive);
      await api("/erp/api/org/locations/" + loc.id, {method: "PATCH", body: {active: !loc.active}});
      await orgReloadLocations();
    } catch (e) { orgShowErr(e); }
  }));
  box.querySelectorAll("[data-ol-del]").forEach((b) => b.addEventListener("click", async () => {
    try {
      if (!await confirmDialog({title: "Eliminar ubicación", message: "Se eliminará físicamente esta ubicación. Esta acción no se puede deshacer.", confirmText: "Eliminar", danger: true})) return;
      await api("/erp/api/org/locations/" + b.dataset.olDel, {method: "DELETE"});
      await orgReloadLocations();
    } catch (e) { orgShowErr(e); }
  }));
}
async function loadOrg() {
  orgShowErr(null);
  const admin = orgIsAdmin();
  document.querySelectorAll(".org-admin-only").forEach((el) => el.classList.toggle("hidden", !admin));
  const [rb, rw] = await Promise.all([api("/erp/api/org/branches"), api("/erp/api/org/warehouses")]);
  orgBranches = rb.branches || [];
  orgWarehouses = rw.warehouses || [];
  const bname = (id) => (orgBranches.find((b) => b.id === id) || {}).name || "—";
  $("#orgBranches").innerHTML = orgBranches.map((b) =>
    '<div class="user-row"><div class="user-main"><div class="user-name">' + esc(b.name) + orgBadges(b) +
    '</div><div class="user-meta">Código ' + esc(b.code) + "</div></div>" +
    (admin ? '<button type="button" class="btn-mini" data-ob-edit="' + b.id + '">Editar</button>'
      + '<button type="button" class="btn-mini" data-ob-active="' + b.id + '">' + (b.active ? "Desactivar" : "Activar") + "</button>"
      + '<button type="button" class="btn-mini danger" data-ob-del="' + b.id + '">Eliminar</button>' : "") +
    "</div>").join("") || '<p class="hint">Sin sucursales accesibles.</p>';
  $("#orgBranches").querySelectorAll("[data-ob-edit]").forEach((btn) => btn.addEventListener("click", async () => {
    try {
      const b = orgBranches.find((x) => x.id === btn.dataset.obEdit);
      const nm = await promptDialog({title: "Editar sucursal", label: "Nombre", value: b.name});
      if (nm === null) return;
      const cd = await promptDialog({title: "Editar sucursal", label: "Código", value: b.code});
      if (cd === null) return;
      await api("/erp/api/org/branches/" + b.id, {method: "PATCH", body: {name: nm, code: cd}});
      await loadOrg();
    } catch (e) { orgShowErr(e); }
  }));
  $("#orgBranches").querySelectorAll("[data-ob-active]").forEach((btn) => btn.addEventListener("click", async () => {
    try {
      const b = orgBranches.find((x) => x.id === btn.dataset.obActive);
      if (b.active && !await confirmDialog({title: "Desactivar sucursal", message: "La sucursal dejará de aceptar almacenes nuevos; sus datos históricos se conservan.", confirmText: "Desactivar", danger: true})) return;
      await api("/erp/api/org/branches/" + b.id, {method: "PATCH", body: {active: !b.active}});
      await loadOrg();
    } catch (e) { orgShowErr(e); }
  }));
  $("#orgBranches").querySelectorAll("[data-ob-del]").forEach((btn) => btn.addEventListener("click", async () => {
    try {
      if (!await confirmDialog({title: "Eliminar sucursal", message: "Solo se elimina si no tiene almacenes ni asignaciones. Si las tiene, desactívala.", confirmText: "Eliminar", danger: true})) return;
      await api("/erp/api/org/branches/" + btn.dataset.obDel, {method: "DELETE"});
      await loadOrg();
    } catch (e) { orgShowErr(e); }
  }));
  $("#orgWarehouses").innerHTML = orgWarehouses.map((w) =>
    '<div class="user-row"><div class="user-main"><div class="user-name">' + esc(w.name) + orgBadges(w) +
    '</div><div class="user-meta">' + esc(bname(w.branch_id)) + " · Código " + esc(w.code) + "</div></div>" +
    (admin ? '<button type="button" class="btn-mini" data-ow-edit="' + w.id + '">Editar</button>'
      + '<button type="button" class="btn-mini" data-ow-active="' + w.id + '">' + (w.active ? "Desactivar" : "Activar") + "</button>"
      + '<button type="button" class="btn-mini danger" data-ow-del="' + w.id + '">Eliminar</button>' : "") +
    "</div>").join("") || '<p class="hint">Sin almacenes accesibles.</p>';
  if (admin) bindOrgWarehouseButtons();
  const bsel = $("#owBranch");
  bsel.innerHTML = orgBranches.map((b) => '<option value="' + esc(b.id) + '">' + esc(b.name) + (b.active ? "" : " (inactiva)") + "</option>").join("");
  const lsel = $("#olWarehouse");
  const prevLoc = lsel.value;
  lsel.innerHTML = orgWarehouses.map((w) => '<option value="' + esc(w.id) + '">' + esc(w.name) + " — " + esc(bname(w.branch_id)) + "</option>").join("");
  if (prevLoc && orgWarehouses.some((w) => w.id === prevLoc)) lsel.value = prevLoc;
  await orgReloadLocations();
  if (admin) {
    const ru = await api("/erp/api/org/users");
    orgUsers = ru.users || [];
    $("#orgUsers").innerHTML = orgUsers.map((u) => {
      const bchecks = orgBranches.map((b) =>
        '<label class="check-row"><input type="checkbox" data-org-branch="' + u.id + '" value="' + esc(b.id) + '"'
        + (u.branch_access.includes(b.id) ? " checked" : "") + "><span>" + esc(b.name) + "</span></label>").join("");
      const wchecks = orgWarehouses.map((w) => {
        const hasB = u.branch_access.includes(w.branch_id) || u.admin;
        return '<label class="check-row"><input type="checkbox" data-org-warehouse="' + u.id + '" value="' + esc(w.id) + '"'
          + (u.warehouse_access.includes(w.id) ? " checked" : "") + (hasB ? "" : " disabled")
          + "><span>" + esc(w.name) + " (" + esc(bname(w.branch_id)) + ")" + (hasB ? "" : " — requiere la sucursal") + "</span></label>";
      }).join("");
      return '<div class="user-row"><div class="user-main"><div class="user-name">' + esc(u.name)
        + (u.id === me.id ? ' <span class="badge badge-paid">tú</span>' : "")
        + '</div><div class="user-meta">' + esc(u.username) + " · " + (u.admin ? "Administrador (acceso total)" : "Miembro") + "</div>"
        + (u.admin ? '<p class="hint">Los administradores ven todo sin asignaciones.</p>'
          : "<div><strong>Sucursales</strong>" + bchecks + "</div><div><strong>Almacenes</strong>" + wchecks + "</div>")
        + "</div></div>";
    }).join("") || '<p class="hint">Sin usuarios con membresía activa.</p>';
    document.querySelectorAll("[data-org-branch]").forEach((cb) => cb.addEventListener("change", async () => {
      try {
        const uid = cb.dataset.orgBranch, bid = cb.value;
        if (cb.checked) await api("/erp/api/org/users/" + uid + "/branch-access", {method: "POST", body: {branch_id: bid}});
        else await api("/erp/api/org/users/" + uid + "/branch-access/" + bid, {method: "DELETE"});
        await loadOrg();
      } catch (e) { orgShowErr(e); await loadOrg().catch(() => {}); }
    }));
    document.querySelectorAll("[data-org-warehouse]").forEach((cb) => cb.addEventListener("change", async () => {
      try {
        const uid = cb.dataset.orgWarehouse, wid = cb.value;
        if (cb.checked) await api("/erp/api/org/users/" + uid + "/warehouse-access", {method: "POST", body: {warehouse_id: wid}});
        else await api("/erp/api/org/users/" + uid + "/warehouse-access/" + wid, {method: "DELETE"});
        await loadOrg();
      } catch (e) { orgShowErr(e); await loadOrg().catch(() => {}); }
    }));
  }
}
function bindOrgWarehouseButtons() {
  $("#orgWarehouses").querySelectorAll("[data-ow-edit]").forEach((btn) => btn.addEventListener("click", async () => {
    try {
      const w = orgWarehouses.find((x) => x.id === btn.dataset.owEdit);
      const nm = await promptDialog({title: "Editar almacén", label: "Nombre", value: w.name});
      if (nm === null) return;
      const cd = await promptDialog({title: "Editar almacén", label: "Código", value: w.code});
      if (cd === null) return;
      await api("/erp/api/org/warehouses/" + w.id, {method: "PATCH", body: {name: nm, code: cd}});
      await loadOrg();
    } catch (e) { orgShowErr(e); }
  }));
  $("#orgWarehouses").querySelectorAll("[data-ow-active]").forEach((btn) => btn.addEventListener("click", async () => {
    try {
      const w = orgWarehouses.find((x) => x.id === btn.dataset.owActive);
      await api("/erp/api/org/warehouses/" + w.id, {method: "PATCH", body: {active: !w.active}});
      await loadOrg();
    } catch (e) { orgShowErr(e); }
  }));
  $("#orgWarehouses").querySelectorAll("[data-ow-del]").forEach((btn) => btn.addEventListener("click", async () => {
    try {
      if (!await confirmDialog({title: "Eliminar almacén", message: "Solo se elimina si no tiene ubicaciones ni asignaciones. Si las tiene, desactívalo.", confirmText: "Eliminar", danger: true})) return;
      await api("/erp/api/org/warehouses/" + btn.dataset.owDel, {method: "DELETE"});
      await loadOrg();
    } catch (e) { orgShowErr(e); }
  }));
}
$("#orgBranchForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/erp/api/org/branches", {method: "POST", body: {name: $("#obName").value.trim(), code: $("#obCode").value.trim()}});
    e.target.reset(); await loadOrg(); toast("Sucursal creada.");
  } catch (err) { orgShowErr(err); }
});
$("#orgWarehouseForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/erp/api/org/warehouses", {method: "POST", body: {branch_id: $("#owBranch").value, name: $("#owName").value.trim(), code: $("#owCode").value.trim()}});
    e.target.reset(); await loadOrg(); toast("Almacén creado.");
  } catch (err) { orgShowErr(err); }
});
$("#orgLocationForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const wid = $("#olWarehouse").value;
    if (!wid) return orgShowErr(new Error("Selecciona primero un almacén."));
    await api("/erp/api/org/warehouses/" + wid + "/locations", {method: "POST", body: {name: $("#olName").value.trim(), code: $("#olCode").value.trim()}});
    e.target.reset(); await orgReloadLocations(); toast("Ubicación creada.");
  } catch (err) { orgShowErr(err); }
});
$("#olWarehouse").addEventListener("change", () => { orgReloadLocations().catch((e) => orgShowErr(e)); });


/* ================= CONTACTOS Y PERFIL FISCAL (Etapa 3) ================= */
let fiscalProfile = null;
function ctShowErr(e) { const p = $("#ctErr"); if (p) { p.textContent = e && e.message ? e.message : String(e || ""); p.classList.toggle("hidden", !e); } }
async function loadFiscal() {
  const r = await api("/erp/api/company/fiscal-profile");
  fiscalProfile = r.fiscal_profile || {};
  $("#fiscalRnc").value = fiscalProfile.rnc || "";
  $("#fiscalRegime").value = fiscalProfile.regime || "";
  $("#btnSaveFiscal").classList.toggle("hidden", !orgIsAdmin());
}
$("#btnSaveFiscal").addEventListener("click", async () => {
  try {
    const r = await api("/erp/api/company/fiscal-profile", {method: "PUT", body: {rnc: $("#fiscalRnc").value.trim(), regime: $("#fiscalRegime").value.trim()}});
    fiscalProfile = r.fiscal_profile || fiscalProfile;
    toast("Perfil fiscal guardado.");
  } catch (e) { toast(e.message, true); }
});
function ctRoleChips(c) {
  return (c.roles || []).map((r) =>
    '<span class="badge">' + esc(r) + (orgIsAdmin() || true
      ? ' <button type="button" class="btn-mini" data-ct-delrole="' + c.id + ":" + esc(r) + '" title="Quitar rol">×</button>' : "") + "</span>").join(" ");
}
async function loadContacts() {
  ctShowErr(null);
  const q = ($("#ctSearch").value || "").trim();
  const r = await api("/erp/api/contacts" + (q ? "?q=" + encodeURIComponent(q) : ""));
  const admin = orgIsAdmin();
  const box = $("#contactList");
  box.innerHTML = (r.contacts || []).map((c) =>
    '<div class="user-row"><div class="user-main"><div class="user-name">' + esc(c.name)
    + (c.active ? "" : ' <span class="badge">inactivo</span>') + " " + ctRoleChips(c)
    + '</div><div class="user-meta">'
    + (c.doc_number ? esc((c.doc_type || "doc").toUpperCase()) + " " + esc(c.doc_number) + (c.email ? " · " : "") : "")
    + esc(c.email || "") + (c.phone ? " · " + esc(c.phone) : "")
    + '</div><div class="ct-detail hidden" id="ctd-' + c.id + '"></div></div>'
    + '<button type="button" class="btn-mini" data-ct-detail="' + c.id + '">Detalle</button>'
    + '<button type="button" class="btn-mini" data-ct-edit="' + c.id + '">Editar</button>'
    + '<button type="button" class="btn-mini" data-ct-role="' + c.id + '">+ Rol</button>'
    + (admin ? '<button type="button" class="btn-mini" data-ct-active="' + c.id + '">' + (c.active ? "Desactivar" : "Activar") + "</button>" : "")
    + "</div>").join("") || '<p class="hint">Sin contactos. Crea el primero abajo.</p>';
  box.querySelectorAll("[data-ct-detail]").forEach((b) => b.addEventListener("click", async () => {
    const panel = $("#ctd-" + b.dataset.ctDetail);
    if (!panel.classList.contains("hidden")) { panel.classList.add("hidden"); return; }
    try {
      const d = (await api("/erp/api/contacts/" + b.dataset.ctDetail)).contact;
      const tp = d.tax_profile || {};
      panel.innerHTML =
        "<div><strong>Direcciones</strong>"
        + (d.addresses.map((a) => '<div class="user-meta">' + esc(a.kind) + ": " + esc([a.line1, a.city, a.country].filter(Boolean).join(", ")) + "</div>").join("") || '<p class="hint">Sin direcciones.</p>')
        + '<div class="row-2"><label>Tipo<select id="cta-kind-' + d.id + '"><option value="fiscal">Fiscal</option><option value="entrega">Entrega</option><option value="fisica">Física</option></select></label>'
        + '<label>Dirección<input id="cta-line1-' + d.id + '" maxlength="200"></label></div>'
        + '<button type="button" class="btn-mini" data-cta-add="' + d.id + '">Agregar dirección</button></div>'
        + "<div><strong>Personas de contacto</strong>"
        + (d.persons.map((p) => '<div class="user-meta">' + esc(p.name) + (p.job_title ? " · " + esc(p.job_title) : "") + (p.email ? " · " + esc(p.email) : "") + "</div>").join("") || '<p class="hint">Sin personas.</p>')
        + '<div class="row-2"><label>Nombre<input id="ctp-name-' + d.id + '" maxlength="120"></label>'
        + '<label>Cargo<input id="ctp-title-' + d.id + '" maxlength="80"></label></div>'
        + '<button type="button" class="btn-mini" data-ctp-add="' + d.id + '">Agregar persona</button></div>'
        + "<div><strong>Perfil fiscal</strong>"
        + '<div class="row-2"><label>RNC/cédula<input id="cttp-rnc-' + d.id + '" maxlength="20" value="' + esc(tp.rnc_cedula || "") + '"></label>'
        + '<label>Régimen<input id="cttp-regime-' + d.id + '" maxlength="60" value="' + esc(tp.regime || "") + '"></label></div>'
        + '<label class="check-row"><input type="checkbox" id="cttp-wa-' + d.id + '"' + (tp.withholding_agent ? " checked" : "") + '><span>Agente de retención</span></label>'
        + '<button type="button" class="btn-mini" data-cttp-save="' + d.id + '">Guardar perfil fiscal</button></div>';
      panel.classList.remove("hidden");
      panel.querySelector("[data-cta-add]").addEventListener("click", async () => {
        try {
          await api("/erp/api/contacts/" + d.id + "/addresses", {method: "POST", body: {kind: $("#cta-kind-" + d.id).value, line1: $("#cta-line1-" + d.id).value.trim()}});
          panel.classList.add("hidden"); await loadContacts();
        } catch (e) { ctShowErr(e); }
      });
      panel.querySelector("[data-ctp-add]").addEventListener("click", async () => {
        try {
          await api("/erp/api/contacts/" + d.id + "/persons", {method: "POST", body: {name: $("#ctp-name-" + d.id).value.trim(), job_title: $("#ctp-title-" + d.id).value.trim()}});
          panel.classList.add("hidden"); await loadContacts();
        } catch (e) { ctShowErr(e); }
      });
      panel.querySelector("[data-cttp-save]").addEventListener("click", async () => {
        try {
          await api("/erp/api/contacts/" + d.id + "/tax-profile", {method: "PUT", body: {rnc_cedula: $("#cttp-rnc-" + d.id).value.trim(), regime: $("#cttp-regime-" + d.id).value.trim(), withholding_agent: $("#cttp-wa-" + d.id).checked}});
          toast("Perfil fiscal del contacto guardado."); panel.classList.add("hidden"); await loadContacts();
        } catch (e) { ctShowErr(e); }
      });
    } catch (e) { ctShowErr(e); }
  }));
  box.querySelectorAll("[data-ct-edit]").forEach((b) => b.addEventListener("click", async () => {
    try {
      const c = (await api("/erp/api/contacts/" + b.dataset.ctEdit)).contact;
      const nm = await promptDialog({title: "Editar contacto", label: "Nombre", value: c.name});
      if (nm === null) return;
      const dc = await promptDialog({title: "Editar contacto", label: "Documento (RNC/cédula)", value: c.doc_number || ""});
      if (dc === null) return;
      const em = await promptDialog({title: "Editar contacto", label: "Correo", value: c.email || ""});
      if (em === null) return;
      const body = {name: nm, email: em};
      if (dc) { body.doc_type = dc.replace(/\D/g, "").length === 9 ? "rnc" : (dc.replace(/\D/g, "").length === 11 ? "cedula" : c.doc_type); body.doc_number = dc; }
      await api("/erp/api/contacts/" + c.id, {method: "PATCH", body});
      await loadContacts();
    } catch (e) { ctShowErr(e); }
  }));
  box.querySelectorAll("[data-ct-role]").forEach((b) => b.addEventListener("click", async () => {
    try {
      const role = await promptDialog({title: "Agregar rol", label: "Rol (cliente, proveedor, empleado, otro)"});
      if (!role) return;
      await api("/erp/api/contacts/" + b.dataset.ctRole + "/roles", {method: "POST", body: {role: role.trim().toLowerCase()}});
      await loadContacts();
    } catch (e) { ctShowErr(e); }
  }));
  box.querySelectorAll("[data-ct-delrole]").forEach((b) => b.addEventListener("click", async () => {
    try {
      const [cid, role] = b.dataset.ctDelrole.split(":");
      await api("/erp/api/contacts/" + cid + "/roles/" + role, {method: "DELETE"});
      await loadContacts();
    } catch (e) { ctShowErr(e); }
  }));
  box.querySelectorAll("[data-ct-active]").forEach((b) => b.addEventListener("click", async () => {
    try {
      const c = (await api("/erp/api/contacts/" + b.dataset.ctActive)).contact;
      if (c.active && !await confirmDialog({title: "Desactivar contacto", message: "El contacto dejará de estar activo (sus documentos históricos no cambian).", confirmText: "Desactivar", danger: true})) return;
      await api("/erp/api/contacts/" + c.id, {method: "PATCH", body: {active: !c.active}});
      await loadContacts();
    } catch (e) { ctShowErr(e); }
  }));
}
$("#ctSearch").addEventListener("input", () => { loadContacts().catch((e) => ctShowErr(e)); });
$("#contactCreateForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const body = {
      name: $("#ctName").value.trim(), doc_type: $("#ctDocType").value, doc_number: $("#ctDoc").value.trim(),
      roles: [$("#ctRole").value], email: $("#ctEmail").value.trim(), phone: $("#ctPhone").value.trim(),
    };
    const regime = $("#ctRegime").value.trim();
    if (regime || body.doc_number) body.tax_profile = {regime: regime, rnc_cedula: body.doc_number};
    await api("/erp/api/contacts", {method: "POST", body});
    e.target.reset();
    await loadContacts();
    toast("Contacto creado.");
  } catch (err) { ctShowErr(err); }
});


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


/* ---------- palette de comandos (Ctrl/Cmd+K) ---------- */
function openCommandPalette() {
  if (!me) return;
  const localItems = [];
  Object.values(homeModulesById).forEach((m) => {
    if (pendingModules.has(m.id)) return;
    localItems.push({label: m.name, sub: "Módulo", go: () => { if (window.ERP && ERP.spaGo) ERP.spaGo(m.url); else location.href = m.url; }});
    (m.shortcuts || []).forEach((s) => localItems.push({label: m.name + ": " + s.label, sub: "Atajo", go: () => { if (window.ERP && ERP.spaGo) ERP.spaGo(s.url); else location.href = s.url; }}));
  });
  const aiOn = !(window.ERP && ERP.aiEnabled) || ERP.aiEnabled();
  if (aiOn) localItems.push({label: "Asistente IA", sub: "Núcleo", go: () => openAIChat()});
  localItems.push({label: "Cuenta", sub: "Núcleo", go: () => showView("cuenta")});
  _dialog(
    "<h3>Buscar</h3><label>Módulos, acciones, contenido" + (aiOn ? " o pregúntale a la IA" : "") + "<input data-pal-input placeholder='Escribe para buscar…' autocomplete='off'></label><div data-pal-list></div>",
    (dlg, close) => {
      const input = dlg.querySelector("[data-pal-input]");
      const list = dlg.querySelector("[data-pal-list]");
      let filtered = localItems, sel = 0, timer = null;
      const aiItem = (q) => ({label: "Preguntar a la IA: «" + q + "»", sub: "IA", go: () => { openAIChat(); sendChat(q); }});
      const withAi = (q, items) => (aiOn ? [aiItem(q), ...items] : items);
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
        filtered = withAi(q, localItems.filter((it) => it.label.toLowerCase().includes(q.toLowerCase())));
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
            filtered = withAi(q, aiOn ? serverItems : serverItems.filter((it) => it.action !== "open-chat"));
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
    if (window.ERP && ERP.setAiEnabled) ERP.setAiEnabled(!!r.enabled);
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
