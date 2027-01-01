/* Inventario (Etapa 5): modulo principal del ERP sobre el Design System.
   Las tablas y la API viven en el nucleo (/api/inventory/*): este modulo solo
   presenta existencias, movimientos, transferencias, reservas y conteos.
   El acceso operativo por almacen se valida en backend; la UI solo muestra
   los almacenes que la API devuelve como accesibles. */
let me = null;
let isAdmin = false;
let currentTab = "existencias";
let tabReady = false;
let warehousesCache = [];
let locationsCache = [];
let variantsCache = [];
let lookupsLoaded = false;
const IV_LIMIT = 25;
const pages = {existencias: 1, movimientos: 1, transferencias: 1, reservas: 1, conteos: 1};
const pagers = {};
const rows = {
  balances: {}, movements: {}, transfers: {}, reservations: {}, counts: {},
};
const IV_TYPE_LABELS = {
  in: "Entrada", out: "Salida", adjustment: "Ajuste", return: "Devolución",
  transfer_out: "Transferencia (salida)", transfer_in: "Transferencia (entrada)",
  count_adjustment: "Ajuste por conteo", reservation_out: "Consumo de reserva",
};
const IV_STATUS_LABELS = {active: "Activa", released: "Liberada", consumed: "Consumida"};
const IV_COUNT_STATUS_LABELS = {draft: "Borrador", closed: "Cerrado", cancelled: "Cancelado"};

function ivErr(e) { if (e) toast(e.message || String(e), true); }
function ivShowBanner(id, e, onRetry) {
  const b = $("#" + id);
  if (!b) return;
  if (!e) { b.classList.add("hidden"); b.innerHTML = ""; return; }
  const msg = e && e.message ? e.message : String(e || "");
  b.innerHTML = "<span>" + esc(msg) + '</span> <button type="button" class="btn-mini" data-retry>Reintentar</button>';
  b.classList.remove("hidden");
  const rb = b.querySelector("[data-retry]");
  if (rb && onRetry) rb.addEventListener("click", onRetry);
}
function ivInitials(name) {
  const words = String(name || "").trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "?";
  return words.slice(0, 2).map((w) => Array.from(w)[0] || "").join("").toUpperCase();
}
function ivUnit(unit) { return unit ? " " + unit : ""; }
function ivDate(iso) { return iso ? dmy(String(iso).slice(0, 10)) : "—"; }
function ivDateTime(iso) { return iso ? (dmy(String(iso).slice(0, 10)) + " " + String(iso).slice(11, 19)) : "—"; }
function ivTypeLabel(t) { return IV_TYPE_LABELS[t] || t || "—"; }
function ivStatusBadge(status) {
  const cls = status === "active" ? "info" : (status === "consumed" ? "success" : "badge-neutral");
  return '<span class="badge ' + cls + '">' + esc(IV_STATUS_LABELS[status] || status) + "</span>";
}
function ivCountBadge(status) {
  const cls = status === "draft" ? "warning" : (status === "closed" ? "success" : "badge-neutral");
  return '<span class="badge ' + cls + '">' + esc(IV_COUNT_STATUS_LABELS[status] || status) + "</span>";
}
function ivShowBannerRetry(id, loader) { return () => loader().catch(() => {}); }

async function ensureLookups(force) {
  if (lookupsLoaded && !force) return;
  const [wr, lr, vr] = await Promise.all([
    api("/erp/api/inventory/warehouses", {quiet: true}),
    api("/erp/api/inventory/locations", {quiet: true}),
    api("/erp/api/inventory/variants", {quiet: true}),
  ]);
  warehousesCache = wr.warehouses || [];
  locationsCache = lr.locations || [];
  variantsCache = vr.variants || [];
  fillWarehouseFilters();
  fillLocationFilters();
  updateOpsVisibility();
  lookupsLoaded = true;
}
function updateOpsVisibility() {
  const canOperate = warehousesCache.length > 0;
  document.querySelectorAll(".iv-op").forEach((el) => el.classList.toggle("hidden", !canOperate));
  document.querySelectorAll(".iv-admin").forEach((el) => el.classList.toggle("hidden", !isAdmin));
}
function warehouseOptions(selected, opts) {
  opts = opts || {};
  const list = opts.filter ? warehousesCache.filter(opts.filter) : warehousesCache;
  const head = opts.blank ? '<option value="">' + esc(opts.blank) + "</option>" : "";
  return head + list.map((w) => '<option value="' + esc(w.id) + '"' + (selected === w.id ? " selected" : "") + ">" +
    esc(w.name) + " (" + esc(w.code) + ")" + (w.branch_name ? " · " + esc(w.branch_name) : "") + "</option>").join("");
}
function fillWarehouseFilters() {
  const specs = [
    ["balWarehouseFilter", "Todos los almacenes"],
    ["movWarehouseFilter", "Todos los almacenes"],
    ["trfWarehouseFilter", "Todos los almacenes"],
    ["resWarehouseFilter", "Todos los almacenes"],
    ["cntWarehouseFilter", "Todos los almacenes"],
  ];
  specs.forEach(([id, blank]) => {
    const sel = $("#" + id);
    if (!sel) return;
    const cur = sel.value;
    sel.innerHTML = warehouseOptions(cur, {blank: blank});
    if (warehousesCache.some((w) => w.id === cur)) sel.value = cur;
  });
}
function fillLocationFilters() {
  const specs = [
    ["balLocationFilter", "balWarehouseFilter", "Todas las ubicaciones"],
    ["movLocationFilter", "movWarehouseFilter", "Todas las ubicaciones"],
    ["trfLocationFilter", "trfWarehouseFilter", "Todas las ubicaciones"],
    ["resLocationFilter", "resWarehouseFilter", "Todas las ubicaciones"],
  ];
  specs.forEach(([id, whId, blank]) => {
    const sel = $("#" + id);
    if (!sel) return;
    const wh = ($("#" + whId) && $("#" + whId).value) || "";
    const cur = sel.value;
    const list = locationsCache.filter((l) => !wh || l.warehouse_id === wh);
    sel.innerHTML = '<option value="">' + esc(blank) + "</option>" + list.map((l) =>
      '<option value="' + esc(l.id) + '"' + (l.id === cur ? " selected" : "") + ">" +
      esc(l.warehouse_name + " · " + l.name) + "</option>").join("");
    if (cur && list.some((l) => l.id === cur)) sel.value = cur; else sel.value = "";
  });
}
function locationOptions(selected, opts) {
  opts = opts || {};
  const head = '<option value="">' + esc(opts.blank || "Sin ubicación") + "</option>";
  return head + locationsCache.map((l) =>
    '<option value="' + esc(l.id) + '"' + (selected === l.id ? " selected" : "") + ">" +
    esc(l.warehouse_name + " · " + l.name) + "</option>").join("");
}
function variantOptions(selected, opts) {
  opts = opts || {};
  const head = opts.blank ? '<option value="">' + esc(opts.blank) + "</option>" : "";
  return head + variantsCache.map((v) => {
    const label = v.product_name + " · " + v.variant_name +
      (v.sku ? " (SKU " + v.sku + ")" : "") + " [" + v.unit_code + "]";
    return '<option value="' + esc(v.id) + '"' + (selected === v.id ? " selected" : "") + ">" + esc(label) + "</option>";
  }).join("");
}
function noWarehouseHtml() {
  return '<div class="empty"><p>No tienes acceso a almacenes activos.</p>' +
    '<p class="hint">Un administrador debe asignarte una sucursal y un almacén en Cuenta → Organización.</p></div>';
}
function skeletonHtml() {
  let h = "";
  for (let i = 0; i < 3; i++) h += '<div class="skel skel-card" aria-hidden="true" style="margin-bottom:8px;height:64px"></div>';
  return h;
}

/* ================= EXISTENCIAS ================= */
function balanceKey(b) {
  return b.variant_id + "|" + b.warehouse_id + "|" + (b.location_id || "");
}
function balanceRowHtml(b, aggregated) {
  const key = balanceKey(b) + (aggregated ? "|agg" : "");
  const meta = [b.warehouse_name];
  if (b.branch_name) meta.push(b.branch_name);
  if (aggregated) {
    meta.push((b.locations_count || 1) + " ubicación(es)");
  } else {
    meta.push(b.location_name || "Sin ubicación");
  }
  meta.push(b.variant_name || "Predeterminada");
  if (b.product_code) meta.push("Código " + b.product_code);
  if (b.variant_sku) meta.push("SKU " + b.variant_sku);
  const has = String(b.quantity) !== "0";
  return '<div class="item compact iv-item iv-bal-item" data-bal-row="' + esc(key) + '">'
    + '<button type="button" class="iv-open" data-bal-open="' + esc(key) + '" aria-label="Ver existencias de ' + esc(b.product_name) + '">'
    + '<span class="avatar iv-avatar" aria-hidden="true">' + esc(ivInitials(b.product_name)) + "</span>"
    + '<span class="item-main"><span class="item-title">' + esc(b.product_name) + "</span>"
    + '<span class="item-meta">' + meta.map((x) => "<span>" + esc(x) + "</span>").join('<span aria-hidden="true">·</span>') + "</span>"
    + '<span class="iv-submeta">Reservado ' + esc(b.reserved) + ivUnit(b.unit_code) + " · Disponible " + esc(b.available) + ivUnit(b.unit_code) + "</span></span></button>"
    + '<div class="item-side"><span class="iv-qty ' + (String(b.quantity).charAt(0) === "-" ? "neg" : "") + '">' + esc(b.quantity) + ivUnit(b.unit_code) + "</span>"
    + '<span class="badge ' + (has ? "success" : "badge-neutral") + '">' + (has ? "Con stock" : "Sin stock") + "</span>"
    + '<button type="button" class="icon-btn iv-more" data-bal-menu="' + esc(key) + '" aria-label="Acciones de ' + esc(b.product_name) + '" title="Acciones" aria-haspopup="menu">' + icon("moreVertical") + "</button>"
    + "</div></div>";
}
async function loadBalances() {
  ivShowBanner("balBanner", null);
  const box = $("#balList");
  if (!box) return;
  if (!box._loaded) box.innerHTML = skeletonHtml();
  try { await ensureLookups(false); } catch (e) {
    box.innerHTML = ""; box._loaded = true;
    ivShowBanner("balBanner", e, ivShowBannerRetry("balBanner", loadBalances)); return;
  }
  const params = new URLSearchParams({limit: String(IV_LIMIT), offset: String((pages.existencias - 1) * IV_LIMIT)});
  const q = ($("#balSearch").value || "").trim();
  const wh = $("#balWarehouseFilter").value || "";
  const loc = $("#balLocationFilter").value || "";
  const agg = $("#balAggregateFilter").value || "";
  if (q) params.set("q", q);
  if (wh) params.set("warehouse_id", wh);
  if (loc) params.set("location_id", loc);
  if (agg) params.set("aggregate", agg);
  let r;
  try { r = await api("/erp/api/inventory/balances?" + params.toString(), {quiet: true}); }
  catch (e) { box.innerHTML = ""; box._loaded = true; ivShowBanner("balBanner", e, ivShowBannerRetry("balBanner", loadBalances)); return; }
  box._loaded = true;
  if (!warehousesCache.length) {
    rows.balances = {};
    box.innerHTML = noWarehouseHtml();
    if (pagers.existencias) pagers.existencias.set(1, 0, IV_LIMIT);
    return;
  }
  const list = r.balances || [];
  const aggregated = !!r.aggregate;
  rows.balances = {};
  list.forEach((b) => { rows.balances[balanceKey(b) + (aggregated ? "|agg" : "")] = b; });
  if (!list.length) {
    const filtered = q || wh || loc || agg;
    box.innerHTML = '<div class="empty"><p>' + (filtered ? "Sin resultados con estos filtros." : "Aún no hay existencias registradas.") + "</p>"
      + (filtered ? '<p class="hint">Prueba con otro término o limpia los filtros.</p>' : '<p class="hint">Registra una entrada o movimiento para comenzar.</p>') + "</div>";
  } else {
    box.innerHTML = list.map((b) => balanceRowHtml(b, aggregated)).join("");
  }
  bindBalanceRows(box);
  if (pagers.existencias) pagers.existencias.set(pages.existencias, (r.pagination || {}).total || 0, IV_LIMIT);
}
function bindBalanceRows(box) {
  box.querySelectorAll("[data-bal-open]").forEach((b) => b.addEventListener("click", () => {
    const row = rows.balances[b.dataset.balOpen];
    if (row) openBalanceDetail(row);
  }));
  box.querySelectorAll("[data-bal-menu]").forEach((b) => b.addEventListener("click", () => {
    const row = rows.balances[b.dataset.balMenu];
    if (!row) return;
    const base = {variant_id: row.variant_id, warehouse_id: row.warehouse_id, location_id: row.location_id || ""};
    ERP.menu(b, [
      {label: "Ver detalle", onClick: () => openBalanceDetail(row)},
      {label: "Registrar entrada", onClick: () => openMovementModal(Object.assign({movement_type: "in"}, base))},
      {label: "Registrar salida", onClick: () => openMovementModal(Object.assign({movement_type: "out"}, base))},
      {label: "Ajuste de inventario", onClick: () => openMovementModal(Object.assign({movement_type: "adjustment"}, base))},
      {label: "Reservar", onClick: () => openReservationModal(base)},
      {label: "Ver movimientos", onClick: () => {
        const inp = $("#movSearch");
        if (inp) inp.value = row.product_name || "";
        pages.movimientos = 1;
        if (currentTab === "movimientos") loadMovements().catch(ivErr);
        else if (ERP.setActiveTab) ERP.setActiveTab("movimientos");
      }},
    ]);
  }));
}
function openBalanceDetail(b) {
  const body = '<dl class="iv-kv">'
    + "<dt>Producto</dt><dd>" + esc(b.product_name) + (b.product_code ? " · " + esc(b.product_code) : "") + "</dd>"
    + "<dt>Variante</dt><dd>" + esc(b.variant_name || "Predeterminada") + (b.variant_sku ? " · SKU " + esc(b.variant_sku) : "") + "</dd>"
    + "<dt>Almacén</dt><dd>" + esc(b.warehouse_name) + (b.branch_name ? " · " + esc(b.branch_name) : "") + "</dd>"
    + "<dt>Ubicación</dt><dd>" + esc(b.location_name || (b.locations_count ? "Consolidado (" + b.locations_count + " ubicaciones)" : "Sin ubicación")) + "</dd>"
    + '<dt>Existencia</dt><dd class="iv-mono">' + esc(b.quantity) + ivUnit(b.unit_code) + "</dd>"
    + '<dt>Reservado</dt><dd class="iv-mono">' + esc(b.reserved) + ivUnit(b.unit_code) + "</dd>"
    + '<dt>Disponible</dt><dd class="iv-mono">' + esc(b.available) + ivUnit(b.unit_code) + "</dd>"
    + "<dt>Actualizado</dt><dd>" + esc(ivDateTime(b.updated_at)) + "</dd></dl>";
  const actions = [];
  if (warehousesCache.length) {
    const base = {variant_id: b.variant_id, warehouse_id: b.warehouse_id, location_id: b.location_id || ""};
    actions.push({label: "Entrada", onClick: (close) => { close(null); setTimeout(() => openMovementModal(Object.assign({movement_type: "in"}, base)), 0); return false; }});
    actions.push({label: "Salida", onClick: (close) => { close(null); setTimeout(() => openMovementModal(Object.assign({movement_type: "out"}, base)), 0); return false; }});
  }
  actions.push({label: "Cerrar"});
  ERP.modal({title: "Existencias", bodyHTML: body, size: "sm", actions: actions});
}
async function verifyBalances() {
  try {
    const r = await api("/erp/api/inventory/balances/verify");
    if (r.ok) { toast("Saldos consistentes: " + r.movements_count + " movimiento(s), " + r.balances_count + " saldo(s)."); await loadBalances(); return; }
    const ok = await confirmDialog({title: "Saldos inconsistentes", message: "Se detectaron " + (r.discrepancies || []).length + " diferencia(s) entre movimientos y saldos guardados. ¿Reconstruir la proyección desde el historial?", confirmText: "Reconstruir", danger: true});
    if (!ok) return;
    const rr = await api("/erp/api/inventory/balances/rebuild", {method: "POST", body: {}});
    toast("Saldos reconstruidos desde movimientos.");
    await loadBalances();
    if (!rr) return;
  } catch (e) { ivErr(e); }
}

async function openInvSettingsModal() {
  let current = false;
  try { current = !!(await api("/erp/api/inventory/settings")).allow_negative_inventory; }
  catch (e) { ivErr(e); return; }
  const bodyHTML = '<form id="ivSettingsForm">'
    + '<label class="check-row"><input type="checkbox" name="allow_negative_inventory"' + (current ? " checked" : "") + '>'
    + '<span>Permitir inventario negativo</span></label>'
    + '<p class="hint">Por defecto está desactivado: las salidas, ajustes y transferencias que dejarían un saldo negativo se rechazan. Si se activa, se permiten esas operaciones para este tenant conservando movimientos, saldos exactos, reservas y auditoría. Los demás tenants mantienen su propia configuración.</p>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Guardar configuración</button></div></form>';
  ERP.modal({
    title: "Configuración de inventario", bodyHTML: bodyHTML, size: "sm",
    onMount: (panel, close) => {
      const form = panel.querySelector("#ivSettingsForm");
      const saveBtn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); setFormErr(panel, null);
        const val = form.querySelector('[name="allow_negative_inventory"]').checked;
        ERP.setBtnLoading(saveBtn, true, "Guardando…");
        try {
          await api("/erp/api/inventory/settings", {method: "PATCH", body: {allow_negative_inventory: val}});
          ERP.setBtnLoading(saveBtn, false); close(true);
          toast("Configuración de inventario guardada.");
        } catch (err) {
          ERP.setBtnLoading(saveBtn, false);
          setFormErr(panel, err && err.message ? err.message : String(err));
        }
      });
    },
  });
}

/* ================= MOVIMIENTOS ================= */
function movementRowHtml(m) {
  const meta = [m.warehouse_name, m.location_name || "Sin ubicación", m.variant_name || "Predeterminada"];
  if (m.variant_sku) meta.push("SKU " + m.variant_sku);
  meta.push(ivDateTime(m.created_at));
  const neg = String(m.quantity || "").charAt(0) === "-";
  const sub = [ivTypeLabel(m.movement_type), m.reason || "Sin motivo"];
  if (m.source_type && m.source_type !== "manual") sub.push("Origen: " + m.source_type);
  return '<div class="item compact iv-item iv-mov-item" data-mov-row="' + esc(m.id) + '">'
    + '<button type="button" class="iv-open" data-mov-open="' + esc(m.id) + '" aria-label="Ver movimiento de ' + esc(m.product_name) + '">'
    + '<span class="avatar iv-avatar" aria-hidden="true">' + icon("package") + "</span>"
    + '<span class="item-main"><span class="item-title">' + esc(m.product_name) + "</span>"
    + '<span class="item-meta">' + meta.map((x) => "<span>" + esc(x) + "</span>").join('<span aria-hidden="true">·</span>') + "</span>"
    + '<span class="iv-submeta">' + sub.map(esc).join(" · ") + "</span></span></button>"
    + '<div class="item-side"><span class="iv-qty ' + (neg ? "neg" : "pos") + '">' + esc(m.quantity) + ivUnit(m.unit_code) + "</span>"
    + '<span class="badge ' + (neg ? "warning" : "success") + '">' + esc(ivTypeLabel(m.movement_type)) + "</span>"
    + '<button type="button" class="icon-btn iv-more" data-mov-menu="' + esc(m.id) + '" aria-label="Acciones del movimiento" title="Acciones" aria-haspopup="menu">' + icon("moreVertical") + "</button>"
    + "</div></div>";
}
async function loadMovements() {
  ivShowBanner("movBanner", null);
  const box = $("#movList");
  if (!box) return;
  if (!box._loaded) box.innerHTML = skeletonHtml();
  try { await ensureLookups(false); } catch (e) {
    box.innerHTML = ""; box._loaded = true;
    ivShowBanner("movBanner", e, ivShowBannerRetry("movBanner", loadMovements)); return;
  }
  const params = new URLSearchParams({limit: String(IV_LIMIT), offset: String((pages.movimientos - 1) * IV_LIMIT)});
  const q = ($("#movSearch").value || "").trim();
  const wh = $("#movWarehouseFilter").value || "";
  const loc = $("#movLocationFilter").value || "";
  const tp = $("#movTypeFilter").value || "";
  if (q) params.set("q", q);
  if (wh) params.set("warehouse_id", wh);
  if (loc) params.set("location_id", loc);
  if (tp) params.set("movement_type", tp);
  let r;
  try { r = await api("/erp/api/inventory/movements?" + params.toString(), {quiet: true}); }
  catch (e) { box.innerHTML = ""; box._loaded = true; ivShowBanner("movBanner", e, ivShowBannerRetry("movBanner", loadMovements)); return; }
  box._loaded = true;
  if (!warehousesCache.length) {
    rows.movements = {};
    box.innerHTML = noWarehouseHtml();
    if (pagers.movimientos) pagers.movimientos.set(1, 0, IV_LIMIT);
    return;
  }
  const list = r.movements || [];
  rows.movements = {};
  list.forEach((m) => { rows.movements[m.id] = m; });
  if (!list.length) {
    const filtered = q || wh || loc || tp;
    box.innerHTML = '<div class="empty"><p>' + (filtered ? "Sin resultados con estos filtros." : "Aún no hay movimientos registrados.") + "</p></div>";
  } else box.innerHTML = list.map(movementRowHtml).join("");
  bindMovementRows(box);
  if (pagers.movimientos) pagers.movimientos.set(pages.movimientos, (r.pagination || {}).total || 0, IV_LIMIT);
}
function bindMovementRows(box) {
  box.querySelectorAll("[data-mov-open]").forEach((b) => b.addEventListener("click", () => {
    const m = rows.movements[b.dataset.movOpen];
    if (m) openMovementDetail(m);
  }));
  box.querySelectorAll("[data-mov-menu]").forEach((b) => b.addEventListener("click", () => {
    const m = rows.movements[b.dataset.movMenu];
    if (m) ERP.menu(b, [{label: "Ver detalle", onClick: () => openMovementDetail(m)}]);
  }));
}
function openMovementDetail(m) {
  const body = '<dl class="iv-kv">'
    + "<dt>Producto</dt><dd>" + esc(m.product_name) + (m.product_code ? " · " + esc(m.product_code) : "") + "</dd>"
    + "<dt>Variante</dt><dd>" + esc(m.variant_name || "Predeterminada") + (m.variant_sku ? " · SKU " + esc(m.variant_sku) : "") + "</dd>"
    + "<dt>Almacén</dt><dd>" + esc(m.warehouse_name) + "</dd>"
    + "<dt>Ubicación</dt><dd>" + esc(m.location_name || "Sin ubicación") + "</dd>"
    + "<dt>Tipo</dt><dd>" + esc(ivTypeLabel(m.movement_type)) + "</dd>"
    + '<dt>Cantidad</dt><dd class="iv-mono">' + esc(m.quantity) + ivUnit(m.unit_code) + "</dd>"
    + "<dt>Motivo</dt><dd>" + esc(m.reason || "—") + "</dd>"
    + "<dt>Origen</dt><dd>" + esc(m.source_type || "manual") + (m.source_id ? " · " + esc(m.source_id) : "") + "</dd>"
    + (m.lot_code ? "<dt>Lote</dt><dd>" + esc(m.lot_code) + "</dd>" : "")
    + (m.serial_code ? "<dt>Serie</dt><dd>" + esc(m.serial_code) + "</dd>" : "")
    + "<dt>Fecha</dt><dd>" + esc(ivDateTime(m.created_at)) + "</dd></dl>"
    + '<p class="hint">Los movimientos son inmutables: una corrección se registra como contramovimiento.</p>';
  ERP.modal({title: "Movimiento de inventario", bodyHTML: body, size: "sm", actions: [{label: "Cerrar"}]});
}

/* ================= TRANSFERENCIAS ================= */
function ivTransferBadge(status) {
  if (status === "confirmed") return '<span class="badge success">Confirmada</span>';
  if (status === "cancelled") return '<span class="badge badge-neutral">Cancelada</span>';
  return '<span class="badge warning">Borrador</span>';
}
function ivTransferStatusLabel(status) {
  return status === "confirmed" ? "Confirmada" : (status === "cancelled" ? "Cancelada" : "Borrador");
}
function transferRowHtml(t) {
  const meta = [t.origin_warehouse_name + " → " + t.destination_warehouse_name,
                (t.lines_count || 0) + " línea(s)", ivDateTime(t.created_at)];
  const origins = t.origin_location_name || "Sin ubicación";
  const dests = t.destination_location_name || "Sin ubicación";
  return '<div class="item compact iv-item iv-trf-item" data-trf-row="' + esc(t.id) + '">'
    + '<button type="button" class="iv-open" data-trf-open="' + esc(t.id) + '" aria-label="Ver transferencia ' + esc(t.id) + '">'
    + '<span class="avatar iv-avatar" aria-hidden="true">' + icon("send") + "</span>"
    + '<span class="item-main"><span class="item-title">' + esc(t.origin_warehouse_name) + " → " + esc(t.destination_warehouse_name) + "</span>"
    + '<span class="item-meta">' + meta.map((x) => "<span>" + esc(x) + "</span>").join('<span aria-hidden="true">·</span>') + "</span>"
    + '<span class="iv-submeta">' + esc(origins) + " → " + esc(dests) + " · " + esc(t.reason || t.note || "Sin motivo") + "</span></span></button>"
    + '<div class="item-side">' + ivTransferBadge(t.status)
    + '<button type="button" class="icon-btn iv-more" data-trf-menu="' + esc(t.id) + '" aria-label="Acciones de la transferencia" title="Acciones" aria-haspopup="menu">' + icon("moreVertical") + "</button>"
    + "</div></div>";
}
async function loadTransfers() {
  ivShowBanner("trfBanner", null);
  const box = $("#trfList");
  if (!box) return;
  if (!box._loaded) box.innerHTML = skeletonHtml();
  try { await ensureLookups(false); } catch (e) {
    box.innerHTML = ""; box._loaded = true;
    ivShowBanner("trfBanner", e, ivShowBannerRetry("trfBanner", loadTransfers)); return;
  }
  const params = new URLSearchParams({limit: String(IV_LIMIT), offset: String((pages.transferencias - 1) * IV_LIMIT)});
  const q = ($("#trfSearch").value || "").trim();
  const wh = $("#trfWarehouseFilter").value || "";
  const loc = $("#trfLocationFilter").value || "";
  if (q) params.set("q", q);
  if (wh) params.set("warehouse_id", wh);
  if (loc) params.set("location_id", loc);
  let r;
  try { r = await api("/erp/api/inventory/transfers?" + params.toString(), {quiet: true}); }
  catch (e) { box.innerHTML = ""; box._loaded = true; ivShowBanner("trfBanner", e, ivShowBannerRetry("trfBanner", loadTransfers)); return; }
  box._loaded = true;
  if (!warehousesCache.length) {
    rows.transfers = {};
    box.innerHTML = noWarehouseHtml();
    if (pagers.transferencias) pagers.transferencias.set(1, 0, IV_LIMIT);
    return;
  }
  const list = r.transfers || [];
  rows.transfers = {};
  list.forEach((t) => { rows.transfers[t.id] = t; });
  if (!list.length) {
    const filtered = q || wh || loc;
    box.innerHTML = '<div class="empty"><p>' + (filtered ? "Sin resultados con estos filtros." : "Aún no hay transferencias registradas.") + "</p></div>";
  } else box.innerHTML = list.map(transferRowHtml).join("");
  bindTransferRows(box);
  if (pagers.transferencias) pagers.transferencias.set(pages.transferencias, (r.pagination || {}).total || 0, IV_LIMIT);
}
function bindTransferRows(box) {
  box.querySelectorAll("[data-trf-open]").forEach((b) => b.addEventListener("click", () => openTransferDetail(b.dataset.trfOpen)));
  box.querySelectorAll("[data-trf-menu]").forEach((b) => b.addEventListener("click", () => {
    const t = rows.transfers[b.dataset.trfMenu];
    if (t) transferMenu(b, t);
  }));
}
function transferMenu(anchor, t) {
  const items = [{label: "Ver detalle", onClick: () => openTransferDetail(t.id)}];
  if (t.status === "draft") {
    items.push({label: "Editar borrador", onClick: () => openTransferModal(t).catch(ivErr)});
    items.push({label: "Confirmar transferencia", onClick: () => confirmTransfer(t)});
    items.push({label: "Cancelar transferencia", danger: true, onClick: () => cancelTransfer(t)});
  }
  ERP.menu(anchor, items);
}
async function confirmTransfer(t) {
  try {
    if (!await confirmDialog({title: "Confirmar transferencia",
      message: "Se generarán todas las salidas y entradas del borrador en una sola transacción. Una transferencia confirmada ya no se edita ni elimina.",
      confirmText: "Confirmar"})) return;
    await api("/erp/api/inventory/transfers/" + t.id + "/confirm", {method: "POST", body: {}});
    toast("Transferencia confirmada.");
    await refreshAfterAction();
  } catch (e) { ivErr(e); await refreshAfterAction().catch(() => {}); }
}
async function cancelTransfer(t) {
  try {
    if (!await confirmDialog({title: "Cancelar transferencia",
      message: "El borrador quedará cancelado y no generará movimientos.",
      confirmText: "Cancelar transferencia", danger: true})) return;
    await api("/erp/api/inventory/transfers/" + t.id + "/cancel", {method: "POST", body: {}});
    toast("Transferencia cancelada.");
    await refreshAfterAction();
  } catch (e) { ivErr(e); }
}
function transferLineHtml(l, d) {
  const ol = l.origin_location_name || d.origin_location_name || "Sin ubicación";
  const dl = l.destination_location_name || d.destination_location_name || "Sin ubicación";
  const movs = [];
  if (l.out_movement_id) movs.push("Salida " + l.out_movement_id);
  if (l.in_movement_id) movs.push("Entrada " + l.in_movement_id);
  return '<div class="iv-count-line"><strong>' + esc(l.product_name) + " · " + esc(l.variant_name || "Predeterminada") + "</strong>"
    + '<div class="item-meta"><span>' + esc(l.quantity) + ivUnit(l.unit_code) + "</span><span>"
    + esc(ol) + " → " + esc(dl) + "</span></div>"
    + (movs.length ? '<div class="item-meta">' + esc(movs.join(" · ")) + "</div>" : "") + "</div>";
}
async function openTransferDetail(id) {
  let d;
  try { d = (await api("/erp/api/inventory/transfers/" + id)).transfer; }
  catch (e) { ivErr(e); return; }
  if (!d) return;
  const body = '<dl class="iv-kv">'
    + "<dt>Estado</dt><dd>" + esc(ivTransferStatusLabel(d.status)) + "</dd>"
    + "<dt>Origen</dt><dd>" + esc(d.origin_warehouse_name) + " · " + esc(d.origin_location_name || "Sin ubicación") + "</dd>"
    + "<dt>Destino</dt><dd>" + esc(d.destination_warehouse_name) + " · " + esc(d.destination_location_name || "Sin ubicación") + "</dd>"
    + "<dt>Motivo</dt><dd>" + esc(d.reason || "—") + "</dd>"
    + (d.note ? "<dt>Nota</dt><dd>" + esc(d.note) + "</dd>" : "")
    + "<dt>Creada</dt><dd>" + esc(ivDateTime(d.created_at)) + "</dd>"
    + (d.confirmed_at ? "<dt>Confirmada</dt><dd>" + esc(ivDateTime(d.confirmed_at)) + "</dd>" : "")
    + (d.cancelled_at ? "<dt>Cancelada</dt><dd>" + esc(ivDateTime(d.cancelled_at)) + "</dd>" : "")
    + '</dl><div class="iv-lines"><strong>Líneas (' + (d.lines_count || 0) + ')</strong>'
    + ((d.lines || []).length ? d.lines.map((l) => transferLineHtml(l, d)).join("") : '<p class="hint">Sin líneas.</p>')
    + "</div>"
    + '<p class="hint">' + (d.status === "confirmed"
      ? "Transferencia confirmada e inmutable: todos los movimientos se generaron en una sola transacción; una corrección se realiza con una transferencia inversa."
      : "Las líneas solo se modifican en borrador; al confirmar se validan todas y se generan todas las salidas y entradas en una sola transacción.") + "</p>";
  const actions = [];
  if (d.status === "draft") {
    actions.push({label: "Editar", onClick: (close) => { close(null); setTimeout(() => openTransferModal(d).catch(ivErr), 0); return false; }});
    actions.push({label: "Confirmar", primary: true, onClick: (close) => { close(null); setTimeout(() => confirmTransfer(d), 0); return false; }});
    actions.push({label: "Cancelar", danger: true, onClick: (close) => { close(null); setTimeout(() => cancelTransfer(d), 0); return false; }});
  }
  actions.push({label: "Cerrar"});
  ERP.modal({title: "Transferencia entre almacenes/ubicaciones", bodyHTML: body, size: "lg", actions: actions});
}

/* ================= RESERVAS ================= */
function reservationRowHtml(r) {
  const meta = [r.warehouse_name, r.location_name || "Sin ubicación", r.variant_name || "Predeterminada", ivDateTime(r.created_at)];
  if (r.variant_sku) meta.push("SKU " + r.variant_sku);
  return '<div class="item compact iv-item iv-res-item" data-res-row="' + esc(r.id) + '">'
    + '<button type="button" class="iv-open" data-res-open="' + esc(r.id) + '" aria-label="Ver reserva de ' + esc(r.product_name) + '">'
    + '<span class="avatar iv-avatar" aria-hidden="true">' + icon("clock") + "</span>"
    + '<span class="item-main"><span class="item-title">' + esc(r.product_name) + "</span>"
    + '<span class="item-meta">' + meta.map((x) => "<span>" + esc(x) + "</span>").join('<span aria-hidden="true">·</span>') + "</span>"
    + '<span class="iv-submeta">' + esc(r.reason || "Reserva de stock") + (r.source_id ? " · Ref. " + esc(r.source_id) : "") + "</span></span></button>"
    + '<div class="item-side"><span class="iv-qty">' + esc(r.quantity) + ivUnit(r.unit_code) + "</span>"
    + ivStatusBadge(r.status)
    + '<button type="button" class="icon-btn iv-more" data-res-menu="' + esc(r.id) + '" aria-label="Acciones de la reserva" title="Acciones" aria-haspopup="menu">' + icon("moreVertical") + "</button>"
    + "</div></div>";
}
async function loadReservations() {
  ivShowBanner("resBanner", null);
  const box = $("#resList");
  if (!box) return;
  if (!box._loaded) box.innerHTML = skeletonHtml();
  try { await ensureLookups(false); } catch (e) {
    box.innerHTML = ""; box._loaded = true;
    ivShowBanner("resBanner", e, ivShowBannerRetry("resBanner", loadReservations)); return;
  }
  const params = new URLSearchParams({limit: String(IV_LIMIT), offset: String((pages.reservas - 1) * IV_LIMIT)});
  const q = ($("#resSearch").value || "").trim();
  const wh = $("#resWarehouseFilter").value || "";
  const loc = $("#resLocationFilter").value || "";
  const st = $("#resStatusFilter").value || "";
  if (q) params.set("q", q);
  if (wh) params.set("warehouse_id", wh);
  if (loc) params.set("location_id", loc);
  if (st) params.set("status", st);
  let r;
  try { r = await api("/erp/api/inventory/reservations?" + params.toString(), {quiet: true}); }
  catch (e) { box.innerHTML = ""; box._loaded = true; ivShowBanner("resBanner", e, ivShowBannerRetry("resBanner", loadReservations)); return; }
  box._loaded = true;
  if (!warehousesCache.length) {
    rows.reservations = {};
    box.innerHTML = noWarehouseHtml();
    if (pagers.reservas) pagers.reservas.set(1, 0, IV_LIMIT);
    return;
  }
  const list = r.reservations || [];
  rows.reservations = {};
  list.forEach((x) => { rows.reservations[x.id] = x; });
  if (!list.length) {
    const filtered = q || wh || loc || st;
    box.innerHTML = '<div class="empty"><p>' + (filtered ? "Sin resultados con estos filtros." : "Aún no hay reservas registradas.") + "</p></div>";
  } else box.innerHTML = list.map(reservationRowHtml).join("");
  bindReservationRows(box);
  if (pagers.reservas) pagers.reservas.set(pages.reservas, (r.pagination || {}).total || 0, IV_LIMIT);
}
function bindReservationRows(box) {
  box.querySelectorAll("[data-res-open]").forEach((b) => b.addEventListener("click", () => {
    const r = rows.reservations[b.dataset.resOpen];
    if (r) openReservationDetail(r);
  }));
  box.querySelectorAll("[data-res-menu]").forEach((b) => b.addEventListener("click", () => {
    const r = rows.reservations[b.dataset.resMenu];
    if (r) reservationMenu(b, r);
  }));
}
function reservationMenu(anchor, r) {
  const items = [{label: "Ver detalle", onClick: () => openReservationDetail(r)}];
  if (r.status === "active") {
    items.push({label: "Consumir reserva", onClick: () => consumeReservation(r)});
    items.push({label: "Liberar reserva", danger: true, onClick: () => releaseReservation(r)});
  }
  ERP.menu(anchor, items);
}
function openReservationDetail(r) {
  const body = '<dl class="iv-kv">'
    + "<dt>Producto</dt><dd>" + esc(r.product_name) + (r.product_code ? " · " + esc(r.product_code) : "") + "</dd>"
    + "<dt>Variante</dt><dd>" + esc(r.variant_name || "Predeterminada") + (r.variant_sku ? " · SKU " + esc(r.variant_sku) : "") + "</dd>"
    + "<dt>Almacén</dt><dd>" + esc(r.warehouse_name) + "</dd>"
    + "<dt>Ubicación</dt><dd>" + esc(r.location_name || "Sin ubicación") + "</dd>"
    + '<dt>Cantidad</dt><dd class="iv-mono">' + esc(r.quantity) + ivUnit(r.unit_code) + "</dd>"
    + "<dt>Estado</dt><dd>" + esc(IV_STATUS_LABELS[r.status] || r.status) + "</dd>"
    + "<dt>Motivo</dt><dd>" + esc(r.reason || "—") + "</dd>"
    + "<dt>Origen</dt><dd>" + esc(r.source_type || "manual") + (r.source_id ? " · " + esc(r.source_id) : "") + "</dd>"
    + "<dt>Creada</dt><dd>" + esc(ivDateTime(r.created_at)) + "</dd>"
    + (r.consumed_movement_id ? "<dt>Movimiento</dt><dd>" + esc(r.consumed_movement_id) + "</dd>" : "")
    + "</dl>";
  const actions = [];
  if (r.status === "active") {
    actions.push({label: "Consumir", primary: true, onClick: (close) => { close(null); consumeReservation(r); return false; }});
    actions.push({label: "Liberar", danger: true, onClick: (close) => { close(null); releaseReservation(r); return false; }});
  }
  actions.push({label: "Cerrar"});
  ERP.modal({title: "Reserva de inventario", bodyHTML: body, size: "sm", actions: actions});
}
async function releaseReservation(r) {
  try {
    if (!await confirmDialog({title: "Liberar reserva", message: "La reserva dejará de apartar stock disponible; la existencia física no cambia.", confirmText: "Liberar", danger: true})) return;
    await api("/erp/api/inventory/reservations/" + r.id + "/release", {method: "POST", body: {}});
    toast("Reserva liberada.");
    await refreshAfterAction();
  } catch (e) { ivErr(e); }
}
async function consumeReservation(r) {
  try {
    if (!await confirmDialog({title: "Consumir reserva", message: "Se registrará una salida física por " + r.quantity + " " + (r.unit_code || "") + " y la reserva quedará consumida.", confirmText: "Consumir", danger: true})) return;
    await api("/erp/api/inventory/reservations/" + r.id + "/consume", {method: "POST", body: {}});
    toast("Reserva consumida.");
    await refreshAfterAction();
  } catch (e) { ivErr(e); }
}

/* ================= CONTEOS ================= */
function countRowHtml(c) {
  const meta = [c.warehouse_name, ivDateTime(c.created_at), (c.lines_count || 0) + " línea(s)"];
  return '<div class="item compact iv-item iv-cnt-item" data-cnt-row="' + esc(c.id) + '">'
    + '<button type="button" class="iv-open" data-cnt-open="' + esc(c.id) + '" aria-label="Ver conteo de ' + esc(c.warehouse_name) + '">'
    + '<span class="avatar iv-avatar" aria-hidden="true">' + icon("checklist") + "</span>"
    + '<span class="item-main"><span class="item-title">Conteo · ' + esc(c.warehouse_name) + "</span>"
    + '<span class="item-meta">' + meta.map((x) => "<span>" + esc(x) + "</span>").join('<span aria-hidden="true">·</span>') + "</span>"
    + '<span class="iv-submeta">' + esc(c.note || c.reason || "Conteo físico") + "</span></span></button>"
    + '<div class="item-side">' + ivCountBadge(c.status)
    + '<button type="button" class="icon-btn iv-more" data-cnt-menu="' + esc(c.id) + '" aria-label="Acciones del conteo" title="Acciones" aria-haspopup="menu">' + icon("moreVertical") + "</button>"
    + "</div></div>";
}
async function loadCounts() {
  ivShowBanner("cntBanner", null);
  const box = $("#cntList");
  if (!box) return;
  if (!box._loaded) box.innerHTML = skeletonHtml();
  try { await ensureLookups(false); } catch (e) {
    box.innerHTML = ""; box._loaded = true;
    ivShowBanner("cntBanner", e, ivShowBannerRetry("cntBanner", loadCounts)); return;
  }
  const params = new URLSearchParams({limit: String(IV_LIMIT), offset: String((pages.conteos - 1) * IV_LIMIT)});
  const q = ($("#cntSearch").value || "").trim();
  const wh = $("#cntWarehouseFilter").value || "";
  const st = $("#cntStatusFilter").value || "";
  if (q) params.set("q", q);
  if (wh) params.set("warehouse_id", wh);
  if (st) params.set("status", st);
  let r;
  try { r = await api("/erp/api/inventory/counts?" + params.toString(), {quiet: true}); }
  catch (e) { box.innerHTML = ""; box._loaded = true; ivShowBanner("cntBanner", e, ivShowBannerRetry("cntBanner", loadCounts)); return; }
  box._loaded = true;
  if (!warehousesCache.length) {
    rows.counts = {};
    box.innerHTML = noWarehouseHtml();
    if (pagers.conteos) pagers.conteos.set(1, 0, IV_LIMIT);
    return;
  }
  const list = r.counts || [];
  rows.counts = {};
  list.forEach((c) => { rows.counts[c.id] = c; });
  if (!list.length) {
    const filtered = q || wh || st;
    box.innerHTML = '<div class="empty"><p>' + (filtered ? "Sin resultados con estos filtros." : "Aún no hay conteos registrados.") + "</p></div>";
  } else box.innerHTML = list.map(countRowHtml).join("");
  bindCountRows(box);
  if (pagers.conteos) pagers.conteos.set(pages.conteos, (r.pagination || {}).total || 0, IV_LIMIT);
}
function bindCountRows(box) {
  box.querySelectorAll("[data-cnt-open]").forEach((b) => b.addEventListener("click", () => openCountDetail(b.dataset.cntOpen)));
  box.querySelectorAll("[data-cnt-menu]").forEach((b) => b.addEventListener("click", () => {
    const c = rows.counts[b.dataset.cntMenu];
    if (c) countMenu(b, c);
  }));
}
function countMenu(anchor, c) {
  const items = [{label: "Ver detalle", onClick: () => openCountDetail(c.id)}];
  if (c.status === "draft") {
    items.push({label: "Editar borrador", onClick: () => openCountEditor(c).catch(ivErr)});
    items.push({label: "Cerrar conteo", onClick: () => openCloseCountModal(c)});
    items.push({label: "Cancelar conteo", danger: true, onClick: () => openCancelCountModal(c)});
  }
  ERP.menu(anchor, items);
}
function countLinesHtml(lines) {
  if (!lines || !lines.length) return '<p class="hint">Sin líneas.</p>';
  return lines.map((l) => {
    const diff = String(l.difference_quantity || "0");
    const diffTxt = diff === "0" ? "0" : (diff.charAt(0) === "-" ? diff : "+" + diff);
    return '<div class="iv-count-line"><strong>' + esc(l.product_name) + " · " + esc(l.variant_name || "Predeterminada") + "</strong>"
      + '<div class="item-meta"><span>' + esc(l.location_name || "Sin ubicación") + "</span><span>Referencia: "
      + esc(l.reference_balance || l.expected_quantity) + ivUnit(l.unit_code) + "</span><span>Contado: "
      + esc(l.counted_quantity) + ivUnit(l.unit_code) + '</span><span>Diferencia: <span class="'
      + (diff.charAt(0) === "-" ? "iv-qty-neg" : (diff === "0" ? "" : "iv-qty-pos")) + '">' + esc(diffTxt) + ivUnit(l.unit_code)
      + "</span></span>" + (l.final_balance !== "" && l.final_balance !== undefined ? "<span>Final: " + esc(l.final_balance) + ivUnit(l.unit_code) + "</span>" : "") + "</div></div>";
  }).join("");
}
async function openCountDetail(id) {
  let d;
  try { d = (await api("/erp/api/inventory/counts/" + id)).count; }
  catch (e) { ivErr(e); return; }
  if (!d) return;
  const body = '<dl class="iv-kv">'
    + "<dt>Almacén</dt><dd>" + esc(d.warehouse_name) + (d.branch_name ? " · " + esc(d.branch_name) : "") + "</dd>"
    + "<dt>Estado</dt><dd>" + esc(IV_COUNT_STATUS_LABELS[d.status] || d.status) + "</dd>"
    + "<dt>Nota</dt><dd>" + esc(d.note || "—") + "</dd>"
    + (d.reason ? "<dt>Motivo</dt><dd>" + esc(d.reason) + "</dd>" : "")
    + "<dt>Creado</dt><dd>" + esc(ivDateTime(d.created_at)) + "</dd>"
    + (d.closed_at ? "<dt>Cerrado</dt><dd>" + esc(ivDateTime(d.closed_at)) + "</dd>" : "")
    + (d.cancelled_at ? "<dt>Cancelado</dt><dd>" + esc(ivDateTime(d.cancelled_at)) + "</dd>" : "")
    + "</dl><div class=\"iv-lines\">" + countLinesHtml(d.lines) + "</div>";
  const actions = [];
  if (d.status === "draft") {
    actions.push({label: "Editar", onClick: (close) => { close(null); setTimeout(() => openCountEditor(d).catch(ivErr), 0); return false; }});
    actions.push({label: "Cerrar conteo", primary: true, onClick: (close) => { close(null); setTimeout(() => openCloseCountModal(d), 0); return false; }});
    actions.push({label: "Cancelar conteo", danger: true, onClick: (close) => { close(null); setTimeout(() => openCancelCountModal(d), 0); return false; }});
  }
  actions.push({label: "Cerrar"});
  ERP.modal({title: "Conteo físico", bodyHTML: body, size: "sm", actions: actions});
}

/* ================= MODALES DE OPERACION ================= */
function modalFormErr(panel) { return panel.querySelector("[data-form-err]"); }
function setFormErr(panel, msg) {
  const el = modalFormErr(panel);
  if (!el) return;
  if (!msg) { el.classList.add("hidden"); el.textContent = ""; }
  else { el.textContent = msg; el.classList.remove("hidden"); }
}

async function openMovementModal(prefill) {
  try { await ensureLookups(true); } catch (e) { ivErr(e); return; }
  if (!warehousesCache.length) { toast("No tienes acceso a almacenes activos.", true); return; }
  if (!variantsCache.length) { toast("No hay productos inventariables activos. Crea un producto físico en Productos.", true); return; }
  const pre = prefill || {};
  const mtype = pre.movement_type || pre.type || "in";
  const bodyHTML = '<form id="ivMovementForm">'
    + '<label>Tipo de movimiento<select name="movement_type" autofocus>'
    + '<option value="in"' + (mtype === "in" ? " selected" : "") + '>Entrada</option>'
    + '<option value="out"' + (mtype === "out" ? " selected" : "") + '>Salida</option>'
    + '<option value="adjustment"' + (mtype === "adjustment" ? " selected" : "") + '>Ajuste (puede ser negativo)</option>'
    + '<option value="return"' + (mtype === "return" ? " selected" : "") + '>Devolución</option>'
    + "</select></label>"
    + '<label>Producto / variante<select name="variant_id" required>' + variantOptions(pre.variant_id || "") + "</select></label>"
    + '<label>Almacén<select name="warehouse_id" required>' + warehouseOptions(pre.warehouse_id || "") + "</select></label>"
    + '<label>Ubicación<select name="location_id">' + locationOptions(pre.location_id || "", {blank: "Sin ubicación (nivel almacén)"}) + "</select></label>"
    + '<label>Cantidad<input name="quantity" inputmode="decimal" required placeholder="Ej.: 10 o 2.5" autocomplete="off"></label>'
    + '<label>Motivo<input name="reason" maxlength="300" placeholder="Obligatorio en ajustes; opcional en el resto"></label>'
    + '<div class="row-2"><label>Lote (opcional)<input name="lot_code" maxlength="80"></label>'
    + '<label>Serie (opcional)<input name="serial_code" maxlength="80"></label></div>'
    + '<p class="hint">Las cantidades son decimales exactos. Una salida o ajuste negativo nunca deja el saldo por debajo de cero.</p>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Registrar movimiento</button></div></form>';
  ERP.modal({
    title: "Nuevo movimiento de inventario", bodyHTML: bodyHTML, size: "sm",
    onMount: (panel, close) => {
      const form = panel.querySelector("#ivMovementForm");
      const saveBtn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); setFormErr(panel, null);
        const fd = new FormData(form);
        const body = {
          movement_type: String(fd.get("movement_type") || "in"),
          variant_id: String(fd.get("variant_id") || ""),
          warehouse_id: String(fd.get("warehouse_id") || ""),
          location_id: String(fd.get("location_id") || ""),
          quantity: String(fd.get("quantity") || "").trim(),
          reason: String(fd.get("reason") || "").trim(),
          lot_code: String(fd.get("lot_code") || "").trim(),
          serial_code: String(fd.get("serial_code") || "").trim(),
        };
        if (!body.variant_id || !body.warehouse_id) { setFormErr(panel, "Selecciona producto y almacén."); return; }
        if (!body.quantity) { setFormErr(panel, "Indica la cantidad."); return; }
        if (body.movement_type === "adjustment" && !body.reason) { setFormErr(panel, "El motivo es obligatorio en un ajuste."); return; }
        ERP.setBtnLoading(saveBtn, true, "Guardando…");
        try {
          await api("/erp/api/inventory/movements", {method: "POST", body: body});
          ERP.setBtnLoading(saveBtn, false); close(true);
          toast("Movimiento registrado.");
          await refreshAfterAction();
        } catch (err) {
          ERP.setBtnLoading(saveBtn, false);
          setFormErr(panel, err && err.message ? err.message : String(err));
        }
      });
    },
  });
}

function transferLineRowHtml(l) {
  l = l || {};
  return '<div class="iv-line-row iv-trf-line-row" data-tl-row>'
    + '<label>Producto / variante<select class="iv-tl-variant">' + variantOptions(l.variant_id || "", {blank: "Selecciona…"}) + "</select></label>"
    + '<label>Cantidad<input class="iv-tl-qty" inputmode="decimal" placeholder="0" value="' + esc(l.quantity == null ? "" : l.quantity) + '"></label>'
    + '<label>Ubic. origen<select class="iv-tl-oloc">' + locationOptions(l.origin_location_id || "", {blank: "Según cabecera"}) + "</select></label>"
    + '<label>Ubic. destino<select class="iv-tl-dloc">' + locationOptions(l.destination_location_id || "", {blank: "Según cabecera"}) + "</select></label>"
    + '<button type="button" class="btn-mini danger" data-tl-remove aria-label="Quitar línea">Quitar</button>'
    + "</div>";
}
async function openTransferModal(existing) {
  try { await ensureLookups(true); } catch (e) { ivErr(e); return; }
  if (!warehousesCache.length) { toast("No tienes acceso a almacenes activos.", true); return; }
  if (!variantsCache.length) { toast("No hay productos inventariables activos.", true); return; }
  let trf = existing || null;
  if (trf && trf.id && !Array.isArray(trf.lines)) {
    try { trf = (await api("/erp/api/inventory/transfers/" + trf.id)).transfer; }
    catch (e) { ivErr(e); return; }
  }
  const isEdit = !!(trf && trf.id);
  const origin = (trf && trf.origin_warehouse_id) || warehousesCache[0].id;
  const dest = (trf && trf.destination_warehouse_id) ||
    ((warehousesCache.find((w) => w.id !== origin) || warehousesCache[0]).id);
  const lines = isEdit ? (trf.lines || []) : [];
  const initialRows = lines.length ? lines.map(transferLineRowHtml).join("") : transferLineRowHtml({});
  const bodyHTML = '<form id="ivTransferForm">'
    + '<div class="row-2"><label>Almacén origen<select name="origin_warehouse_id" required autofocus>' + warehouseOptions(origin) + "</select></label>"
    + '<label>Almacén destino<select name="destination_warehouse_id" required>' + warehouseOptions(dest) + "</select></label></div>"
    + '<div class="row-2"><label>Ubicación origen (cabecera)<select name="origin_location_id">' + locationOptions((trf && trf.origin_location_id) || "", {blank: "Sin ubicación / por línea"}) + "</select></label>"
    + '<label>Ubicación destino (cabecera)<select name="destination_location_id">' + locationOptions((trf && trf.destination_location_id) || "", {blank: "Sin ubicación / por línea"}) + "</select></label></div>"
    + '<label>Motivo<input name="reason" maxlength="300" value="' + esc(isEdit ? (trf.reason || "") : "") + '" placeholder="Traslado entre almacenes o ubicaciones"></label>'
    + '<label>Nota<input name="note" maxlength="400" value="' + esc(isEdit ? (trf.note || "") : "") + '" placeholder="Opcional"></label>'
    + '<div class="iv-lines"><strong>Líneas de la transferencia</strong>'
    + '<p class="hint">Cada línea puede tener su propia ubicación de origen y destino. En un mismo almacén, origen y destino deben ser ubicaciones distintas. Las líneas se editan solo en borrador.</p>'
    + '<div id="ivTransferLines">' + initialRows + "</div>"
    + '<button type="button" class="btn-mini" id="btnIvAddTransferLine">+ Agregar línea</button></div>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>' + (isEdit ? "Guardar borrador" : "Crear borrador") + "</button></div></form>";
  ERP.modal({
    title: isEdit ? "Editar transferencia (borrador)" : "Nueva transferencia (borrador)", bodyHTML: bodyHTML,
    size: "lg",
    onMount: (panel, close) => {
      const form = panel.querySelector("#ivTransferForm");
      const rowsBox = panel.querySelector("#ivTransferLines");
      const saveBtn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      panel.querySelector("#btnIvAddTransferLine").addEventListener("click", () => {
        rowsBox.insertAdjacentHTML("beforeend", transferLineRowHtml({}));
      });
      rowsBox.addEventListener("click", (ev) => {
        const rm = ev.target.closest ? ev.target.closest("[data-tl-remove]") : null;
        if (!rm) return;
        const row = rm.closest("[data-tl-row]");
        if (row) row.remove();
      });
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); setFormErr(panel, null);
        const fd = new FormData(form);
        const collected = [];
        let bad = null;
        rowsBox.querySelectorAll("[data-tl-row]").forEach((row) => {
          const vid = row.querySelector(".iv-tl-variant").value;
          const qty = row.querySelector(".iv-tl-qty").value.trim();
          if (!vid && !qty) return;
          if (!vid) { bad = "Selecciona el producto en cada línea."; return; }
          if (!qty) { bad = "Indica la cantidad en cada línea."; return; }
          collected.push({
            variant_id: vid, quantity: qty,
            origin_location_id: row.querySelector(".iv-tl-oloc").value || "",
            destination_location_id: row.querySelector(".iv-tl-dloc").value || "",
          });
        });
        if (bad) { setFormErr(panel, bad); return; }
        if (!collected.length) { setFormErr(panel, "Agrega al menos una línea (también puedes guardar borrador vacío desde API)."); return; }
        const body = {
          origin_warehouse_id: String(fd.get("origin_warehouse_id") || ""),
          destination_warehouse_id: String(fd.get("destination_warehouse_id") || ""),
          origin_location_id: String(fd.get("origin_location_id") || ""),
          destination_location_id: String(fd.get("destination_location_id") || ""),
          reason: String(fd.get("reason") || "").trim(),
          note: String(fd.get("note") || "").trim(),
          lines: collected,
        };
        ERP.setBtnLoading(saveBtn, true, "Guardando…");
        try {
          await api(isEdit ? "/erp/api/inventory/transfers/" + trf.id : "/erp/api/inventory/transfers",
                    {method: isEdit ? "PATCH" : "POST", body: body});
          ERP.setBtnLoading(saveBtn, false); close(true);
          toast(isEdit ? "Borrador de transferencia actualizado." : "Borrador de transferencia creado.");
          await refreshAfterAction();
        } catch (err) {
          ERP.setBtnLoading(saveBtn, false);
          setFormErr(panel, err && err.message ? err.message : String(err));
        }
      });
    },
  });
}

async function openReservationModal(prefill) {
  try { await ensureLookups(true); } catch (e) { ivErr(e); return; }
  if (!warehousesCache.length) { toast("No tienes acceso a almacenes activos.", true); return; }
  if (!variantsCache.length) { toast("No hay productos inventariables activos.", true); return; }
  const pre = prefill || {};
  const bodyHTML = '<form id="ivReservationForm">'
    + '<label>Producto / variante<select name="variant_id" required autofocus>' + variantOptions(pre.variant_id || "") + "</select></label>"
    + '<label>Almacén<select name="warehouse_id" required>' + warehouseOptions(pre.warehouse_id || "") + "</select></label>"
    + '<label>Ubicación<select name="location_id">' + locationOptions(pre.location_id || "", {blank: "Sin ubicación (nivel almacén)"}) + "</select></label>"
    + '<label>Cantidad<input name="quantity" inputmode="decimal" required placeholder="Ej.: 2" autocomplete="off"></label>'
    + '<label>Motivo<input name="reason" maxlength="300" placeholder="Pedido, venta, apartado…"></label>'
    + '<label>Referencia externa (opcional)<input name="source_id" maxlength="80" placeholder="Ej.: PED-001"></label>'
    + '<p class="hint">La reserva no modifica la existencia física: aparta stock disponible hasta liberarla o consumirla.</p>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Reservar</button></div></form>';
  ERP.modal({
    title: "Nueva reserva", bodyHTML: bodyHTML, size: "sm",
    onMount: (panel, close) => {
      const form = panel.querySelector("#ivReservationForm");
      const saveBtn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); setFormErr(panel, null);
        const fd = new FormData(form);
        const body = {
          variant_id: String(fd.get("variant_id") || ""),
          warehouse_id: String(fd.get("warehouse_id") || ""),
          location_id: String(fd.get("location_id") || ""),
          quantity: String(fd.get("quantity") || "").trim(),
          reason: String(fd.get("reason") || "").trim(),
          source_id: String(fd.get("source_id") || "").trim(),
        };
        if (!body.quantity) { setFormErr(panel, "Indica la cantidad."); return; }
        ERP.setBtnLoading(saveBtn, true, "Reservando…");
        try {
          await api("/erp/api/inventory/reservations", {method: "POST", body: body});
          ERP.setBtnLoading(saveBtn, false); close(true);
          toast("Reserva creada.");
          await refreshAfterAction();
        } catch (err) {
          ERP.setBtnLoading(saveBtn, false);
          setFormErr(panel, err && err.message ? err.message : String(err));
        }
      });
    },
  });
}

function countLineRowHtml(vid, qty, loc) {
  return '<div class="iv-line-row iv-cnt-line-row" data-cl-row>'
    + '<label>Producto / variante<select class="iv-cl-variant">' + variantOptions(vid || "", {blank: "Selecciona…"}) + "</select></label>"
    + '<label>Ubicación<select class="iv-cl-loc">' + locationOptions(loc || "", {blank: "Sin ubicación"}) + "</select></label>"
    + '<label>Cantidad contada<input class="iv-cl-qty" inputmode="decimal" placeholder="0" value="' + esc(qty == null ? "" : qty) + '"></label>'
    + '<button type="button" class="btn-mini danger" data-cl-remove aria-label="Quitar línea">Quitar</button>'
    + "</div>";
}
async function openCountEditor(existing) {
  try { await ensureLookups(true); } catch (e) { ivErr(e); return; }
  if (!warehousesCache.length) { toast("No tienes acceso a almacenes activos.", true); return; }
  if (!variantsCache.length) { toast("No hay productos inventariables activos.", true); return; }
  let count = existing || null;
  if (count && count.id && !Array.isArray(count.lines)) {
    try { count = (await api("/erp/api/inventory/counts/" + count.id)).count; }
    catch (e) { ivErr(e); return; }
  }
  const isEdit = !!(count && count.id);
  const lines = isEdit ? (count.lines || []) : [];
  const initialRows = lines.length ? lines.map((l) => countLineRowHtml(l.variant_id, l.counted_quantity, l.location_id)).join("") : countLineRowHtml("", "", "");
  const bodyHTML = '<form id="ivCountForm">'
    + (isEdit
      ? '<p class="hint">Almacén: <strong>' + esc(count.warehouse_name) + "</strong></p>"
      : '<label>Almacén<select name="warehouse_id" required autofocus>' + warehouseOptions("") + "</select></label>")
    + '<label>Nota<input name="note" maxlength="400" value="' + esc(isEdit ? (count.note || "") : "") + '" placeholder="Referencia del conteo físico"></label>'
    + '<div class="iv-lines"><div class="iv-count-lines-head"><strong>Líneas contadas</strong></div>'
    + '<div id="ivCountLines">' + initialRows + "</div>"
    + '<button type="button" class="btn-mini" id="btnIvAddCountLine">+ Agregar línea</button></div>'
    + '<p class="hint">Cuenta lo que hay físicamente (0 es válido). Al cerrar el conteo se generará un ajuste por cada diferencia con motivo obligatorio.</p>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>' + (isEdit ? "Guardar borrador" : "Crear conteo") + "</button></div></form>";
  ERP.modal({
    title: isEdit ? "Editar conteo físico" : "Nuevo conteo físico", bodyHTML: bodyHTML, size: "lg",
    onMount: (panel, close) => {
      const form = panel.querySelector("#ivCountForm");
      const rowsBox = panel.querySelector("#ivCountLines");
      const saveBtn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      panel.querySelector("#btnIvAddCountLine").addEventListener("click", () => {
        rowsBox.insertAdjacentHTML("beforeend", countLineRowHtml("", "", ""));
      });
      rowsBox.addEventListener("click", (ev) => {
        const rm = ev.target.closest ? ev.target.closest("[data-cl-remove]") : null;
        if (!rm) return;
        const row = rm.closest("[data-cl-row]");
        if (row) row.remove();
      });
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); setFormErr(panel, null);
        const fd = new FormData(form);
        const collected = [];
        let bad = null;
        rowsBox.querySelectorAll("[data-cl-row]").forEach((row) => {
          const vid = row.querySelector(".iv-cl-variant").value;
          const qty = row.querySelector(".iv-cl-qty").value.trim();
          if (!vid && !qty) return;
          if (!vid) { bad = "Selecciona el producto en cada línea."; return; }
          if (qty === "") { bad = "Indica la cantidad contada en cada línea (0 es válido)."; return; }
          collected.push({variant_id: vid, counted_quantity: qty,
                          location_id: row.querySelector(".iv-cl-loc").value || ""});
        });
        if (bad) { setFormErr(panel, bad); return; }
        if (!collected.length) { setFormErr(panel, "Agrega al menos una línea al conteo."); return; }
        const body = {note: String(fd.get("note") || "").trim(), lines: collected};
        if (!isEdit) body.warehouse_id = String(fd.get("warehouse_id") || "");
        ERP.setBtnLoading(saveBtn, true, "Guardando…");
        try {
          await api(isEdit ? "/erp/api/inventory/counts/" + count.id : "/erp/api/inventory/counts",
                    {method: isEdit ? "PATCH" : "POST", body: body});
          ERP.setBtnLoading(saveBtn, false); close(true);
          toast(isEdit ? "Conteo actualizado." : "Conteo creado.");
          await refreshAfterAction();
        } catch (err) {
          ERP.setBtnLoading(saveBtn, false);
          setFormErr(panel, err && err.message ? err.message : String(err));
        }
      });
    },
  });
}
function openCloseCountModal(c) {
  const bodyHTML = '<form id="ivCountCloseForm">'
    + '<p class="hint">Al cerrar el conteo de <strong>' + esc(c.warehouse_name) + "</strong> se generarán movimientos de ajuste por las diferencias encontradas.</p>"
    + '<label>Motivo de cierre (obligatorio)<textarea name="reason" rows="2" required maxlength="300" autofocus placeholder="Ej.: conteo físico mensual"></textarea></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Cerrar conteo</button></div></form>';
  ERP.modal({
    title: "Cerrar conteo físico", bodyHTML: bodyHTML, size: "sm",
    onMount: (panel, close) => {
      const form = panel.querySelector("#ivCountCloseForm");
      const saveBtn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); setFormErr(panel, null);
        const reason = String(new FormData(form).get("reason") || "").trim();
        if (!reason) { setFormErr(panel, "El motivo de cierre es obligatorio."); return; }
        ERP.setBtnLoading(saveBtn, true, "Cerrando…");
        try {
          const res = await api("/erp/api/inventory/counts/" + c.id + "/close", {method: "POST", body: {reason: reason}});
          ERP.setBtnLoading(saveBtn, false); close(true);
          toast("Conteo cerrado. Ajustes generados: " + ((res || {}).adjustments || 0) + ".");
          await refreshAfterAction();
        } catch (err) {
          ERP.setBtnLoading(saveBtn, false);
          setFormErr(panel, err && err.message ? err.message : String(err));
        }
      });
    },
  });
}
function openCancelCountModal(c) {
  const bodyHTML = '<form id="ivCountCancelForm">'
    + '<p class="hint">El conteo de <strong>' + esc(c.warehouse_name) + "</strong> quedará cancelado y no generará movimientos.</p>"
    + '<label>Motivo (opcional)<input name="reason" maxlength="300" autofocus placeholder="Ej.: conteo duplicado"></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Volver</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-danger btn-sm" data-form-save>Cancelar conteo</button></div></form>';
  ERP.modal({
    title: "Cancelar conteo físico", bodyHTML: bodyHTML, size: "sm",
    onMount: (panel, close) => {
      const form = panel.querySelector("#ivCountCancelForm");
      const saveBtn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); setFormErr(panel, null);
        const reason = String(new FormData(form).get("reason") || "").trim();
        ERP.setBtnLoading(saveBtn, true, "Cancelando…");
        try {
          await api("/erp/api/inventory/counts/" + c.id + "/cancel", {method: "POST", body: {reason: reason}});
          ERP.setBtnLoading(saveBtn, false); close(true);
          toast("Conteo cancelado.");
          await refreshAfterAction();
        } catch (err) {
          ERP.setBtnLoading(saveBtn, false);
          setFormErr(panel, err && err.message ? err.message : String(err));
        }
      });
    },
  });
}

/* ================= TABS / INIT ================= */
function loadTab(id) {
  if (id === "movimientos") return loadMovements();
  if (id === "transferencias") return loadTransfers();
  if (id === "reservas") return loadReservations();
  if (id === "conteos") return loadCounts();
  return loadBalances();
}
async function refreshAfterAction() {
  const jobs = [loadBalances, loadMovements];
  if (currentTab === "transferencias") jobs.push(loadTransfers);
  if (currentTab === "reservas") jobs.push(loadReservations);
  if (currentTab === "conteos") jobs.push(loadCounts);
  await Promise.allSettled(jobs.map((fn) => fn()));
}

function bindSearchInput(id, tab) {
  const el = $("#" + id);
  if (!el) return;
  el.addEventListener("input", debounce(() => { pages[tab] = 1; loadTab(tab).catch(ivErr); }, 300));
}
function bindSelect(id, tab) {
  const el = $("#" + id);
  if (!el) return;
  el.addEventListener("change", () => { pages[tab] = 1; loadTab(tab).catch(ivErr); });
}
function bindWarehouseSelect(id, tab) {
  const el = $("#" + id);
  if (!el) return;
  el.addEventListener("change", () => {
    fillLocationFilters();
    pages[tab] = 1; loadTab(tab).catch(ivErr);
  });
}
bindSearchInput("balSearch", "existencias");
bindWarehouseSelect("balWarehouseFilter", "existencias");
bindSelect("balLocationFilter", "existencias");
bindSelect("balAggregateFilter", "existencias");
bindSearchInput("movSearch", "movimientos");
bindWarehouseSelect("movWarehouseFilter", "movimientos");
bindSelect("movLocationFilter", "movimientos");
bindSelect("movTypeFilter", "movimientos");
bindSearchInput("trfSearch", "transferencias");
bindWarehouseSelect("trfWarehouseFilter", "transferencias");
bindSelect("trfLocationFilter", "transferencias");
bindSearchInput("resSearch", "reservas");
bindWarehouseSelect("resWarehouseFilter", "reservas");
bindSelect("resLocationFilter", "reservas");
bindSelect("resStatusFilter", "reservas");
bindSearchInput("cntSearch", "conteos");
bindSelect("cntWarehouseFilter", "conteos");
bindSelect("cntStatusFilter", "conteos");

$("#btnBalNewMovement").addEventListener("click", () => openMovementModal(null));
$("#btnNewMovement").addEventListener("click", () => openMovementModal(null));
$("#btnNewTransfer").addEventListener("click", () => openTransferModal(null));
$("#btnNewReservation").addEventListener("click", () => openReservationModal(null));
$("#btnNewCount").addEventListener("click", () => openCountEditor(null));
$("#btnVerifyBalances").addEventListener("click", () => verifyBalances());
$("#btnInvSettings").addEventListener("click", () => openInvSettingsModal());

(async function initInventario() {
  try {
    const r = await api("/erp/api/me");
    me = r.user;
    isAdmin = !!(me && (me.role === "admin" || me.is_super));
    if (me) { const av = $("#btnAvatar"); if (av) av.textContent = ((me.name || me.username || "?").trim().charAt(0) || "?").toUpperCase(); }
  } catch (e) {
    location.href = "/erp/"; return;
  }
  updateOpsVisibility();
  try { await ensureLookups(true); } catch (e) { ivShowBanner("balBanner", e, () => loadBalances()); }
  if (ERP.paginator) {
    const cfg = [
      ["existencias", "#balPager", loadBalances],
      ["movimientos", "#movPager", loadMovements],
      ["transferencias", "#trfPager", loadTransfers],
      ["reservas", "#resPager", loadReservations],
      ["conteos", "#cntPager", loadCounts],
    ];
    cfg.forEach(([key, sel, loader]) => {
      pagers[key] = ERP.paginator($(sel), {
        page: 1, total: 0, pageSize: IV_LIMIT,
        onChange: (p) => { pages[key] = p; loader().catch(ivErr); },
      });
    });
  }
  const usp = new URLSearchParams(location.search);
  const accion = usp.get("accion") || "";
  const vista = usp.get("vista") || (accion === "transferencia" ? "transferencias" : accion === "reserva" ? "reservas" : accion === "conteo" ? "conteos" : "");
  const qInit = (usp.get("q") || "").trim();
  if (qInit) {
    const qmap = {existencias: "#balSearch", movimientos: "#movSearch", transferencias: "#trfSearch",
                  reservas: "#resSearch", conteos: "#cntSearch"};
    const qi = $(qmap[vista || "existencias"] || "#balSearch");
    if (qi) qi.value = qInit;
  }
  ERP.initModuleTabs({
    tabs: [
      {id: "existencias", label: "Existencias", icon: "package"},
      {id: "movimientos", label: "Movimientos", icon: "list"},
      {id: "transferencias", label: "Transferencias", icon: "send"},
      {id: "reservas", label: "Reservas", icon: "clock"},
      {id: "conteos", label: "Conteos", icon: "checklist"},
    ],
    onTab: (id) => {
      if (!tabReady || currentTab !== id) {
        tabReady = true; currentTab = id;
        loadTab(id).catch(ivErr);
      }
    },
  });
  if (vista && vista !== "existencias") {
    setTimeout(() => { if (ERP.setActiveTab) ERP.setActiveTab(vista); }, 150);
  }
  if (accion) {
    setTimeout(() => {
      if (accion === "movimiento") openMovementModal(null);
      else if (accion === "transferencia") openTransferModal(null);
      else if (accion === "reserva") openReservationModal(null);
      else if (accion === "conteo") openCountEditor(null);
    }, 380);
  }
})();
window.__erpMount = () => { loadTab(currentTab || "existencias").catch(() => {}); };
