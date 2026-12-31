/* Contactos (Etapa 3): modulo principal del ERP.
   La fuente de datos es la API del nucleo (/api/contacts/*): este modulo no
   duplica tablas ni logica; presenta Todas las vistas (todos/clientes/
   proveedores son filtros por rol sobre la MISMA entidad Contacto). */
let me = null;
let ctFilter = "";
let ctOffset = 0;
const CT_LIMIT = 50;
let ctTotal = 0;

function ctIsAdmin() { return !!(me && (me.role === "admin" || me.is_super)); }
function ctShowErr(e) {
  const p = $("#ctErr");
  if (p) { p.textContent = e && e.message ? e.message : String(e || ""); p.classList.toggle("hidden", !e); }
  if (e) toast(e.message || String(e), true);
}
function ctBadges(c) {
  return (c.roles || []).map((r) =>
    '<span class="badge">' + esc(r)
    + ' <button type="button" class="btn-mini" data-ct-delrole="' + c.id + ":" + esc(r) + '" title="Quitar rol">×</button></span>').join(" ")
    + (c.active ? "" : ' <span class="badge">inactivo</span>');
}
function ctActiveContainer() {
  return ctFilter === "cliente" ? $("#contactListClientes")
    : ctFilter === "proveedor" ? $("#contactListProveedores")
    : $("#contactList");
}
function ctActivePanel() {
  return ctFilter === "cliente" ? "clientes" : ctFilter === "proveedor" ? "proveedores" : "todos";
}
async function loadContacts() {
  ctShowErr(null);
  const q = ($("#ctSearch").value || "").trim();
  const params = new URLSearchParams({limit: String(CT_LIMIT), offset: String(ctOffset)});
  if (q) params.set("q", q);
  if (ctFilter) params.set("role", ctFilter);
  const r = await api("/erp/api/contacts?" + params.toString());
  ctTotal = (r.pagination || {}).total || 0;
  const admin = ctIsAdmin();
  const box = ctActiveContainer();
  const typeLabel = (t) => t === "person" ? "Persona" : "Empresa";
  box.innerHTML = (r.contacts || []).map((c) =>
    '<div class="user-row"><div class="user-main"><div class="user-name">' + esc(c.name) + " " + ctBadges(c)
    + '</div><div class="user-meta">' + typeLabel(c.type)
    + (c.doc_number ? " · " + esc((c.doc_type || "doc").toUpperCase()) + " " + esc(c.doc_number) : "")
    + (c.email ? " · " + esc(c.email) : "") + (c.phone ? " · " + esc(c.phone) : "")
    + '</div><div class="ct-detail hidden" id="ctd-' + c.id + '"></div></div>'
    + '<button type="button" class="btn-mini" data-ct-detail="' + c.id + '">Detalle</button>'
    + '<button type="button" class="btn-mini" data-ct-edit="' + c.id + '">Editar</button>'
    + '<button type="button" class="btn-mini" data-ct-role="' + c.id + '">+ Rol</button>'
    + (admin ? '<button type="button" class="btn-mini" data-ct-active="' + c.id + '">' + (c.active ? "Desactivar" : "Activar") + "</button>" : "")
    + "</div>").join("") || '<p class="hint">Sin contactos en esta vista.</p>';
  const panel = document.querySelector('[data-tab-panel="' + ctActivePanel() + '"]');
  const info = panel ? panel.querySelector(".ct-page-info") : null;
  if (info) info.textContent = ctTotal ? (ctOffset + 1) + "–" + Math.min(ctOffset + CT_LIMIT, ctTotal) + " de " + ctTotal : "";
  bindContactButtons(box);
  const wanted = new URLSearchParams(location.search).get("contacto");
  if (wanted) {
    const btn = box.querySelector('[data-ct-detail="' + wanted + '"]');
    if (btn) btn.click();
  }
}
function bindContactButtons(box) {
  box.querySelectorAll("[data-ct-detail]").forEach((b) => b.addEventListener("click", async () => {
    const panel = $("#ctd-" + b.dataset.ctDetail);
    if (!panel.classList.contains("hidden")) { panel.classList.add("hidden"); return; }
    try {
      const d = (await api("/erp/api/contacts/" + b.dataset.ctDetail)).contact;
      const tp = d.tax_profile || {};
      panel.innerHTML =
        "<div><strong>Direcciones</strong>"
        + (d.addresses.map((a) => '<div class="user-meta">' + esc(a.kind) + ": " + esc([a.line1, a.city, a.country].filter(Boolean).join(", ")) + (a.is_default ? " · predeterminada (tipo)" : "") + "</div>").join("") || '<p class="hint">Sin direcciones.</p>')
        + '<div class="row-2"><label>Tipo<select id="cta-kind-' + d.id + '"><option value="fiscal">Fiscal</option><option value="entrega">Entrega</option><option value="fisica">Física</option></select></label>'
        + '<label>Dirección<input id="cta-line1-' + d.id + '" maxlength="200"></label></div>'
        + '<label class="check-row"><input type="checkbox" id="cta-def-' + d.id + '"><span>Predeterminada de este tipo</span></label>'
        + '<button type="button" class="btn-mini" data-cta-add="' + d.id + '">Agregar dirección</button></div>'
        + "<div><strong>Personas de contacto</strong>"
        + (d.persons.map((p) => '<div class="user-meta">' + esc(p.name) + (p.job_title ? " · " + esc(p.job_title) : "") + (p.is_primary ? " · <strong>principal</strong>" : "") + (p.active ? "" : " · inactiva") + "</div>").join("") || '<p class="hint">Sin personas.</p>')
        + '<div class="row-2"><label>Nombre<input id="ctp-name-' + d.id + '" maxlength="120"></label>'
        + '<label>Cargo<input id="ctp-title-' + d.id + '" maxlength="80"></label></div>'
        + '<label class="check-row"><input type="checkbox" id="ctp-primary-' + d.id + '"><span>Persona principal</span></label>'
        + '<button type="button" class="btn-mini" data-ctp-add="' + d.id + '">Agregar persona</button></div>'
        + "<div><strong>Perfil fiscal (tercero)</strong>"
        + '<div class="row-2"><label>RNC/cédula<input id="cttp-rnc-' + d.id + '" maxlength="20" value="' + esc(tp.rnc_cedula || "") + '"></label>'
        + '<label>Régimen<input id="cttp-regime-' + d.id + '" maxlength="60" value="' + esc(tp.regime || "") + '"></label></div>'
        + '<label class="check-row"><input type="checkbox" id="cttp-wa-' + d.id + '"' + (tp.withholding_agent ? " checked" : "") + '><span>Agente de retención</span></label>'
        + '<button type="button" class="btn-mini" data-cttp-save="' + d.id + '">Guardar perfil fiscal</button></div>';
      panel.classList.remove("hidden");
      panel.querySelector("[data-cta-add]").addEventListener("click", async () => {
        try {
          await api("/erp/api/contacts/" + d.id + "/addresses", {method: "POST", body: {kind: $("#cta-kind-" + d.id).value, line1: $("#cta-line1-" + d.id).value.trim(), is_default: $("#cta-def-" + d.id).checked}});
          panel.classList.add("hidden"); await loadContacts();
        } catch (e) { ctShowErr(e); }
      });
      panel.querySelector("[data-ctp-add]").addEventListener("click", async () => {
        try {
          await api("/erp/api/contacts/" + d.id + "/persons", {method: "POST", body: {name: $("#ctp-name-" + d.id).value.trim(), job_title: $("#ctp-title-" + d.id).value.trim(), is_primary: $("#ctp-primary-" + d.id).checked}});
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
      const tp = await promptDialog({title: "Editar contacto", label: "Tipo (person / company)", value: c.type || "company"});
      if (tp === null) return;
      const dc = await promptDialog({title: "Editar contacto", label: "Documento (RNC/cédula)", value: c.doc_number || ""});
      if (dc === null) return;
      const em = await promptDialog({title: "Editar contacto", label: "Correo", value: c.email || ""});
      if (em === null) return;
      const body = {name: nm, email: em, type: tp.trim().toLowerCase()};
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
      const parts = b.dataset.ctDelrole.split(":");
      await api("/erp/api/contacts/" + parts[0] + "/roles/" + parts[1], {method: "DELETE"});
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
document.querySelectorAll("[data-ct-prev]").forEach((b) => b.addEventListener("click", async () => {
  ctOffset = Math.max(0, ctOffset - CT_LIMIT);
  await loadContacts().catch((e) => ctShowErr(e));
}));
document.querySelectorAll("[data-ct-next]").forEach((b) => b.addEventListener("click", async () => {
  if (ctOffset + CT_LIMIT < ctTotal) ctOffset += CT_LIMIT;
  await loadContacts().catch((e) => ctShowErr(e));
}));
$("#ctSearch").addEventListener("input", () => { ctOffset = 0; loadContacts().catch((e) => ctShowErr(e)); });
$("#btnNewContact").addEventListener("click", () => {
  $("#contactFormCard").classList.remove("hidden");
  $("#ctName").focus();
});
$("#btnCancelContact").addEventListener("click", () => $("#contactFormCard").classList.add("hidden"));
$("#contactCreateForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const body = {
      name: $("#ctName").value.trim(), type: $("#ctType").value,
      doc_type: $("#ctDocType").value, doc_number: $("#ctDoc").value.trim(),
      roles: [$("#ctRole").value], email: $("#ctEmail").value.trim(), phone: $("#ctPhone").value.trim(),
    };
    const regime = $("#ctRegime").value.trim();
    if (regime || body.doc_number) body.tax_profile = {regime: regime, rnc_cedula: body.doc_number};
    await api("/erp/api/contacts", {method: "POST", body});
    e.target.reset();
    $("#contactFormCard").classList.add("hidden");
    ctOffset = 0;
    await loadContacts();
    toast("Contacto creado.");
  } catch (err) { ctShowErr(err); }
});
function ctSetFilter(role) {
  ctFilter = role;
  ctOffset = 0;
  loadContacts().catch((e) => ctShowErr(e));
}
(async function initContactos() {
  try {
    const r = await api("/erp/api/me");
    me = r.user;
    if (me) $("#btnAvatar").textContent = ((me.name || me.username || "?").trim().charAt(0) || "?").toUpperCase();
  } catch (e) {
    location.href = "/erp/"; return;
  }
  ERP.initModuleTabs({
    tabs: [
      {id: "todos", label: "Todos", icon: "users", go: () => ctSetFilter("")},
      {id: "clientes", label: "Clientes", icon: "users", go: () => ctSetFilter("cliente")},
      {id: "proveedores", label: "Proveedores", icon: "receipt", go: () => ctSetFilter("proveedor")},
    ],
  });
  const accion = new URLSearchParams(location.search).get("accion") || "";
  if (accion === "clientes") setTimeout(() => { ctSetFilter("cliente"); ERP.setActiveTab && ERP.setActiveTab("clientes"); }, 150);
  else if (accion === "proveedores") setTimeout(() => { ctSetFilter("proveedor"); ERP.setActiveTab && ERP.setActiveTab("proveedores"); }, 150);
  else if (accion === "nuevo") setTimeout(() => $("#btnNewContact").click(), 350);
  await loadContacts().catch((e) => ctShowErr(e));
})();
window.__erpMount = () => { loadContacts().catch(() => {}); };
