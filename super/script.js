/* Panel de la plataforma (SaaS): empresas, planes, suscripciones y metricas.
   Separado del ERP (/erp/): aqui solo entra el super-admin. */
function $(sel, root) { return (root || document).querySelector(sel); }
function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }
function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
    return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c];
  });
}
function money(cents, cur) {
  return (cur || "RD$") + " " + ((cents || 0) / 100).toLocaleString("es-DO", {minimumFractionDigits: 2, maximumFractionDigits: 2});
}
function d10(iso) { return iso ? String(iso).slice(0, 10) : "—"; }
function toast(msg, isErr) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.toggle("err", !!isErr);
  t.classList.remove("hidden");
  clearTimeout(toast._t);
  toast._t = setTimeout(function () { t.classList.add("hidden"); }, 3200);
}
async function api(path, opts) {
  opts = opts || {};
  $("#loadingBar").classList.remove("hidden");
  try {
    const r = await fetch(path, {
      method: opts.method || "GET",
      headers: opts.body ? {"Content-Type": "application/json"} : undefined,
      body: opts.body ? JSON.stringify(opts.body) : undefined
    });
    const txt = await r.text();
    let j = {};
    try { j = JSON.parse(txt || "{}"); } catch (e) { j = {}; }
    if (!r.ok) throw new Error(j.error || ("Error " + r.status));
    return j;
  } finally {
    $("#loadingBar").classList.add("hidden");
  }
}
const STATUS_LABEL = {trial: "Prueba", active: "Activa", past_due: "Pago pendiente", canceled: "Cancelada", expired: "Vencida"};
function statusBadge(st) {
  const cls = st === "active" ? "badge-paid" : (st === "trial" ? "badge-submitted" : (st === "past_due" || st === "canceled" || st === "expired" ? "badge-danger" : "badge-draft"));
  return '<span class="badge ' + cls + '">' + esc(STATUS_LABEL[st] || st || "Sin suscripción") + "</span>";
}
function subEnd(sub) {
  if (!sub) return "";
  if (sub.status === "trial" && sub.trial_end) return "prueba hasta " + d10(sub.trial_end);
  if (sub.period_end) return "vence " + d10(sub.period_end);
  return "sin vencimiento";
}

let me = null, plans = [], companies = [], subscriptions = [], stats = null, auditEvents = [];

function fillPlanSelect(sel, includeEmpty) {
  const cur = sel.value;
  sel.innerHTML = (includeEmpty ? '<option value="">— Sin plan —</option>' : "") +
    plans.filter(function (p) { return p.active; }).map(function (p) {
      return '<option value="' + esc(p.id) + '">' + esc(p.name) + " · " + esc(money(p.price_cents, p.currency)) + "/mes</option>";
    }).join("");
  if (cur) sel.value = cur;
}
function renderKPIs() {
  const t = stats.totals;
  const st = stats.by_status || {};
  const kpis = [
    ["Empresas", t.companies, t.active_companies + " activas"],
    ["En prueba", st.trial || 0, (st.active || 0) + " activas"],
    ["Usuarios", t.users, t.active_users + " activos"],
    ["MRR", money(t.mrr_cents), "ingreso mensual recurrente"],
    ["Visitas (30 días)", t.visits_30d, t.unique_ips_30d + " IPs únicas · hoy " + t.visits_today],
    ["Conversión", t.trial_conv_pct + "%", "clic a «Acceder» " + t.ctr_pct + "%"],
  ];
  $("#kpis").innerHTML = kpis.map(function (k) {
    return '<div class="kpi"><div class="k-label">' + esc(k[0]) + '</div><div class="k-value">' + esc(k[1]) + '</div><div class="k-sub">' + esc(k[2]) + "</div></div>";
  }).join("");
  const max = Math.max.apply(null, stats.visits_by_day.map(function (d) { return d.count; }).concat([1]));
  $("#visitBars").innerHTML = stats.visits_by_day.map(function (d) {
    const h = Math.max(3, Math.round(100 * d.count / max));
    return '<div class="bar-wrap" title="' + esc(d.day) + ": " + d.count + '"><div class="bar" style="height:' + h + '%"></div><div class="bar-day">' + esc(d.day.slice(8)) + "</div></div>";
  }).join("");
  $("#convLine").textContent = t.visits + " visitas en total · " + t.cta_clicks + " clics en «Acceder» (" + t.ctr_pct + "%) · " + t.companies_created + " empresas creadas (" + t.trial_conv_pct + "%).";
  const parts = Object.keys(STATUS_LABEL).map(function (s) {
    return STATUS_LABEL[s] + ": <strong>" + (st[s] || 0) + "</strong>";
  }).join(" · ");
  const planParts = (stats.by_plan || []).map(function (p) { return esc(p.plan) + ": " + p.count; }).join(" · ");
  $("#statusList").innerHTML = '<p style="line-height:1.9">' + parts + (planParts ? "<br>" + planParts : "") +
    "</p>" + (stats.recent_events && stats.recent_events.length ? "" : "");
}
function renderCompanies() {
  const box = $("#companyList");
  box.innerHTML = companies.length ? companies.map(function (c) {
    const sub = c.subscription;
    return '<div class="row-item"><div class="row-main"><div class="row-name">' + esc(c.name) +
      (c.active ? '<span class="badge badge-paid">activa</span>' : '<span class="badge badge-danger">desactivada</span>') +
      (sub ? statusBadge(sub.status) : '<span class="badge badge-draft">sin suscripción</span>') +
      '</div><div class="row-meta"><code>' + esc(c.slug) + "</code> · " + c.users + " usuario(s) · " +
      esc(sub ? (sub.plan_name || "Plan") + " · " + subEnd(sub) : "sin plan") + " · creada " + d10(c.created_at) + "</div></div>" +
      '<button type="button" class="btn-mini" data-co-sub="' + esc(c.id) + '">Suscripción</button>' +
      '<button type="button" class="btn-mini danger" data-co-toggle="' + esc(c.id) + '">' + (c.active ? "Desactivar" : "Activar") + "</button></div>";
  }).join("") : '<p class="hint">Sin empresas todavía.</p>';
  $$("[data-co-toggle]", box).forEach(function (b) {
    b.addEventListener("click", async function () {
      const c = companies.find(function (x) { return x.id === b.dataset.coToggle; });
      if (!c) return;
      try {
        await api("/api/companies/" + c.id, {method: "PATCH", body: {active: !c.active}});
        toast(c.active ? "Empresa desactivada: sus usuarios ya no pueden entrar." : "Empresa activada.");
        loadAll();
      } catch (e) { toast(e.message, true); }
    });
  });
  $$("[data-co-sub]", box).forEach(function (b) {
    b.addEventListener("click", function () {
      $("#subCompany").value = b.dataset.coSub;
      renderSubCurrent();
      $("#subCompany").scrollIntoView({behavior: "smooth", block: "center"});
    });
  });
  const sel = $("#subCompany");
  const cur = sel.value;
  sel.innerHTML = companies.map(function (c) { return '<option value="' + esc(c.id) + '">' + esc(c.name) + "</option>"; }).join("");
  if (cur) sel.value = cur;
  renderSubCurrent();
}
function renderSubCurrent() {
  const c = companies.find(function (x) { return x.id === $("#subCompany").value; });
  if (!c) { $("#subCurrent").textContent = ""; return; }
  const sub = c.subscription;
  $("#subCurrent").textContent = sub
    ? "Ahora: " + (sub.plan_name || "—") + " · " + (STATUS_LABEL[sub.status] || sub.status) + " · " + subEnd(sub) + ". Al asignar una nueva, esta queda reemplazada."
    : "Esta empresa no tiene suscripción (acceso libre por ahora). Asignarle una de prueba o activa.";
  if (sub) { $("#subPlan").value = sub.plan_id || $("#subPlan").value; $("#subStatus").value = sub.status || "active"; }
}
function renderPlans() {
  const box = $("#planList");
  box.innerHTML = plans.length ? plans.map(function (p) {
    const n = subscriptionsCurrentCount(p.id);
    return '<div class="row-item"><div class="row-main"><div class="row-name">' + esc(p.name) +
      (p.active ? '<span class="badge badge-paid">activo</span>' : '<span class="badge badge-draft">inactivo</span>') +
      '</div><div class="row-meta">' + esc(money(p.price_cents, p.currency)) + "/mes · hasta " + (p.max_users ? p.max_users + " usuarios" : "sin límite") +
      " · " + n + " empresa(s) · " + esc(p.description || "") + "</div></div>" +
      '<button type="button" class="btn-mini" data-plan-price="' + esc(p.id) + '">Precio</button>' +
      '<button type="button" class="btn-mini danger" data-plan-toggle="' + esc(p.id) + '">' + (p.active ? "Desactivar" : "Activar") + "</button></div>";
  }).join("") : '<p class="hint">Sin planes.</p>';
  $$("[data-plan-toggle]", box).forEach(function (b) {
    b.addEventListener("click", async function () {
      const p = plans.find(function (x) { return x.id === b.dataset.planToggle; });
      if (!p) return;
      try { await api("/api/super/plans/" + p.id, {method: "PATCH", body: {active: !p.active}}); toast("Plan actualizado."); loadAll(); }
      catch (e) { toast(e.message, true); }
    });
  });
  $$("[data-plan-price]", box).forEach(function (b) {
    b.addEventListener("click", async function () {
      const p = plans.find(function (x) { return x.id === b.dataset.planPrice; });
      if (!p) return;
      const v = prompt("Precio mensual en RD$ para «" + p.name + "»:", String(p.price));
      if (v === null) return;
      const n = parseFloat(v);
      if (isNaN(n) || n < 0) { toast("Precio inválido.", true); return; }
      try { await api("/api/super/plans/" + p.id, {method: "PATCH", body: {price: n}}); toast("Precio actualizado."); loadAll(); }
      catch (e) { toast(e.message, true); }
    });
  });
}
function subscriptionsCurrentCount(planId) {
  const seen = {};
  subscriptions.forEach(function (s) { if (!seen[s.company_id]) { seen[s.company_id] = s; } });
  return Object.keys(seen).filter(function (cid) { return seen[cid].plan_id === planId; }).length;
}
function renderSubscriptions() {
  const box = $("#subList");
  box.innerHTML = subscriptions.length ? subscriptions.slice(0, 15).map(function (s) {
    return '<div class="row-item"><div class="row-main"><div class="row-name">' + esc(s.company_name || s.company_id) +
      (s.id === currentSubId(s.company_id) ? ' <span class="badge badge-paid">vigente</span>' : "") + " " + statusBadge(s.status) +
      '</div><div class="row-meta">' + esc(s.plan_name || "") + " · " + esc(subEnd(s)) + " · " + d10(s.created_at) + "</div></div>" +
      '<button type="button" class="btn-mini" data-sub-extend="' + esc(s.id) + '">+30 días</button>' +
      '<button type="button" class="btn-mini danger" data-sub-cancel="' + esc(s.id) + '">Cancelar</button></div>';
  }).join("") : '<p class="hint">Sin suscripciones todavía.</p>';
  $$("[data-sub-extend]", box).forEach(function (b) {
    b.addEventListener("click", async function () {
      try { await api("/api/super/subscriptions/" + b.dataset.subExtend, {method: "PATCH", body: {extend_days: 30}}); toast("Suscripción extendida 30 días."); loadAll(); }
      catch (e) { toast(e.message, true); }
    });
  });
  $$("[data-sub-cancel]", box).forEach(function (b) {
    b.addEventListener("click", async function () {
      if (!confirm("¿Cancelar esta suscripción? La empresa perderá acceso al vencer su periodo (y de inmediato si era la vigente con estado cancelada).")) return;
      try { await api("/api/super/subscriptions/" + b.dataset.subCancel, {method: "PATCH", body: {status: "canceled"}}); toast("Suscripción cancelada."); loadAll(); }
      catch (e) { toast(e.message, true); }
    });
  });
}
function currentSubId(companyId) {
  const s = subscriptions.find(function (x) { return x.company_id === companyId; });
  return s ? s.id : "";
}
function renderEvents() {
  const evs = stats && stats.recent_events ? stats.recent_events : [];
  const label = {visit: "Visita a la landing", cta: "Clic «Acceder»", company_created: "Empresa creada"};
  $("#eventList").innerHTML = evs.length ? evs.map(function (e) {
    return '<div class="row-item"><div class="row-main"><div class="row-name" style="font-size:14px">' + esc(label[e.kind] || e.kind) +
      '</div><div class="row-meta">' + esc(e.created_at || "") + (e.ip ? " · " + esc(e.ip) : "") + (e.company_id ? " · empresa " + esc(e.company_id) : "") + "</div></div></div>";
  }).join("") : '<p class="hint">Sin eventos todavía. Entra a la landing (/) para registrar la primera visita.</p>';
}
function renderAudit() {
  const box = $("#auditList");
  if (!box) return;
  box.innerHTML = auditEvents.length ? auditEvents.map(function (e) {
    return '<div class="row-item"><div class="row-main"><div class="row-name" style="font-size:14px">' + esc(e.action) +
      '</div><div class="row-meta">' + esc(e.actor || "—") + " · " + esc(e.company_name || e.company_id || "plataforma") +
      (e.resource ? " · " + esc(e.resource) : "") + " · " + esc((e.created_at || "").replace("T", " ").slice(0, 16)) + "</div></div></div>";
  }).join("") : '<p class="hint">Sin eventos de auditoría todavía.</p>';
}
async function loadAll() {
  const r = await Promise.all([
    api("/api/super/stats"),
    api("/api/super/plans"),
    api("/api/companies"),
    api("/api/super/subscriptions"),
    api("/api/super/audit?limit=30"),
  ]);
  stats = r[0]; plans = r[1].plans || []; companies = r[2].companies || []; subscriptions = r[3].subscriptions || []; auditEvents = r[4].events || [];
  renderKPIs();
  renderCompanies();
  renderPlans();
  renderSubscriptions();
  renderEvents();
  renderAudit();
  fillPlanSelect($("#ncPlan"), false);
  fillPlanSelect($("#subPlan"), false);
}
$("#subCompany").addEventListener("change", renderSubCurrent);
$("#btnRefresh").addEventListener("click", function () { loadAll().catch(function (e) { toast(e.message, true); }); });
$("#createCompanyForm").addEventListener("submit", async function (e) {
  e.preventDefault();
  try {
    const r = await api("/api/companies", {method: "POST", body: {
      name: $("#ncName").value.trim(),
      plan_id: $("#ncPlan").value,
      trial_days: parseInt($("#ncTrialDays").value || "14", 10)
    }});
    e.target.reset();
    $("#ncTrialDays").value = "14";
    toast("Empresa creada en prueba: " + ((r.company && r.company.name) || ""));
    loadAll();
  } catch (err) { toast(err.message, true); }
});
$("#createPlanForm").addEventListener("submit", async function (e) {
  e.preventDefault();
  try {
    await api("/api/super/plans", {method: "POST", body: {
      name: $("#npName").value.trim(),
      price: parseFloat($("#npPrice").value || "0"),
      max_users: parseInt($("#npMax").value || "0", 10)
    }});
    e.target.reset();
    toast("Plan creado.");
    loadAll();
  } catch (err) { toast(err.message, true); }
});
$("#subForm").addEventListener("submit", async function (e) {
  e.preventDefault();
  const status = $("#subStatus").value;
  const days = parseInt($("#subDays").value || "0", 10);
  try {
    await api("/api/super/subscriptions", {method: "POST", body: {
      company_id: $("#subCompany").value,
      plan_id: $("#subPlan").value,
      status: status,
      trial_days: status === "trial" ? days : 0,
      period_days: status !== "trial" ? days : 0
    }});
    toast("Suscripción asignada.");
    loadAll();
  } catch (err) { toast(err.message, true); }
});

(async function init() {
  try {
    const r = await api("/erp/api/me");
    me = r.user;
    if (!me || !me.is_super) throw new Error("not-super");
  } catch (e) {
    $("#denyView").classList.remove("hidden");
    if (e && e.message && e.message !== "not-super") $("#denyMsg").textContent = "Necesitas iniciar sesión en el ERP con una cuenta súper-admin. (" + e.message + ")";
    return;
  }
  $("#denyView").classList.add("hidden");
  $("#mainView").classList.remove("hidden");
  loadAll().catch(function (e) { toast(e.message, true); });
})();
