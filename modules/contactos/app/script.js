/* Contactos (Etapa 3): modulo principal del ERP.
   La fuente de datos es la API del nucleo (/api/contacts/*): este modulo no
   duplica tablas ni logica; presenta Todos/Clientes/Proveedores como filtros
   por rol sobre la MISMA entidad Contacto.
   UI sobre Design System: .seg + ERP.initModuleTabs, lista .item con una accion
   principal (Ver detalle) + menu secundario (ERP.menu), detalle y alta en sheets
   del kit, edicion en ERP.modal, paginacion compartida (ERP.paginator),
   skeletons, estado vacio (.empty) y banner de error con reintento. */
let me = null;
let ctFilter = "";
let ctPage = 1;
let ctTotal = 0;
const CT_LIMIT = 50;
const ctPagers = {};

function ctIsAdmin() { return !!(me && (me.role === "admin" || me.is_super)); }
function ctShowErr(e, opts) {
  opts = opts || {};
  const msg = e && e.message ? e.message : String(e || "");
  const banner = $("#ctBanner");
  if (banner) {
    if (!e) { banner.classList.add("hidden"); banner.innerHTML = ""; }
    else {
      banner.innerHTML = '<span>' + esc(msg) + '</span> <button type="button" class="btn-mini" id="ctRetry">Reintentar</button>';
      banner.classList.remove("hidden");
      const rb = $("#ctRetry");
      if (rb) rb.addEventListener("click", () => { ctShowErr(null); loadContacts().catch((er) => ctShowErr(er)); });
    }
  }
  const sheetErr = opts.sheetErr ? $(opts.sheetErr) : null;
  if (sheetErr) { sheetErr.textContent = msg; sheetErr.classList.toggle("hidden", !e); }
  if (e && !opts.silent) toast(msg, true);
}
function ctActiveContainer() {
  return ctFilter === "cliente" ? $("#contactListClientes")
    : ctFilter === "proveedor" ? $("#contactListProveedores")
    : $("#contactList");
}
function ctActivePanel() {
  return ctFilter === "cliente" ? "clientes" : ctFilter === "proveedor" ? "proveedores" : "todos";
}
function ctRoleChips(c) {
  return (c.roles || []).map((r) => '<span class="ct-rolechip">' + esc(r) + "</span>").join("");
}
function ctRowHtml(c) {
  const meta = [];
  meta.push(esc(c.type === "person" ? "Persona" : "Empresa"));
  if (c.roles && c.roles.length) meta.push(ctRoleChips(c));
  if (c.doc_number) meta.push("<span>" + esc((c.doc_type || "doc").toUpperCase()) + " " + esc(c.doc_number) + "</span>");
  if (c.phone) meta.push("<span>" + esc(c.phone) + "</span>");
  if (c.email) meta.push("<span>" + esc(c.email) + "</span>");
  return '<div class="item ct-item" data-ct-row="' + esc(c.id) + '">'
    + '<div class="item-main"><div class="item-title">' + esc(c.name)
    + (c.active ? "" : ' <span class="badge">inactivo</span>') + "</div>"
    + '<div class="item-meta">' + meta.join('<span aria-hidden="true">·</span>') + "</div></div>"
    + '<div class="item-side"><button type="button" class="btn-mini" data-ct-detail="' + esc(c.id) + '">Ver detalle</button>'
    + '<button type="button" class="btn-mini ct-more" data-ct-menu="' + esc(c.id) + '" aria-label="Más acciones de ' + esc(c.name) + '" aria-haspopup="menu">⋯</button></div>'
    + "</div>";
}
function ctSkeletonHtml() {
  let h = "";
  for (let i = 0; i < 3; i++) h += '<div class="skel skel-card" aria-hidden="true" style="margin-bottom:10px"></div>';
  return h;
}
async function loadContacts() {
  ctShowErr(null);
  const q = ($("#ctSearch").value || "").trim();
  const params = new URLSearchParams({limit: String(CT_LIMIT), offset: String((ctPage - 1) * CT_LIMIT)});
  if (q) params.set("q", q);
  if (ctFilter) params.set("role", ctFilter);
  const box = ctActiveContainer();
  if (!box) return;
  if (!box._loaded) { box.innerHTML = ctSkeletonHtml(); }
  let r;
  try {
    r = await api("/erp/api/contacts?" + params.toString(), {quiet: true});
  } catch (e) {
    box.innerHTML = "";
    box._loaded = true;
    ctShowErr(e);
    return;
  }
  box._loaded = true;
  const rows = r.contacts || [];
  ctTotal = (r.pagination || {}).total || 0;
  if (rows.length) {
    box.innerHTML = rows.map(ctRowHtml).join("");
  } else {
    box.innerHTML = '<div class="empty"><p>' + (q ? "Sin resultados para «" + esc(q) + "»." : "Sin contactos en esta vista.") + "</p>"
      + (q ? '<p class="hint">Prueba con otro nombre o documento.</p>' : "") + "</div>";
  }
  ctRowsById = {};
  rows.forEach((c) => { ctRowsById[c.id] = c; });
  bindContactButtons(box);
  const pager = ctPagers[ctFilter];
  if (pager) pager.set(ctPage, ctTotal, CT_LIMIT);
  const wanted = new URLSearchParams(location.search).get("contacto");
  if (wanted) {
    const btn = box.querySelector('[data-ct-detail="' + wanted + '"]');
    if (btn) btn.click();
  }
}
let ctRowsById = {};
async function ctOpenDetail(cid) {
  const panel = $("#ctDetailBody");
  panel.innerHTML = '<p class="hint">Cargando…</p>';
  const sheet = $("#contactDetailSheet");
  if (sheet && sheet.classList.contains("hidden")) openSheet("contactDetailSheet");
  const d = (await api("/erp/api/contacts/" + cid)).contact;
  $("#contactDetailTitle").textContent = d.name || "Detalle del contacto";
  const tp = d.tax_profile || {};
  const admin = ctIsAdmin();
  panel.innerHTML =
    '<div class="ct-actions">'
    + '<button type="button" class="btn-mini" data-cta-edit="' + d.id + '">Editar</button>'
    + '<button type="button" class="btn-mini" data-cta-addrole="' + d.id + '">+ Agregar rol</button>'
    + (admin ? '<button type="button" class="btn-mini" data-cta-active="' + d.id + '">' + (d.active ? "Desactivar" : "Activar") + "</button>" : "")
    + "</div>"
    + '<div class="ct-roles-line"><strong>Roles:</strong>'
    + (d.roles.map((r) => '<span class="ct-rolechip">' + esc(r) + ' <button type="button" class="btn-mini" data-cta-delrole="' + d.id + ":" + esc(r) + '" aria-label="Quitar rol ' + esc(r) + '">×</button></span>').join("") || '<span class="hint">sin roles</span>')
    + "</div>"
    + "<h5>Direcciones</h5>"
    + (d.addresses.map((a) => '<div class="ct-line">' + esc(a.kind) + ": " + esc([a.line1, a.city, a.country].filter(Boolean).join(", ")) + (a.is_default ? " · predeterminada (tipo)" : "") + "</div>").join("") || '<p class="hint">Sin direcciones.</p>')
    + '<div class="row-2"><label>Tipo<select id="cta-kind-' + d.id + '"><option value="fiscal">Fiscal</option><option value="entrega">Entrega</option><option value="fisica">Física</option></select></label>'
    + '<label>Dirección<input id="cta-line1-' + d.id + '" maxlength="200"></label></div>'
    + '<label class="check-row"><input type="checkbox" id="cta-def-' + d.id + '"><span>Predeterminada de este tipo</span></label>'
    + '<button type="button" class="btn-mini" data-cta-addaddr="' + d.id + '">Agregar dirección</button>'
    + "<h5>Personas de contacto</h5>"
    + (d.persons.map((p) => '<div class="ct-line">' + esc(p.name) + (p.job_title ? " · " + esc(p.job_title) : "") + (p.is_primary ? " · <strong>principal</strong>" : "") + (p.active ? "" : " · inactiva") + "</div>").join("") || '<p class="hint">Sin personas.</p>')
    + '<div class="row-2"><label>Nombre<input id="ctp-name-' + d.id + '" maxlength="120"></label>'
    + '<label>Cargo<input id="ctp-title-' + d.id + '" maxlength="80"></label></div>'
    + '<label class="check-row"><input type="checkbox" id="ctp-primary-' + d.id + '"><span>Persona principal</span></label>'
    + '<button type="button" class="btn-mini" data-ctp-add="' + d.id + '">Agregar persona</button>'
    + "<h5>Perfil fiscal (tercero)</h5>"
    + '<div class="row-2"><label>RNC/cédula<input id="cttp-rnc-' + d.id + '" maxlength="20" value="' + esc(tp.rnc_cedula || "") + '"></label>'
    + '<label>Régimen<input id="cttp-regime-' + d.id + '" maxlength="60" value="' + esc(tp.regime || "") + '"></label></div>'
    + '<label class="check-row"><input type="checkbox" id="cttp-wa-' + d.id + '"' + (tp.withholding_agent ? " checked" : "") + '><span>Agente de retención</span></label>'
    + '<button type="button" class="btn-mini" data-cttp-save="' + d.id + '">Guardar perfil fiscal</button>';
  panel.querySelector("[data-cta-addaddr]").addEventListener("click", async () => {
    try {
      await api("/erp/api/contacts/" + d.id + "/addresses", {method: "POST", body: {kind: $("#cta-kind-" + d.id).value, line1: $("#cta-line1-" + d.id).value.trim(), is_default: $("#cta-def-" + d.id).checked}});
      await loadContacts(); await ctOpenDetail(d.id);
    } catch (e) { ctShowErr(e); }
  });
  panel.querySelector("[data-ctp-add]").addEventListener("click", async () => {
    try {
      await api("/erp/api/contacts/" + d.id + "/persons", {method: "POST", body: {name: $("#ctp-name-" + d.id).value.trim(), job_title: $("#ctp-title-" + d.id).value.trim(), is_primary: $("#ctp-primary-" + d.id).checked}});
      await loadContacts(); await ctOpenDetail(d.id);
    } catch (e) { ctShowErr(e); }
  });
  panel.querySelector("[data-cttp-save]").addEventListener("click", async () => {
    try {
      await api("/erp/api/contacts/" + d.id + "/tax-profile", {method: "PUT", body: {rnc_cedula: $("#cttp-rnc-" + d.id).value.trim(), regime: $("#cttp-regime-" + d.id).value.trim(), withholding_agent: $("#cttp-wa-" + d.id).checked}});
      toast("Perfil fiscal del contacto guardado.");
      await loadContacts(); await ctOpenDetail(d.id);
    } catch (e) { ctShowErr(e); }
  });
  panel.querySelector("[data-cta-edit]").addEventListener("click", () => ctOpenEdit(d));
  panel.querySelector("[data-cta-addrole]").addEventListener("click", () => ctAddRole(d));
  panel.querySelectorAll("[data-cta-delrole]").forEach((b) => b.addEventListener("click", async () => {
    try {
      const parts = b.dataset.ctaDelrole.split(":");
      await api("/erp/api/contacts/" + parts[0] + "/roles/" + parts[1], {method: "DELETE"});
      await loadContacts(); await ctOpenDetail(d.id);
    } catch (e) { ctShowErr(e); }
  }));
  const actBtn = panel.querySelector("[data-cta-active]");
  if (actBtn) actBtn.addEventListener("click", () => ctToggleActive(d));
}
async function ctToggleActive(c) {
  try {
    if (c.active && !await confirmDialog({title: "Desactivar contacto", message: "El contacto dejará de estar activo (sus documentos históricos no cambian).", confirmText: "Desactivar", danger: true})) return;
    await api("/erp/api/contacts/" + c.id, {method: "PATCH", body: {active: !c.active}});
    toast(c.active ? "Contacto desactivado." : "Contacto activado.");
    await loadContacts();
    const panel = $("#ctDetailBody");
    if (panel && panel.children.length && !$("#contactDetailSheet").classList.contains("hidden")) await ctOpenDetail(c.id);
  } catch (e) { ctShowErr(e); }
}
async function ctAddRole(c) {
  try {
    const role = await promptDialog({title: "Agregar rol", label: "Rol (cliente, proveedor, empleado, otro)"});
    if (!role) return;
    await api("/erp/api/contacts/" + c.id + "/roles", {method: "POST", body: {role: role.trim().toLowerCase()}});
    await loadContacts();
    if (!$("#contactDetailSheet").classList.contains("hidden")) await ctOpenDetail(c.id);
  } catch (e) { ctShowErr(e); }
}
function ctOpenEdit(c) {
  const bodyHTML =
    '<form id="ctEditForm">'
    + '<label>Nombre<input name="name" required maxlength="160" value="' + esc(c.name || "") + '" autocomplete="off"></label>'
    + '<label>Tipo<select name="type"><option value="company"' + (c.type !== "person" ? " selected" : "") + '>Empresa</option><option value="person"' + (c.type === "person" ? " selected" : "") + '>Persona</option></select></label>'
    + '<label>Tipo de documento<select name="doc_type"><option value="">Sin documento</option>'
    + ["rnc", "cedula", "pasaporte", "otro"].map((t) => '<option value="' + t + '"' + (c.doc_type === t ? " selected" : "") + ">" + (t === "rnc" ? "RNC" : t === "cedula" ? "Cédula" : t === "pasaporte" ? "Pasaporte" : "Otro") + "</option>").join("")
    + "</select></label>"
    + '<label>Documento<input name="doc_number" maxlength="30" value="' + esc(c.doc_number || "") + '"></label>'
    + '<label>Correo<input name="email" type="email" maxlength="120" value="' + esc(c.email || "") + '"></label>'
    + '<label>Teléfono<input name="phone" maxlength="40" value="' + esc(c.phone || "") + '"></label>'
    + '<p class="form-err hidden" data-ct-edit-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-ct-edit-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-ct-edit-save>Guardar</button></div></form>';
  ERP.modal({
    title: "Editar contacto",
    bodyHTML: bodyHTML,
    size: "sm",
    onMount: (panel, close) => {
      const form = panel.querySelector("#ctEditForm");
      const errP = panel.querySelector("[data-ct-edit-err]");
      const saveBtn = panel.querySelector("[data-ct-edit-save]");
      const cancelBtn = panel.querySelector("[data-ct-edit-cancel]");
      if (cancelBtn) cancelBtn.addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        errP.classList.add("hidden");
        const fd = new FormData(form);
        const name = String(fd.get("name") || "").trim();
        if (!name) { errP.textContent = "El nombre es requerido."; errP.classList.remove("hidden"); return; }
        const body = {
          name: name, type: String(fd.get("type") || "company"),
          doc_type: String(fd.get("doc_type") || ""), doc_number: String(fd.get("doc_number") || "").trim(),
          email: String(fd.get("email") || "").trim(), phone: String(fd.get("phone") || "").trim(),
        };
        ERP.setBtnLoading(saveBtn, true, "Guardando…");
        try {
          await api("/erp/api/contacts/" + c.id, {method: "PATCH", body: body});
          ERP.setBtnLoading(saveBtn, false);
          close(true);
          toast("Contacto actualizado.");
          await loadContacts();
          if (!$("#contactDetailSheet").classList.contains("hidden")) await ctOpenDetail(c.id);
        } catch (err) {
          ERP.setBtnLoading(saveBtn, false);
          errP.textContent = err && err.message ? err.message : String(err);
          errP.classList.remove("hidden");
        }
      });
    },
  });
}
function ctOpenRowMenu(anchor, c) {
  const items = [
    {label: "Editar", onClick: () => ctOpenEdit(c)},
    {label: "+ Agregar rol", onClick: () => ctAddRole(c)},
    {label: "Ver detalle", onClick: () => ctOpenDetail(c.id).catch((e) => ctShowErr(e))},
  ];
  if (ctIsAdmin()) {
    items.push({label: c.active ? "Desactivar" : "Activar", danger: c.active, onClick: () => ctToggleActive(c)});
  }
  ERP.menu(anchor, items);
}
function bindContactButtons(box) {
  box.querySelectorAll("[data-ct-detail]").forEach((b) => b.addEventListener("click", async () => {
    try { await ctOpenDetail(b.dataset.ctDetail); } catch (e) { ctShowErr(e); }
  }));
  box.querySelectorAll("[data-ct-menu]").forEach((b) => b.addEventListener("click", () => {
    const c = ctRowsById[b.dataset.ctMenu];
    if (c) ctOpenRowMenu(b, c);
  }));
}
$("#ctSearch").addEventListener("input", () => { ctPage = 1; loadContacts().catch((e) => ctShowErr(e)); });
$("#btnNewContact").addEventListener("click", () => { ctShowErr(null, {sheetErr: "#ctSheetErr"}); openSheet("contactSheet"); });
$("#btnCancelContact").addEventListener("click", () => closeSheet("contactSheet"));
$("#contactCreateForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("#btnCreateContact");
  const errP = $("#ctSheetErr");
  if (errP) { errP.classList.add("hidden"); errP.textContent = ""; }
  try {
    const body = {
      name: $("#ctName").value.trim(), type: $("#ctType").value,
      doc_type: $("#ctDocType").value, doc_number: $("#ctDoc").value.trim(),
      roles: [$("#ctRole").value], email: $("#ctEmail").value.trim(), phone: $("#ctPhone").value.trim(),
    };
    const regime = $("#ctRegime").value.trim();
    if (regime || body.doc_number) body.tax_profile = {regime: regime, rnc_cedula: body.doc_number};
    ERP.setBtnLoading(btn, true, "Creando…");
    await api("/erp/api/contacts", {method: "POST", body});
    ERP.setBtnLoading(btn, false);
    e.target.reset();
    closeSheet("contactSheet");
    ctPage = 1;
    await loadContacts();
    toast("Contacto creado.", {type: "success"});
  } catch (err) {
    ERP.setBtnLoading(btn, false);
    if (errP) { errP.textContent = err && err.message ? err.message : String(err); errP.classList.remove("hidden"); }
    else ctShowErr(err);
  }
});
function ctSetFilter(role) {
  ctFilter = role;
  ctPage = 1;
  loadContacts().catch((e) => ctShowErr(e));
}
function ctInitPagers() {
  document.querySelectorAll("[data-ct-pager]").forEach((el) => {
    const f = el.getAttribute("data-ct-pager") || "";
    if (!ERP.paginator) return;
    ctPagers[f] = ERP.paginator(el, {
      page: 1, total: 0, pageSize: CT_LIMIT,
      onChange: (p) => {
        if (ctFilter !== f) return;
        ctPage = p;
        loadContacts().catch((e) => ctShowErr(e));
      },
    });
  });
}
(async function initContactos() {
  try {
    const r = await api("/erp/api/me");
    me = r.user;
    if (me) $("#btnAvatar").textContent = ((me.name || me.username || "?").trim().charAt(0) || "?").toUpperCase();
  } catch (e) {
    location.href = "/erp/"; return;
  }
  ctInitPagers();
  const roleForTab = (id) => id === "clientes" ? "cliente" : id === "proveedores" ? "proveedor" : "";
  let ctTabReady = false;
  ERP.initModuleTabs({
    tabs: [
      {id: "todos", label: "Todos", icon: "users", go: () => ctSetFilter("")},
      {id: "clientes", label: "Clientes", icon: "users", go: () => ctSetFilter("cliente")},
      {id: "proveedores", label: "Proveedores", icon: "receipt", go: () => ctSetFilter("proveedor")},
    ],
    /* `.seg` conmuta paneles via onTab (go solo aplica a la tabbar inferior). */
    onTab: (id) => {
      const role = roleForTab(id);
      if (!ctTabReady || role !== ctFilter) { ctTabReady = true; ctSetFilter(role); }
    },
  });
  const accion = new URLSearchParams(location.search).get("accion") || "";
  if (accion === "clientes") setTimeout(() => { ERP.setActiveTab ? ERP.setActiveTab("clientes") : ctSetFilter("cliente"); }, 150);
  else if (accion === "proveedores") setTimeout(() => { ERP.setActiveTab ? ERP.setActiveTab("proveedores") : ctSetFilter("proveedor"); }, 150);
  else if (accion === "nuevo") setTimeout(() => $("#btnNewContact").click(), 350);
  if (!ctTabReady) { ctTabReady = true; await loadContacts().catch((e) => ctShowErr(e)); }
})();
window.__erpMount = () => { loadContacts().catch(() => {}); };
