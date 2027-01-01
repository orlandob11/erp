/* Ventas (Etapa 6): modulo principal del ERP sobre el Design System.
   La API y las tablas viven en el nucleo (/api/sales/*, core v10). Este modulo
   presenta resumen, cotizaciones, pedidos, facturas, notas de credito,
   devoluciones, cobros y secuencias fiscales. Los documentos emitidos se
   muestran como historicos/inmutables (sin edicion) con opcion de impresion. */
let me = null;
let isAdmin = false;
let currentTab = "resumen";
let tabReady = false;
let lookupsLoaded = false;
const VEN_LIMIT = 25;
const pages = {cotizaciones: 1, pedidos: 1, facturas: 1, "notas-credito": 1,
               devoluciones: 1, cobros: 1, secuencias: 1};
const pagers = {};
const rows = {quotes: {}, orders: {}, invoices: {}, credit: {}, returns: {}, payments: {},
              sequences: {}, balances: {}};
const cache = {clients: [], branches: [], warehouses: [], locations: [], variants: [],
               methods: [], sequences: [], units: null, categories: null};

const VEN_STATUS = {
  draft: "Borrador", sent: "Enviada", accepted: "Aceptada", rejected: "Rechazada",
  expired: "Vencida", converted: "Convertida", cancelled: "Cancelada",
  confirmed: "Confirmado", partially_fulfilled: "Parcialmente despachado",
  fulfilled: "Despachado", partially_invoiced: "Parcialmente facturado", invoiced: "Facturado",
  issued: "Emitida", partially_paid: "Parcialmente pagada", paid: "Pagada", voided: "Anulada",
  approved: "Aprobada", received: "Recibida", posted: "Contabilizado",
  active: "Activa", inactive: "Inactiva", exhausted: "Agotada"
};

function venErr(e) { if (e) toast(e && e.message ? e.message : String(e), true); }
function venShowBanner(id, e, onRetry) {
  const b = $("#" + id);
  if (!b) return;
  if (!e) { b.classList.add("hidden"); b.innerHTML = ""; return; }
  b.innerHTML = '<span>' + esc(e && e.message ? e.message : String(e)) + '</span> <button type="button" class="btn-mini" data-retry>Reintentar</button>';
  b.classList.remove("hidden");
  const rb = b.querySelector("[data-retry]");
  if (rb && onRetry) rb.addEventListener("click", onRetry);
}
function venBannerRetry(id, loader) { return () => loader().catch(() => {}); }
function skeletonHtml(n) {
  let h = "";
  for (let i = 0; i < (n || 3); i++) h += '<div class="skel skel-card" aria-hidden="true" style="margin-bottom:8px;height:64px"></div>';
  return h;
}
function venInitials(name) {
  const words = String(name || "").trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "?";
  return words.slice(0, 2).map((w) => Array.from(w)[0] || "").join("").toUpperCase();
}
function dmyDate(iso) { return iso ? dmy(String(iso).slice(0, 10)) : "—"; }
function dmyTime(iso) { return iso ? (dmy(String(iso).slice(0, 10)) + " " + String(iso).slice(11, 16)) : "—"; }
function money(cents) {
  const n = Number(cents || 0) / 100;
  return "RD$ " + n.toLocaleString("es-DO", {minimumFractionDigits: 2, maximumFractionDigits: 2});
}
function centsFromInput(value, label, opts) {
  opts = opts || {};
  const s = String(value == null ? "" : value).trim();
  if (!/^\d+(\.\d{1,2})?$/.test(s)) throw new Error((label || "Importe") + " inválido: usa un monto positivo con hasta 2 decimales.");
  const parts = s.split(".");
  const cents = parseInt(parts[0], 10) * 100 + parseInt(((parts[1] || "") + "00").slice(0, 2), 10);
  if (!opts.allowZero && cents <= 0) throw new Error((label || "Importe") + " debe ser mayor que cero.");
  return cents;
}
function fmtDecimalCents(cents) { return (Number(cents || 0) / 100).toFixed(2); }
function statusLabel(s) { return VEN_STATUS[s] || s || "—"; }
function statusClass(s) {
  if (["accepted", "converted", "fulfilled", "invoiced", "paid", "received", "posted", "active"].includes(s)) return "success";
  if (["sent", "confirmed", "partially_fulfilled", "partially_invoiced", "issued", "partially_paid", "approved"].includes(s)) return "info";
  if (["draft", "expired", "exhausted"].includes(s)) return "warning";
  if (["rejected", "cancelled", "voided", "inactive"].includes(s)) return "badge-neutral";
  return "badge-neutral";
}
function badgeHtml(s) { return '<span class="badge ' + statusClass(s) + '">' + esc(statusLabel(s)) + "</span>"; }
function formErr(panel, msg) {
  const el = panel && panel.querySelector("[data-form-err]");
  if (!el) return;
  if (!msg) { el.classList.add("hidden"); el.textContent = ""; }
  else { el.textContent = msg; el.classList.remove("hidden"); }
}
function idemKey(prefix) { return "ui-" + prefix + "-" + Date.now() + "-" + Math.random().toString(36).slice(2, 8); }

/* ================= LOOKUPS ================= */
function optionsList(items, valueKey, labelFn, selected, blank) {
  const head = blank !== undefined ? '<option value="">' + esc(blank) + "</option>" : "";
  return head + (items || []).map((it) => {
    const val = valueKey ? it[valueKey] : it;
    const label = labelFn ? labelFn(it) : String(it);
    return '<option value="' + esc(val) + '"' + (String(selected || "") === String(val) ? " selected" : "") + ">" + esc(label) + "</option>";
  }).join("");
}
function clientOptions(selected) {
  return optionsList(cache.clients, "id", (c) => c.name + (c.doc_number ? " · " + c.doc_number : ""), selected, "Selecciona un cliente…");
}
function branchOptions(selected) {
  return optionsList(cache.branches, "id", (b) => b.name + (b.code ? " (" + b.code + ")" : ""), selected, "Selecciona sucursal…");
}
function warehouseOptions(selected, branchId) {
  let list = cache.warehouses || [];
  if (branchId) list = list.filter((w) => w.branch_id === branchId);
  return optionsList(list, "id", (w) => w.name + (w.code ? " (" + w.code + ")" : ""), selected, "Selecciona almacén…");
}
function locationOptions(selected, warehouseId) {
  let list = cache.locations || [];
  if (warehouseId) list = list.filter((l) => l.warehouse_id === warehouseId);
  return optionsList(list, "id", (l) => l.name + (l.code ? " (" + l.code + ")" : ""), selected, "Sin ubicación");
}
function methodOptions(selected) {
  return optionsList(cache.methods, "id", (m) => m.name + (m.code ? " (" + m.code + ")" : ""), selected, "Selecciona método…");
}
function variantOptions(selected) {
  return optionsList(cache.variants, "id", (v) => v.product_name + (v.is_default ? "" : " · " + v.variant_name) +
    (v.sku ? " [SKU " + v.sku + "]" : "") + " (" + v.product_type + ")", selected, "Selecciona producto/servicio…");
}
function sequenceOptions(selected) {
  return optionsList((cache.sequences || []).filter((s) => s.status === "active"), "id",
    (s) => s.document_type + " · prefijo " + s.prefix + " · próximo " + s.next_number + " de " + s.range_end, selected,
    "Sin comprobante fiscal (solo número comercial)");
}
function branchName(id) { const b = (cache.branches || []).find((x) => x.id === id); return b ? b.name : ""; }

async function ensureLookups(force) {
  if (lookupsLoaded && !force) return;
  const calls = await Promise.allSettled([
    api("/erp/api/contacts?role=cliente&active=true&limit=200", {quiet: true}),
    api("/erp/api/org/branches", {quiet: true}),
    api("/erp/api/org/warehouses", {quiet: true}),
    api("/erp/api/inventory/locations", {quiet: true}),
    api("/erp/api/sales/variants", {quiet: true}),
    api("/erp/api/sales/payment-methods", {quiet: true})
  ]);
  const val = (i) => calls[i].status === "fulfilled" ? calls[i].value : {};
  cache.clients = (val(0).contacts || []).filter((c) => c.active !== false);
  cache.branches = (val(1).branches || []).filter((b) => b.active !== false);
  cache.warehouses = (val(2).warehouses || []).filter((w) => w.active !== false);
  cache.locations = val(3).locations || [];
  cache.variants = val(4).variants || [];
  cache.methods = (val(5).payment_methods || []).filter((m) => m.active !== false);
  lookupsLoaded = true;
}
async function loadSequenceCache() {
  if (!isAdmin) { cache.sequences = []; return; }
  try {
    const r = await api("/erp/api/sales/fiscal-sequences?limit=200", {quiet: true});
    cache.sequences = r.sequences || [];
  } catch (e) { cache.sequences = []; }
}

/* ================= LIST RENDERING ================= */
function itemOpen(id, kind, title, meta, sub, amount, status) {
  return '<div class="item compact ven-item" data-ven-kind="' + esc(kind) + '" data-ven-id="' + esc(id) + '">'
    + '<button type="button" class="ven-open" data-ven-open="' + esc(id) + '" aria-label="Ver ' + esc(title) + '">'
    + '<span class="avatar ven-avatar" aria-hidden="true">' + esc(venInitials(title)) + "</span>"
    + '<span class="item-main"><span class="item-title">' + esc(title) + "</span>"
    + '<span class="item-meta">' + (meta || []).filter(Boolean).map((x) => "<span>" + esc(x) + "</span>").join('<span aria-hidden="true">·</span>') + "</span>"
    + (sub ? '<span class="ven-submeta">' + esc(sub) + "</span>" : "")
    + "</span></button>"
    + '<div class="item-side"><span class="ven-amount">' + esc(amount || "") + "</span>"
    + (status ? badgeHtml(status) : "")
    + '<button type="button" class="icon-btn ven-more" data-ven-menu="' + esc(id) + '" aria-label="Acciones de ' + esc(title) + '" title="Acciones" aria-haspopup="menu">' + icon("moreVertical") + "</button>"
    + "</div></div>";
}
function emptyHtml(text, hint) {
  return '<div class="empty"><p>' + esc(text) + "</p>" + (hint ? '<p class="hint">' + esc(hint) + "</p>" : "") + "</div>";
}
function bindRows(box, map, onOpen, onMenu) {
  box.querySelectorAll("[data-ven-open]").forEach((b) => b.addEventListener("click", () => {
    const r = map[b.dataset.venOpen]; if (r) onOpen(r);
  }));
  box.querySelectorAll("[data-ven-menu]").forEach((b) => b.addEventListener("click", () => {
    const r = map[b.dataset.venMenu]; if (r) onMenu(r, b);
  }));
}

/* ================= RESUMEN ================= */
async function loadSummary() {
  venShowBanner("venOverviewBanner", null);
  const box = $("#venSummary"), balBox = $("#venBalancesList");
  if (!box) return;
  box.innerHTML = skeletonHtml(2); balBox.innerHTML = skeletonHtml(3);
  let bal, q, o, inv;
  try {
    [bal, q, o, inv] = await Promise.all([
      api("/erp/api/sales/balances", {quiet: true}),
      api("/erp/api/sales/quotes?limit=50", {quiet: true}),
      api("/erp/api/sales/orders?limit=50", {quiet: true}),
      api("/erp/api/sales/invoices?limit=50", {quiet: true})
    ]);
  } catch (e) {
    box.innerHTML = ""; balBox.innerHTML = "";
    venShowBanner("venOverviewBanner", e, venBannerRetry("venOverviewBanner", loadSummary));
    return;
  }
  const openQuotes = (q.quotes || []).filter((x) => ["draft", "sent", "accepted"].includes(x.status)).length;
  const openOrders = (o.orders || []).filter((x) => ["draft", "confirmed", "partially_fulfilled", "partially_invoiced"].includes(x.status)).length;
  const pendingInvoices = bal.invoices || [];
  box.innerHTML = '<div class="ven-card"><span class="ven-card-label">Total por cobrar</span>'
    + '<span class="ven-card-value" id="venTotalBalance">' + esc(money(bal.total_balance || 0)) + "</span>"
    + '<span class="ven-card-sub">' + pendingInvoices.length + " factura(s) con saldo pendiente</span></div>"
    + '<div class="ven-card"><span class="ven-card-label">Pedidos abiertos</span>'
    + '<span class="ven-card-value" id="venOpenOrders">' + openOrders + "</span>"
    + '<span class="ven-card-sub">' + (o.pagination ? o.pagination.total : openOrders) + " pedido(s) en total</span></div>"
    + '<div class="ven-card"><span class="ven-card-label">Cotizaciones abiertas</span>'
    + '<span class="ven-card-value" id="venOpenQuotes">' + openQuotes + "</span>"
    + '<span class="ven-card-sub">' + (q.pagination ? q.pagination.total : openQuotes) + " cotización(es) en total</span></div>";
  rows.balances = {};
  if (!pendingInvoices.length) {
    balBox.innerHTML = emptyHtml("No hay saldos pendientes de clientes.", "Las facturas emitidas y no pagadas aparecerán aquí.");
  } else {
    pendingInvoices.forEach((x) => { rows.balances[x.id] = x; });
    balBox.innerHTML = pendingInvoices.map((x) =>
      itemOpen(x.id, "invoice", x.number + " · " + x.contact_name,
        [dmyDate(x.issue_date), x.due_date ? "Vence " + dmyDate(x.due_date) : "", x.currency],
        "Saldo pendiente " + money(x.balance_due), money(x.balance_due), x.status)).join("");
    bindRows(balBox, rows.balances, (r) => openInvoiceDetail(r.id), (r, anchor) => {
      ERP.menu(anchor, [
        {label: "Ver factura", onClick: () => openInvoiceDetail(r.id)},
        {label: "Registrar cobro", onClick: () => openPaymentEditor({contact_id: r.contact_id, invoice_id: r.id, amount: fmtDecimalCents(r.balance_due)})}
      ]);
    });
  }
  const boxInv = $("#invoicesList");
  if (boxInv && boxInv._loaded) loadInvoices().catch(() => {});
}

/* ================= COTIZACIONES ================= */
function quoteRowHtml(q) {
  const meta = [dmyDate(q.issue_date), q.expiration_date ? "Vence " + dmyDate(q.expiration_date) : "Sin vencimiento", q.currency];
  return itemOpen(q.id, "quote", q.number + " · " + (q.contact_name || "Cliente"),
    meta, q.notes || "Cotización", money(q.grand_total), q.status);
}
async function loadQuotes() {
  venShowBanner("quotesBanner", null);
  const box = $("#quotesList");
  if (!box) return;
  if (!box._loaded) box.innerHTML = skeletonHtml();
  const params = new URLSearchParams({limit: String(VEN_LIMIT), offset: String((pages.cotizaciones - 1) * VEN_LIMIT)});
  const q = ($("#quotesSearch").value || "").trim();
  const st = $("#quotesStatusFilter").value || "";
  if (q) params.set("q", q);
  if (st) params.set("status", st);
  let r;
  try { r = await api("/erp/api/sales/quotes?" + params.toString(), {quiet: true}); }
  catch (e) { box.innerHTML = ""; box._loaded = true; venShowBanner("quotesBanner", e, venBannerRetry("quotesBanner", loadQuotes)); return; }
  box._loaded = true;
  rows.quotes = {};
  const list = r.quotes || [];
  list.forEach((x) => { rows.quotes[x.id] = x; });
  box.innerHTML = list.length ? list.map(quoteRowHtml).join("") :
    emptyHtml(q || st ? "Sin resultados con estos filtros." : "Aún no hay cotizaciones.",
      q || st ? "Prueba otro término o limpia los filtros." : "Crea una cotización para comenzar.");
  bindRows(box, rows.quotes, (x) => openQuoteDetail(x.id), (x, anchor) => quoteMenu(x, anchor));
  if (pagers.cotizaciones) pagers.cotizaciones.set(pages.cotizaciones, (r.pagination || {}).total || 0, VEN_LIMIT);
}
function quoteMenu(q, anchor) {
  const items = [{label: "Ver detalle", onClick: () => openQuoteDetail(q.id)}];
  if (q.status === "draft") {
    items.push({label: "Enviar al cliente", onClick: () => quoteStatusAction(q.id, "sent")});
    items.push({label: "Eliminar borrador", danger: true, onClick: () => deleteQuote(q)});
  } else if (q.status === "sent") {
    items.push({label: "Marcar aceptada", onClick: () => quoteStatusAction(q.id, "accepted")});
    items.push({label: "Marcar rechazada", onClick: () => quoteStatusAction(q.id, "rejected")});
    items.push({label: "Marcar vencida", onClick: () => quoteStatusAction(q.id, "expired")});
  } else if (q.status === "accepted") {
    items.push({label: "Convertir a pedido", onClick: () => openQuoteConvertModal(q)});
  }
  ERP.menu(anchor, items);
}
async function quoteStatusAction(qid, status) {
  try {
    await api("/erp/api/sales/quotes/" + qid + "/status", {method: "POST", body: {status: status}});
    toast("Cotización actualizada: " + statusLabel(status) + ".");
    await loadQuotes();
  } catch (e) { venErr(e); }
}
async function deleteQuote(q) {
  const ok = await confirmDialog({title: "Eliminar cotización", message: "¿Eliminar el borrador " + q.number + "? Solo es posible en borrador.", confirmText: "Eliminar", danger: true});
  if (!ok) return;
  try { await api("/erp/api/sales/quotes/" + q.id, {method: "DELETE"}); toast("Cotización eliminada."); await loadQuotes(); }
  catch (e) { venErr(e); }
}
function docLinesHtml(lines, opts) {
  opts = opts || {};
  if (!lines || !lines.length) return '<div class="ven-lines">' + emptyHtml("Sin líneas.") + "</div>";
  return '<div class="ven-lines">' + lines.map((l) => {
    const extra = [];
    if (opts.showQuantities) extra.push("Cant. " + esc(l.quantity));
    if (l.invoiced_quantity !== undefined) extra.push("Facturado " + esc(l.invoiced_quantity));
    if (l.dispatched_quantity !== undefined) extra.push("Despachado " + esc(l.dispatched_quantity));
    if (l.returned_quantity !== undefined && String(l.returned_quantity) !== "0") extra.push("Devuelto " + esc(l.returned_quantity));
    if (l.credited_quantity !== undefined && String(l.credited_quantity) !== "0") extra.push("Acreditado " + esc(l.credited_quantity));
    return '<div class="ven-doc-line"><div class="ven-doc-desc"><strong>' + esc(l.description_snapshot || "Línea") + "</strong>"
      + (l.sku_snapshot ? " · SKU " + esc(l.sku_snapshot) : "")
      + "<br>" + extra.join(" · ") + (extra.length ? " · " : "") + "Precio " + esc(money(l.unit_price)) + " · Imp. " + esc(l.tax_rate)
      + "</div><div class=\"ven-doc-amt\">" + esc(money(l.line_total)) + "</div></div>";
  }).join("") + "</div>";
}
function totalsHtml(d) {
  return '<dl class="ven-totals"><dt>Subtotal</dt><dd>' + esc(money(d.subtotal)) + "</dd>"
    + "<dt>Descuento</dt><dd>" + esc(money(d.discount_total)) + "</dd>"
    + "<dt>Impuestos</dt><dd>" + esc(money(d.tax_total)) + "</dd>"
    + '<dt class="ven-grand">Total</dt><dd class="ven-grand">' + esc(money(d.grand_total)) + "</dd></dl>";
}
function printDocument() {
  document.body.classList.add("ven-printing");
  try { window.print(); } catch (e) {}
  setTimeout(() => document.body.classList.remove("ven-printing"), 800);
}
async function openQuoteDetail(id) {
  let d;
  try { const r = await api("/erp/api/sales/quotes/" + id, {quiet: true}); d = r.quote; }
  catch (e) { venErr(e); return; }
  if (!d) return;
  const body = '<div class="ven-print-head"><h4>Cotización ' + esc(d.number) + "</h4>"
    + "<p><strong>Cliente:</strong> " + esc(d.contact_name || d.contact_id) + "</p>"
    + "<p>Fecha " + esc(dmyDate(d.issue_date)) + (d.expiration_date ? " · Vence " + esc(dmyDate(d.expiration_date)) : "") + "</p></div>"
    + '<div class="ven-badge-row">' + badgeHtml(d.status) + (d.converted_order_number ? '<span class="badge info">Pedido ' + esc(d.converted_order_number) + "</span>" : "") + "</div>"
    + (d.status !== "draft" ? '<p class="ven-locked">Documento comercial histórico: ' + (d.status === "converted" ? "convertido a pedido." : "solo lectura.") + "</p>" : "")
    + docLinesHtml(d.lines, {showQuantities: true}) + totalsHtml(d) + '<dl class="ven-kv"><dt>Notas</dt><dd>' + esc(d.notes || "—") + "</dd>"
    + "<dt>Moneda</dt><dd>" + esc(d.currency) + "</dd></dl>";
  const actions = [];
  if (d.status === "draft") {
    actions.push({label: "Enviar", onClick: async (close) => {
      try { await api("/erp/api/sales/quotes/" + d.id + "/status", {method: "POST", body: {status: "sent"}});
        toast("Cotización enviada."); close(true); await loadQuotes(); } catch (e) { venErr(e); return false; }
    }});
  } else if (d.status === "sent") {
    actions.push({label: "Aceptar", onClick: async (close) => {
      try { await api("/erp/api/sales/quotes/" + d.id + "/status", {method: "POST", body: {status: "accepted"}});
        toast("Cotización aceptada."); close(true); await loadQuotes(); } catch (e) { venErr(e); return false; }
    }});
  } else if (d.status === "accepted") {
    actions.push({label: "Convertir a pedido", className: "btn-primary", onClick: (close) => {
      close(null); setTimeout(() => openQuoteConvertModal(d), 0); return false;
    }});
  }
  actions.push({label: "Cerrar"});
  ERP.modal({title: "Cotización " + d.number, bodyHTML: body, size: "lg", actions: actions});
}
function openQuoteConvertModal(q) {
  if (!cache.branches.length) { toast("No tienes sucursales accesibles. Pide acceso a un administrador.", true); return; }
  const bodyHTML = '<form id="venQuoteConvertForm">'
    + "<p class=\"hint\">Convertir <strong>" + esc(q.number) + "</strong> (" + esc(money(q.grand_total)) + ") en pedido. La cotización quedará marcada como convertida y no podrá convertirse dos veces.</p>"
    + "<label>Sucursal<select name=\"branch_id\" required>" + branchOptions(cache.branches[0].id) + "</select></label>"
    + '<label>Fecha de emisión<input type="date" name="issue_date" value="' + esc(new Date().toISOString().slice(0, 10)) + '" required></label>'
    + '<label>Entrega esperada<input type="date" name="expected_delivery_date"></label>'
    + '<label>Notas<input name="notes" maxlength="1000" value="' + esc(q.notes || "") + '"></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Convertir a pedido</button></div></form>';
  ERP.modal({title: "Convertir cotización " + q.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
    const form = panel.querySelector("#venQuoteConvertForm"), btn = panel.querySelector("[data-form-save]");
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); formErr(panel, null);
      const fd = new FormData(form);
      const body = {branch_id: String(fd.get("branch_id") || ""), issue_date: String(fd.get("issue_date") || ""),
                    expected_delivery_date: String(fd.get("expected_delivery_date") || ""), notes: String(fd.get("notes") || "")};
      if (!body.branch_id) { formErr(panel, "Selecciona la sucursal."); return; }
      ERP.setBtnLoading(btn, true, "Convirtiendo…");
      try {
        const r = await api("/erp/api/sales/quotes/" + q.id + "/convert", {method: "POST", body: body});
        ERP.setBtnLoading(btn, false); close(true);
        toast("Pedido creado: " + ((r.order || {}).number || "") + ".");
        pages.pedidos = 1;
        if (currentTab === "pedidos") await loadOrders(); else if (ERP.setActiveTab) ERP.setActiveTab("pedidos");
        if (r.order && r.order.id) setTimeout(() => openOrderDetail(r.order.id), 200);
      } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
    });
  }});
}
function lineRowHtml(pre) {
  pre = pre || {};
  return '<div class="ven-line-row" data-ven-line>'
    + "<label>Producto/servicio<select class=\"ven-line-variant\">" + variantOptions(pre.variant_id || "") + "</select></label>"
    + '<label>Cantidad<input class="ven-line-qty" inputmode="decimal" value="' + esc(pre.quantity || "1") + '" placeholder="1"></label>'
    + '<label>Precio unitario<input class="ven-line-price" inputmode="decimal" value="' + esc(pre.unit_price || "") + '" placeholder="0.00"></label>'
    + '<label>Descuento<input class="ven-line-discount" inputmode="decimal" value="' + esc(pre.discount || "0") + '" placeholder="0.00"></label>'
    + '<label>Impuesto<input class="ven-line-tax" inputmode="decimal" value="' + esc(pre.tax_rate || "0.18") + '" placeholder="0.18"></label>'
    + '<button type="button" class="btn-mini" data-remove-line aria-label="Quitar línea">Quitar</button></div>';
}
function bindLineEditor(panel, box, addBtn) {
  if (!box) return;
  if (!box.children.length) box.innerHTML = lineRowHtml({});
  if (addBtn) addBtn.addEventListener("click", () => { box.insertAdjacentHTML("beforeend", lineRowHtml({})); });
  box.addEventListener("click", (e) => {
    const b = e.target.closest("[data-remove-line]"); if (!b) return;
    if (box.querySelectorAll("[data-ven-line]").length <= 1) { toast("Debe quedar al menos una línea.", true); return; }
    b.closest("[data-ven-line]").remove();
  });
}
function collectEditorLines(panel) {
  const out = [];
  panel.querySelectorAll("[data-ven-line]").forEach((row) => {
    const variant_id = row.querySelector(".ven-line-variant").value;
    if (!variant_id) throw new Error("Selecciona el producto o servicio en cada línea.");
    const v = cache.variants.find((x) => x.id === variant_id);
    const qty = row.querySelector(".ven-line-qty").value.trim();
    if (!/^\d+(\.\d{1,4})?$/.test(qty) || Number(qty) <= 0) throw new Error("Cantidad inválida: usa un número positivo.");
    const price = centsFromInput(row.querySelector(".ven-line-price").value, "Precio unitario");
    const discRaw = row.querySelector(".ven-line-discount").value.trim() || "0";
    const discount = centsFromInput(discRaw, "Descuento", {allowZero: true});
    const tax = row.querySelector(".ven-line-tax").value.trim() || "0.18";
    if (!/^\d+(\.\d+)?$/.test(tax) || Number(tax) < 0 || Number(tax) > 1) throw new Error("Impuesto inválido: usa fracción decimal (0.18 = 18%).");
    out.push({product_id: v ? v.product_id : "", variant_id: variant_id, quantity: qty,
              unit_price: price, discount_amount: discount, tax_rate: tax});
  });
  if (!out.length) throw new Error("Agrega al menos una línea.");
  return out;
}
/* ================= BUSCADORES REMOTOS Y ALTA RAPIDA ================= */
let _venPickerSeq = 0;
function contactItem(c) {
  c = c || {};
  return {id: c.id || "", name: c.name || "", legal_name: c.legal_name || "",
          type: c.type || "company", doc_type: c.doc_type || "", doc_number: c.doc_number || "",
          email: c.email || "", phone: c.phone || "", roles: c.roles || ["cliente"]};
}
function variantItem(v) {
  v = v || {};
  return {id: v.id || "", product_id: v.product_id || "", product_name: v.product_name || "",
          product_code: v.product_code || "", product_description: v.product_description || "",
          product_type: v.product_type || "product", variant_name: v.variant_name || "Predeterminada",
          sku: v.sku || "", barcode: v.barcode || "", is_default: !!v.is_default,
          unit_id: v.unit_id || "", unit_code: v.unit_code || "", unit_name: v.unit_name || "",
          variants_count: Number(v.variants_count || 1), primary_image: v.primary_image || null,
          attributes: v.attributes || {}};
}
function variantFromProduct(p, v) {
  p = p || {}; v = v || {};
  const u = p.unit || null;
  const imgs = p.images || [];
  return variantItem({
    id: v.id, product_id: p.id, product_name: p.name, product_code: p.code || "",
    product_description: p.description || "", product_type: p.type || "product",
    variant_name: v.name || "Predeterminada", sku: v.sku || "", barcode: v.barcode || "",
    is_default: !!v.is_default, unit_id: p.unit_id || (u ? u.id : ""),
    unit_code: u ? (u.code || "") : "", unit_name: u ? (u.name || "") : "",
    variants_count: (p.variants || []).filter((x) => x.active !== false).length || 1,
    primary_image: p.primary_image || imgs.find((x) => x.is_primary) || imgs[0] || null,
    attributes: v.attributes || {}});
}
function contactTypeLabel(t) { return t === "person" ? "Persona" : "Empresa"; }
function productTypeLabel(t) { return t === "service" ? "Servicio" : "Producto"; }
function contactMeta(c) {
  const parts = [];
  if (c.legal_name && c.legal_name !== c.name) parts.push(c.legal_name);
  parts.push(contactTypeLabel(c.type));
  if (c.doc_number) parts.push((c.doc_type || "Doc.").toUpperCase() + " " + c.doc_number);
  if (c.email) parts.push(c.email);
  if (c.phone) parts.push(c.phone);
  return parts;
}
function variantMeta(v) {
  const parts = [productTypeLabel(v.product_type)];
  parts.push(v.is_default ? "Variante predeterminada" : "Variante: " + v.variant_name);
  if (v.sku) parts.push("SKU " + v.sku);
  if (v.product_code) parts.push("Código " + v.product_code);
  if (v.unit_code) parts.push(v.unit_code);
  return parts;
}
function variantSelectedMeta(v) {
  const parts = [productTypeLabel(v.product_type)];
  parts.push("Variante: " + (v.variant_name || "Predeterminada") + (v.is_default ? " (predeterminada)" : ""));
  if (v.sku) parts.push("SKU " + v.sku);
  if (v.product_code) parts.push("Código " + v.product_code);
  if (v.unit_code) parts.push(v.unit_code);
  return parts;
}
function pickerOptionHtml(item, i, kind, listId, activeIndex) {
  const active = i === activeIndex;
  const optId = listId + "-opt-" + i;
  if (kind === "contact") {
    return '<button type="button" id="' + esc(optId) + '" role="option" aria-selected="' + active + '" '
      + 'class="ven-picker-option' + (active ? " active" : "") + '" data-picker-option="' + i + '" tabindex="-1">'
      + '<span class="ven-picker-thumb" aria-hidden="true">' + esc(venInitials(item.name)) + "</span>"
      + '<span class="ven-picker-opt-main"><strong>' + esc(item.name || "Sin nombre") + "</strong>"
      + '<span class="ven-picker-opt-meta">' + contactMeta(item).map(esc).join(" · ") + "</span></span>"
      + '<span class="badge info">Cliente</span></button>';
  }
  const img = item.primary_image && item.primary_image.url
    ? '<img src="' + esc(item.primary_image.url) + '" alt="" loading="lazy">'
    : esc(venInitials(item.product_name));
  const multi = item.variants_count > 1
    ? '<span class="badge warning">' + esc(String(item.variants_count)) + " variantes</span>"
    : '<span class="badge badge-neutral">' + esc(productTypeLabel(item.product_type)) + "</span>";
  return '<button type="button" id="' + esc(optId) + '" role="option" aria-selected="' + active + '" '
    + 'class="ven-picker-option' + (active ? " active" : "") + '" data-picker-option="' + i + '" tabindex="-1">'
    + '<span class="ven-picker-thumb ven-picker-product-thumb" aria-hidden="true">' + img + "</span>"
    + '<span class="ven-picker-opt-main"><strong>' + esc(item.product_name || "Producto") + "</strong>"
    + '<span class="ven-picker-opt-variant">' + esc(item.variant_name || "Predeterminada") + "</span>"
    + '<span class="ven-picker-opt-meta">' + variantMeta(item).map(esc).join(" · ") + "</span></span>"
    + multi + "</button>";
}
function createRemotePicker(container, cfg) {
  cfg = cfg || {};
  const pid = "venpicker-" + (++_venPickerSeq);
  const listId = pid + "-list";
  const kind = cfg.kind || "contact";
  const pageSize = cfg.pageSize || 8;
  let selected = cfg.initial ? cfg.normalize(cfg.initial) : null;
  let results = [], activeIndex = -1, open = false, loading = false, error = "", query = "";
  let hasMore = false, reqSeq = 0, debounceTimer = null, destroyed = false, activeController = null;
  container.innerHTML = '<div class="ven-picker" data-picker-kind="' + esc(kind) + '">'
    + '<div class="ven-picker-search" data-picker-search>'
    + '<div class="ven-picker-input-wrap"><span class="ven-picker-search-ico" aria-hidden="true">⌕</span>'
    + '<input id="' + esc(pid) + '-input" class="ven-picker-input" type="search" role="combobox" '
    + 'aria-autocomplete="list" aria-expanded="false" aria-haspopup="listbox" aria-controls="' + esc(listId) + '" '
    + 'aria-label="' + esc(cfg.ariaLabel || cfg.placeholder || "Buscar") + '" autocomplete="off" '
    + 'placeholder="' + esc(cfg.placeholder || "Buscar…") + '">'
    + '<button type="button" class="ven-picker-qclear hidden" data-picker-qclear aria-label="Limpiar búsqueda">×</button></div>'
    + '<div class="ven-picker-results hidden" id="' + esc(listId) + '" role="listbox" aria-label="' + esc(cfg.ariaLabel || "Resultados") + '"></div>'
    + '<div class="ven-picker-footer"><button type="button" class="ven-picker-create btn-ghost btn-sm" data-picker-create>＋ ' + esc(cfg.createLabel || "Crear nuevo") + "</button></div></div>"
    + '<div class="ven-picker-selected hidden" data-picker-selected aria-live="polite"></div></div>';
  const root = container.firstElementChild;
  const searchEl = root.querySelector("[data-picker-search]");
  const selectedEl = root.querySelector("[data-picker-selected]");
  const input = root.querySelector(".ven-picker-input");
  const qclear = root.querySelector("[data-picker-qclear]");
  const resultsEl = root.querySelector(".ven-picker-results");
  const createBtn = root.querySelector("[data-picker-create]");

  function closeList() {
    if (!open) return;
    open = false; activeIndex = -1;
    resultsEl.classList.add("hidden");
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }
  function openList() {
    if (selected) return;
    open = true;
    resultsEl.classList.remove("hidden");
    input.setAttribute("aria-expanded", "true");
  }
  function syncActive() {
    resultsEl.querySelectorAll("[data-picker-option]").forEach((b) => {
      const i = Number(b.dataset.pickerOption);
      const on = i === activeIndex;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", String(on));
      if (on) {
        input.setAttribute("aria-activedescendant", b.id);
        try { b.scrollIntoView({block: "nearest"}); } catch (e) {}
      }
    });
    if (activeIndex < 0) input.removeAttribute("aria-activedescendant");
  }
  function renderResults() {
    if (!selected) {
      resultsEl.classList.toggle("hidden", !open);
      input.setAttribute("aria-expanded", open ? "true" : "false");
    }
    if (!open || selected) return;
    let html = "";
    if (loading && !results.length) {
      html = '<div class="ven-picker-status" role="status">Buscando…</div>';
    } else if (error) {
      html = '<div class="ven-picker-status ven-picker-error" role="alert"><span>' + esc(error) + '</span>'
        + ' <button type="button" class="btn-mini" data-picker-retry>Reintentar</button></div>';
    } else if (!results.length) {
      html = '<div class="ven-picker-status ven-picker-empty" role="status">'
        + (query ? "Sin resultados para “" + esc(query) + "”." : "No hay resultados disponibles.") + "</div>";
    } else {
      html = results.map((it, i) => pickerOptionHtml(it, i, kind, listId, activeIndex)).join("");
      if (loading) html += '<div class="ven-picker-status" role="status">Cargando más…</div>';
      else if (hasMore) html += '<button type="button" class="ven-picker-more btn-ghost btn-sm" data-picker-more>Cargar más resultados</button>';
    }
    resultsEl.innerHTML = html;
    resultsEl.querySelectorAll("[data-picker-option]").forEach((b) => {
      b.addEventListener("pointerdown", (e) => e.preventDefault());
      b.addEventListener("click", () => selectIndex(Number(b.dataset.pickerOption)));
    });
    const retry = resultsEl.querySelector("[data-picker-retry]");
    if (retry) retry.addEventListener("click", () => fetchPage(true));
    const more = resultsEl.querySelector("[data-picker-more]");
    if (more) more.addEventListener("click", () => fetchPage(false));
    syncActive();
  }
  function renderSelected() {
    if (selected) {
      searchEl.classList.add("hidden");
      selectedEl.classList.remove("hidden");
      if (kind === "contact") {
        selectedEl.innerHTML = '<div class="ven-picker-selected-card">'
          + '<span class="ven-picker-thumb" aria-hidden="true">' + esc(venInitials(selected.name)) + "</span>"
          + '<span class="ven-picker-selected-main"><strong>' + esc(selected.name) + "</strong>"
          + '<span class="ven-picker-selected-meta">' + contactMeta(selected).map(esc).join(" · ") + "</span></span>"
          + '<span class="ven-picker-selected-actions">'
          + '<button type="button" class="btn-ghost btn-sm" data-picker-change>Cambiar</button>'
          + '<button type="button" class="icon-btn ven-picker-clear" data-picker-clear aria-label="Quitar cliente seleccionado" title="Quitar">' + icon("x") + "</button>"
          + "</span></div>";
      } else {
        const img = selected.primary_image && selected.primary_image.url
          ? '<img src="' + esc(selected.primary_image.url) + '" alt="" loading="lazy">'
          : esc(venInitials(selected.product_name));
        selectedEl.innerHTML = '<div class="ven-picker-selected-card">'
          + '<span class="ven-picker-thumb ven-picker-product-thumb" aria-hidden="true">' + img + "</span>"
          + '<span class="ven-picker-selected-main"><strong>' + esc(selected.product_name) + "</strong>"
          + '<span class="ven-picker-selected-meta">' + variantSelectedMeta(selected).map(esc).join(" · ") + "</span>"
          + (selected.variants_count > 1 ? '<span class="badge warning">Producto con ' + esc(String(selected.variants_count)) + " variantes</span>" : "")
          + "</span>"
          + '<span class="ven-picker-selected-actions">'
          + '<button type="button" class="btn-ghost btn-sm" data-picker-change>Cambiar</button>'
          + '<button type="button" class="icon-btn ven-picker-clear" data-picker-clear aria-label="Quitar producto seleccionado" title="Quitar">' + icon("x") + "</button>"
          + "</span></div>";
      }
      const ch = selectedEl.querySelector("[data-picker-change]");
      if (ch) ch.addEventListener("click", () => deselect(true));
      const cl = selectedEl.querySelector("[data-picker-clear]");
      if (cl) cl.addEventListener("click", () => deselect(false));
    } else {
      selectedEl.classList.add("hidden");
      selectedEl.innerHTML = "";
      searchEl.classList.remove("hidden");
    }
  }
  function selectIndex(i) {
    const it = results[i];
    if (!it) return;
    selected = cfg.normalize ? cfg.normalize(it) : it;
    open = false; activeIndex = -1; error = "";
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    renderSelected();
    if (cfg.onChange) cfg.onChange(selected);
    const focusEl = selectedEl.querySelector("[data-picker-change]");
    if (focusEl) { try { focusEl.focus({preventScroll: true}); } catch (e) {} }
  }
  function deselect(prefill) {
    const prev = selected;
    selected = null;
    if (cfg.onChange) cfg.onChange(null);
    renderSelected();
    input.value = prefill && prev ? (kind === "contact" ? prev.name : prev.product_name) : "";
    qclear.classList.toggle("hidden", !input.value);
    openList();
    setTimeout(() => {
      try { input.focus(); if (prefill) input.select(); } catch (e) {}
      if (input.value.trim()) scheduleSearch(0);
      else if (!results.length && !loading && !error) fetchPage(true);
      else renderResults();
    }, 0);
  }
  async function fetchPage(reset) {
    if (destroyed) return;
    const seq = ++reqSeq;
    if (reset) {
      query = input.value.trim();
      results = []; activeIndex = -1; hasMore = false;
    }
    loading = true; error = "";
    if (!open) openList();
    renderResults();
    const offset = reset ? 0 : results.length;
    if (activeController) { try { activeController.abort(); } catch (e) {} }
    const controller = (typeof AbortController !== "undefined") ? new AbortController() : null;
    activeController = controller;
    try {
      const data = await cfg.fetcher(query, pageSize, offset, controller ? controller.signal : undefined);
      if (activeController === controller) activeController = null;
      if (destroyed || seq !== reqSeq) return;
      const next = (data.items || []).map((x) => cfg.normalize ? cfg.normalize(x) : x);
      results = reset ? next : results.concat(next);
      hasMore = !!data.hasMore;
      loading = false; error = "";
      if (activeIndex >= results.length) activeIndex = results.length ? 0 : -1;
      renderResults();
    } catch (e) {
      if (activeController === controller) activeController = null;
      if (destroyed || seq !== reqSeq) return;
      if (e && (e.name === "AbortError" || e.code === 20)) return;
      loading = false;
      error = (e && e.message) ? e.message : "No se pudo completar la búsqueda. Revisa la conexión.";
      if (reset) results = [];
      renderResults();
    }
  }
  function scheduleSearch(ms) {
    if (destroyed || selected) return;
    clearTimeout(debounceTimer);
    reqSeq++;
    query = input.value.trim();
    qclear.classList.toggle("hidden", !query);
    loading = true; error = ""; activeIndex = -1; results = []; hasMore = false;
    if (!open) openList();
    renderResults();
    debounceTimer = setTimeout(() => { fetchPage(true); }, ms === undefined ? 240 : ms);
  }
  input.addEventListener("focus", () => {
    if (selected) return;
    if (!input.value.trim()) return;
    openList();
    if (results.length || loading || error) renderResults();
    else fetchPage(true);
  });
  input.addEventListener("input", () => scheduleSearch());
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) { openList(); if (!results.length && !loading) fetchPage(true); return; }
      if (!results.length) return;
      activeIndex = e.key === "ArrowDown" ? (activeIndex + 1) % results.length
        : (activeIndex <= 0 ? results.length - 1 : activeIndex - 1);
      syncActive();
    } else if ((e.key === "Home" || e.key === "End") && open && results.length) {
      e.preventDefault(); activeIndex = e.key === "Home" ? 0 : results.length - 1; syncActive();
    } else if (e.key === "Enter" && open) {
      if (activeIndex >= 0 && results[activeIndex]) { e.preventDefault(); selectIndex(activeIndex); }
    } else if (e.key === "Escape" && open) {
      e.preventDefault(); e.stopPropagation(); closeList();
    } else if (e.key === "Tab") {
      closeList();
    }
  });
  qclear.addEventListener("click", () => {
    input.value = ""; qclear.classList.add("hidden"); scheduleSearch(0);
    try { input.focus(); } catch (e) {}
  });
  createBtn.addEventListener("click", () => { closeList(); if (cfg.onCreate) cfg.onCreate(api); });
  function outside(e) {
    if (!e.target || !e.target.isConnected) return;
    if (!root.contains(e.target)) closeList();
  }
  document.addEventListener("click", outside, false);
  const api = {
    getSelected: () => selected,
    setSelected: (item) => {
      selected = item ? (cfg.normalize ? cfg.normalize(item) : item) : null;
      open = false; activeIndex = -1; error = "";
      renderSelected();
      if (cfg.onChange) cfg.onChange(selected);
    },
    focusInput: () => {
      if (selected) {
        const ch = selectedEl.querySelector("[data-picker-change]");
        if (ch) ch.focus();
      } else {
        try { input.focus(); } catch (e) {}
      }
    },
    destroy: () => {
      destroyed = true;
      clearTimeout(debounceTimer); debounceTimer = null;
      reqSeq++;
      if (activeController) { try { activeController.abort(); } catch (e) {} activeController = null; }
      document.removeEventListener("click", outside, false);
    }
  };
  renderSelected();
  return api;
}

/* ---------- Creacion rapida de cliente (API oficial /api/contacts) ---------- */
function openQuickClientModal(opts) {
  opts = opts || {};
  const bodyHTML = '<form id="venQuickClientForm" novalidate>'
    + '<p class="hint">Crea el cliente con los datos mínimos. Se le asignará el rol <strong>cliente</strong> y quedará seleccionado en la cotización.</p>'
    + '<label>Nombre o razón social <span class="ven-req">*</span><input name="name" maxlength="160" autocomplete="organization" placeholder="Ej.: Comercial Pérez SRL"></label>'
    + '<div class="ven-quote-meta">'
    + '<label>Tipo<select name="type"><option value="company">Empresa</option><option value="person">Persona</option></select></label>'
    + '<label>Tipo de documento<select name="doc_type"><option value="">Sin documento</option><option value="rnc">RNC</option><option value="cedula">Cédula</option><option value="pasaporte">Pasaporte</option></select></label>'
    + "</div>"
    + '<label>Número de documento<input name="doc_number" maxlength="40" placeholder="Opcional si no eliges tipo"></label>'
    + '<div class="ven-quote-meta">'
    + '<label>Correo<input name="email" type="email" maxlength="120" autocomplete="email" placeholder="cliente@correo.do"></label>'
    + '<label>Teléfono<input name="phone" maxlength="40" autocomplete="tel" placeholder="809-000-0000"></label>'
    + "</div>"
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="ven-quote-footer"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Crear cliente y seleccionar</button></div></form>';
  ERP.modal({title: "Crear nuevo cliente", bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
    const form = panel.querySelector("#venQuickClientForm");
    const btn = panel.querySelector("[data-form-save]");
    let busy = false;
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    const typeSel = form.querySelector('[name="type"]');
    const docSel = form.querySelector('[name="doc_type"]');
    docSel.addEventListener("change", () => {
      if (docSel.value === "cedula") typeSel.value = "person";
      else if (docSel.value === "rnc") typeSel.value = "company";
    });
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (busy) return;
      formErr(panel, null);
      const fd = new FormData(form);
      const name = String(fd.get("name") || "").trim();
      const docType = String(fd.get("doc_type") || "").trim();
      const docNumber = String(fd.get("doc_number") || "").trim();
      if (!name) {
        formErr(panel, "El nombre o razón social es obligatorio.");
        const f = form.querySelector('[name="name"]'); if (f) f.focus();
        return;
      }
      if (docType && !docNumber) {
        formErr(panel, "Indica el número de documento o selecciona «Sin documento».");
        const f = form.querySelector('[name="doc_number"]'); if (f) f.focus();
        return;
      }
      const body = {name: name, type: String(fd.get("type") || "company"), roles: ["cliente"],
                    email: String(fd.get("email") || "").trim(), phone: String(fd.get("phone") || "").trim()};
      if (docType) { body.doc_type = docType; body.doc_number = docNumber; }
      busy = true; btn.disabled = true;
      ERP.setBtnLoading(btn, true, "Creando…");
      try {
        const r = await api("/erp/api/contacts", {method: "POST", body: body});
        close(true);
        toast("Cliente creado y seleccionado.");
        if (opts.onCreated) opts.onCreated(r.contact);
      } catch (err) {
        busy = false; btn.disabled = false;
        ERP.setBtnLoading(btn, false);
        formErr(panel, err && err.message ? err.message : String(err));
      }
    });
  }});
}

/* ---------- Creacion rapida de producto/servicio (API oficial /api/products) ---------- */
async function loadQuickProductLookups() {
  const [ur, cr] = await Promise.all([
    api("/erp/api/products/units", {quiet: true}),
    api("/erp/api/products/categories", {quiet: true})
  ]);
  cache.units = (ur.units || []).filter((u) => u.active !== false);
  cache.categories = (cr.categories || []).filter((c) => c.active !== false);
}
function openQuickProductModal(opts) {
  opts = opts || {};
  const bodyHTML = '<form id="venQuickProductForm" novalidate>'
    + '<p class="hint">Crea un producto o servicio simple. Se generará su variante predeterminada y se seleccionará en la línea actual.</p>'
    + '<label>Nombre <span class="ven-req">*</span><input name="name" maxlength="160" placeholder="Ej.: Servicio de instalación"></label>'
    + '<div class="ven-quote-meta">'
    + '<label>Tipo<select name="type"><option value="product">Producto</option><option value="service">Servicio</option></select></label>'
    + '<label>Código interno<input name="code" maxlength="60" placeholder="Opcional"></label>'
    + "</div>"
    + '<div class="ven-quote-meta">'
    + '<label>Unidad de medida <span class="ven-req">*</span><select name="unit_id" id="venQuickUnit" disabled><option value="">Cargando…</option></select></label>'
    + '<label>Categoría<select name="category_id" id="venQuickCategory" disabled><option value="">Cargando…</option></select></label>'
    + "</div>"
    + '<label>Descripción<input name="description" maxlength="600" placeholder="Opcional"></label>'
    + '<p class="hint">Para productos con variantes complejas, atributos múltiples o imágenes, <a href="/erp/modules/productos/" target="_blank" rel="noopener">abre el módulo Productos</a>.</p>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="ven-quote-footer"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save disabled>Crear y seleccionar</button></div></form>';
  ERP.modal({title: "Crear producto o servicio", bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
    const form = panel.querySelector("#venQuickProductForm");
    const btn = panel.querySelector("[data-form-save]");
    const unitSel = panel.querySelector("#venQuickUnit");
    const catSel = panel.querySelector("#venQuickCategory");
    let busy = false, ready = false;
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    loadQuickProductLookups().then(() => {
      const units = cache.units || [], cats = cache.categories || [];
      unitSel.innerHTML = optionsList(units, "id", (u) => u.name + " (" + u.code + ")", (units.find((u) => u.id === "uom_und") || units[0] || {}).id, "Selecciona unidad…");
      catSel.innerHTML = optionsList(cats, "id", (c) => c.name, "", "Sin categoría");
      unitSel.disabled = false; catSel.disabled = false; ready = true; btn.disabled = false;
    }).catch((err) => {
      formErr(panel, "No se pudieron cargar unidades/categorías: " + (err && err.message ? err.message : String(err)));
    });
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (busy || !ready) return;
      formErr(panel, null);
      const fd = new FormData(form);
      const name = String(fd.get("name") || "").trim();
      const unitId = String(fd.get("unit_id") || "").trim();
      if (!name) {
        formErr(panel, "El nombre es obligatorio.");
        const f = form.querySelector('[name="name"]'); if (f) f.focus();
        return;
      }
      if (!unitId) {
        formErr(panel, "Selecciona la unidad de medida.");
        unitSel.focus();
        return;
      }
      const body = {name: name, type: String(fd.get("type") || "product"),
                    code: String(fd.get("code") || "").trim(), unit_id: unitId,
                    description: String(fd.get("description") || "").trim()};
      const catId = String(fd.get("category_id") || "").trim();
      if (catId) body.category_id = catId;
      busy = true; btn.disabled = true;
      ERP.setBtnLoading(btn, true, "Creando…");
      try {
        const r = await api("/erp/api/products", {method: "POST", body: body});
        const p = r.product || {};
        const defV = (p.variants || []).find((v) => v.is_default) || (p.variants || [])[0];
        if (!defV) throw new Error("El producto creado no tiene variante predeterminada.");
        close(true);
        toast("Producto creado y seleccionado.");
        if (opts.onCreated) opts.onCreated(variantFromProduct(p, defV));
      } catch (err) {
        busy = false; btn.disabled = false;
        ERP.setBtnLoading(btn, false);
        formErr(panel, err && err.message ? err.message : String(err));
      }
    });
  }});
}

/* ---------- Cotizacion: buscadores, lineas en tarjetas y validacion ---------- */
function parseDecScaled(value, digits) {
  const s = String(value == null ? "" : value).trim();
  const re = new RegExp("^\\d+(\\.\\d{1," + digits + "})?$");
  if (!re.test(s)) return null;
  const p = s.split(".");
  const frac = ((p[1] || "") + "0".repeat(digits)).slice(0, digits);
  const n = Number(p[0]) * Math.pow(10, digits) + (frac ? Number(frac) : 0);
  return Number.isFinite(n) ? n : null;
}
function quoteLinePreview(priceCents, qtyStr, discCents, taxStr) {
  const qs = parseDecScaled(qtyStr, 4);
  const ts = parseDecScaled(taxStr, 6);
  if (qs === null || qs <= 0 || ts === null || ts > 1000000) return null;
  if (!Number.isFinite(priceCents) || !Number.isFinite(discCents)) return null;
  const gross = Math.round(priceCents * qs / 10000);
  if (discCents < 0 || discCents > gross) return null;
  const taxable = gross - discCents;
  const tax = Math.round(taxable * ts / 1000000);
  return {gross: gross, discount: discCents, tax: tax, total: taxable + tax};
}
function quoteLineRecalc(lineEl) {
  const priceRaw = lineEl.querySelector(".ven-line-price").value;
  const qty = lineEl.querySelector(".ven-line-qty").value;
  const discRaw = lineEl.querySelector(".ven-line-discount").value.trim() || "0";
  const tax = lineEl.querySelector(".ven-line-tax").value;
  const out = lineEl.querySelector("[data-line-total]");
  if (!out) return;
  try {
    const price = centsFromInput(priceRaw, "Precio unitario");
    const disc = centsFromInput(discRaw, "Descuento", {allowZero: true});
    const prev = quoteLinePreview(price, qty, disc, tax);
    out.textContent = prev ? money(prev.total) : "—";
  } catch (e) { out.textContent = "—"; }
}
function quoteLineError(lineEl, msg, field) {
  const err = lineEl.querySelector("[data-line-error]");
  if (err) { err.textContent = msg || ""; err.classList.toggle("hidden", !msg); }
  if (field) {
    field.classList.add("invalid");
    field.setAttribute("aria-invalid", "true");
  }
}
function quoteLineClearError(lineEl, field) {
  const err = lineEl.querySelector("[data-line-error]");
  if (err) { err.textContent = ""; err.classList.add("hidden"); }
  lineEl.querySelectorAll(".invalid").forEach((x) => { x.classList.remove("invalid"); x.removeAttribute("aria-invalid"); });
  if (field) { field.classList.remove("invalid"); field.removeAttribute("aria-invalid"); }
}
function collectQuoteLines(linesBox) {
  const lines = [], errors = [];
  let firstInvalid = null;
  linesBox.querySelectorAll("[data-ven-line]").forEach((lineEl) => {
    quoteLineClearError(lineEl);
    const picker = lineEl._venPicker;
    const item = picker ? picker.getSelected() : null;
    const qtyEl = lineEl.querySelector(".ven-line-qty");
    const priceEl = lineEl.querySelector(".ven-line-price");
    const discEl = lineEl.querySelector(".ven-line-discount");
    const taxEl = lineEl.querySelector(".ven-line-tax");
    let bad = false;
    if (!item) {
      quoteLineError(lineEl, "Selecciona un producto o servicio.", null);
      bad = true;
      if (!firstInvalid) firstInvalid = {lineEl: lineEl, pickerInput: picker, field: null};
    }
    const qty = qtyEl.value.trim();
    if (!/^\d+(\.\d{1,4})?$/.test(qty) || parseDecScaled(qty, 4) <= 0) {
      quoteLineError(lineEl, "Cantidad inválida: usa un número mayor que cero (hasta 4 decimales).", qtyEl);
      bad = true;
      if (!firstInvalid) firstInvalid = {lineEl: lineEl, field: qtyEl};
    }
    let price = null, disc = null;
    try { price = centsFromInput(priceEl.value, "Precio unitario"); }
    catch (err) {
      quoteLineError(lineEl, err.message, priceEl); bad = true;
      if (!firstInvalid) firstInvalid = {lineEl: lineEl, field: priceEl};
    }
    const discRaw = discEl.value.trim() || "0";
    try { disc = centsFromInput(discRaw, "Descuento", {allowZero: true}); }
    catch (err) {
      quoteLineError(lineEl, err.message, discEl); bad = true;
      if (!firstInvalid) firstInvalid = {lineEl: lineEl, field: discEl};
    }
    const tax = taxEl.value.trim() || "0.18";
    if (!/^\d+(\.\d+)?$/.test(tax) || Number(tax) < 0 || Number(tax) > 1) {
      quoteLineError(lineEl, "Impuesto inválido: usa fracción decimal (0.18 = 18%).", taxEl);
      bad = true;
      if (!firstInvalid) firstInvalid = {lineEl: lineEl, field: taxEl};
    }
    if (!bad) {
      const prev = quoteLinePreview(price, qty, disc, tax);
      if (!prev) {
        quoteLineError(lineEl, "El descuento no puede superar el importe bruto de la línea.", discEl);
        bad = true;
        if (!firstInvalid) firstInvalid = {lineEl: lineEl, field: discEl};
      }
    }
    if (bad) errors.push(lineEl);
    else lines.push({lineEl: lineEl, item: item, product_id: item.product_id, variant_id: item.id,
                     quantity: qty, unit_price: price, discount_amount: disc, tax_rate: tax});
  });
  return {lines: lines, errors: errors, firstInvalid: firstInvalid};
}
function openQuoteEditor(prefill) {
  prefill = prefill || {};
  if (!cache.clients.length) {
    // La busqueda remota no depende de la cache local; no bloquear el alta.
  }
  const today = new Date().toISOString().slice(0, 10);
  const bodyHTML = '<form id="venQuoteForm" class="ven-quote-form" novalidate>'
    + '<div class="ven-quote-scroll" data-quote-scroll>'
    + '<p class="hint ven-quote-hint">Selecciona el cliente y agrega una o más líneas. El servidor recalcula importes e impuestos al guardar.</p>'
    + '<div class="ven-quote-field">'
    + '<label class="ven-field-label" for="venQuoteClientInput">Cliente <span class="ven-req">*</span></label>'
    + '<div id="venQuoteClientPicker"></div>'
    + '<p class="ven-field-error hidden" data-client-error role="alert"></p>'
    + "</div>"
    + '<div class="ven-quote-meta">'
    + '<label>Fecha de emisión<input type="date" name="issue_date" value="' + esc(today) + '"></label>'
    + '<label>Vencimiento<input type="date" name="expiration_date"></label>'
    + "</div>"
    + '<div class="ven-quote-lines-head"><h4>Líneas de la cotización</h4><span class="hint" id="venQuoteLineCount">1 línea</span></div>'
    + '<div id="venQuoteLines" class="ven-quote-lines"></div>'
    + '<button type="button" id="venQuoteAddLine" class="btn-ghost ven-add-line">＋ Agregar línea</button>'
    + '<label class="ven-quote-notes">Notas<input name="notes" maxlength="1000" placeholder="Condiciones, vigencia o comentarios"></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + "</div>"
    + '<div class="ven-quote-footer"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Guardar cotización</button></div></form>';
  const linePickers = [];
  let clientPicker = null;
  let destroyed = false;
  ERP.modal({title: "Nueva cotización", bodyHTML: bodyHTML, fullscreen: true, onClose: () => {
    destroyed = true;
    linePickers.forEach((p) => { try { p.destroy(); } catch (e) {} });
    linePickers.length = 0;
    if (clientPicker) {
      try { clientPicker.destroy(); } catch (e) {}
      clientPicker = null;
    }
  }, onMount: (panel, close) => {
    panel.classList.add("ven-quote-modal");
    const form = panel.querySelector("#venQuoteForm");
    const scrollEl = panel.querySelector("[data-quote-scroll]");
    const linesBox = panel.querySelector("#venQuoteLines");
    const countEl = panel.querySelector("#venQuoteLineCount");
    const addBtn = panel.querySelector("#venQuoteAddLine");
    const btn = panel.querySelector("[data-form-save]");
    const clientError = panel.querySelector("[data-client-error]");
    let submitting = false;
    function showClientError(msg) {
      clientError.textContent = msg || "";
      clientError.classList.toggle("hidden", !msg);
    }
    clientPicker = createRemotePicker(panel.querySelector("#venQuoteClientPicker"), {
      kind: "contact", ariaLabel: "Buscar cliente", pageSize: 8,
      placeholder: "Buscar por nombre, RNC/cédula, teléfono o correo…",
      createLabel: "Crear nuevo cliente",
      normalize: contactItem,
      fetcher: async (term, limit, offset, signal) => {
        const params = new URLSearchParams({role: "cliente", active: "true", limit: String(limit), offset: String(offset)});
        if (term) params.set("q", term);
        const r = await api("/erp/api/contacts?" + params.toString(), {quiet: true, signal: signal});
        return {items: r.contacts || [], hasMore: !!(r.pagination && r.pagination.has_more)};
      },
      onCreate: () => openQuickClientModal({onCreated: (c) => {
        if (destroyed) return;
        const ci = contactItem(c);
        if (!cache.clients.some((x) => x.id === ci.id)) {
          cache.clients.push(ci);
          cache.clients.sort((a, b) => String(a.name).localeCompare(String(b.name), "es"));
        }
        clientPicker.setSelected(ci);
        showClientError("");
      }}),
      onChange: (val) => { if (val) showClientError(""); }
    });
    function renumberLines() {
      const els = Array.from(linesBox.querySelectorAll("[data-ven-line]"));
      els.forEach((el, i) => { const n = el.querySelector(".ven-line-number"); if (n) n.textContent = "Línea " + (i + 1); });
      if (countEl) countEl.textContent = els.length + (els.length === 1 ? " línea" : " líneas");
    }
    function addQuoteLine(initial, focus) {
      const lineEl = document.createElement("div");
      lineEl.className = "ven-quote-line";
      lineEl.setAttribute("data-ven-line", "1");
      lineEl.innerHTML = '<div class="ven-ql-head"><span class="ven-line-number">Línea</span>'
        + '<button type="button" class="icon-btn ven-line-remove" data-remove-line aria-label="Eliminar línea" title="Eliminar línea">' + icon("trash") + "</button></div>"
        + '<div class="ven-ql-product"><span class="ven-field-label">Producto o servicio <span class="ven-req">*</span></span>'
        + '<div class="ven-line-product-picker"></div></div>'
        + '<div class="ven-ql-fields">'
        + '<label>Cantidad<input class="ven-line-qty" inputmode="decimal" value="1" aria-label="Cantidad"></label>'
        + '<label>Precio unitario<input class="ven-line-price" inputmode="decimal" placeholder="0.00" aria-label="Precio unitario"></label>'
        + '<label>Descuento<input class="ven-line-discount" inputmode="decimal" value="0" aria-label="Descuento"></label>'
        + '<label>Impuesto<input class="ven-line-tax" inputmode="decimal" value="0.18" aria-label="Impuesto"></label>'
        + "</div>"
        + '<div class="ven-ql-total"><span>Total de línea</span><strong data-line-total>RD$ 0.00</strong></div>'
        + '<p class="ven-line-error hidden" data-line-error role="alert"></p>';
      linesBox.appendChild(lineEl);
      const linePicker = createRemotePicker(lineEl.querySelector(".ven-line-product-picker"), {
        kind: "variant", ariaLabel: "Buscar producto o servicio", pageSize: 8,
        placeholder: "Buscar por nombre, código o SKU…",
        createLabel: "Crear producto o servicio",
        normalize: variantItem,
        fetcher: async (term, limit, offset, signal) => {
          const params = new URLSearchParams({limit: String(limit), offset: String(offset)});
          if (term) params.set("q", term);
          const r = await api("/erp/api/sales/variants?" + params.toString(), {quiet: true, signal: signal});
          return {items: r.variants || [], hasMore: !!(r.pagination && r.pagination.has_more)};
        },
        onCreate: () => {
          if (!isAdmin) {
            toast("Solo administradores pueden crear productos o servicios.", true);
            return;
          }
          openQuickProductModal({onCreated: (item) => {
            if (destroyed) return;
            const vi = variantItem(item);
            if (!cache.variants.some((x) => x.id === vi.id)) cache.variants.push(vi);
            linePicker.setSelected(vi);
          }});
        },
        onChange: () => { quoteLineClearError(lineEl); quoteLineRecalc(lineEl); }
      });
      lineEl._venPicker = linePicker;
      linePickers.push(linePicker);
      lineEl.querySelectorAll(".ven-line-qty,.ven-line-price,.ven-line-discount,.ven-line-tax").forEach((inp) => {
        inp.addEventListener("input", () => { quoteLineClearError(lineEl, inp); quoteLineRecalc(lineEl); });
      });
      lineEl.querySelector("[data-remove-line]").addEventListener("click", () => {
        const idx = Array.from(linesBox.querySelectorAll("[data-ven-line]")).indexOf(lineEl);
        linePicker.destroy();
        const pi = linePickers.indexOf(linePicker);
        if (pi > -1) linePickers.splice(pi, 1);
        lineEl.remove();
        renumberLines();
        const rest = Array.from(linesBox.querySelectorAll("[data-ven-line]"));
        if (rest.length) {
          const nextEl = rest[Math.min(idx, rest.length - 1)];
          if (nextEl && nextEl._venPicker) nextEl._venPicker.focusInput();
        } else {
          try { addBtn.focus(); } catch (e) {}
        }
      });
      if (initial) linePicker.setSelected(initial);
      quoteLineRecalc(lineEl);
      renumberLines();
      if (focus) setTimeout(() => { try { linePicker.focusInput(); } catch (e) {} }, 30);
      return lineEl;
    }
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    addBtn.addEventListener("click", () => addQuoteLine(null, true));
    addQuoteLine(null, false);
    panel.addEventListener("focusin", (e) => {
      if (!scrollEl.contains(e.target)) return;
      setTimeout(() => {
        try { e.target.scrollIntoView({block: "nearest", inline: "nearest"}); } catch (err) {}
      }, 80);
    });
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (submitting || destroyed) return;
      formErr(panel, null);
      showClientError("");
      const client = clientPicker.getSelected();
      let firstInvalid = null;
      if (!client) {
        showClientError("Selecciona un cliente para la cotización.");
        firstInvalid = {pickerInput: clientPicker};
      }
      const res = collectQuoteLines(linesBox);
      if (!res.lines.length && !res.errors.length) {
        formErr(panel, "Agrega al menos una línea a la cotización.");
        addBtn.focus();
        return;
      }
      if (firstInvalid || res.firstInvalid) {
        const inv = firstInvalid || res.firstInvalid;
        if (res.firstInvalid) formErr(panel, "Revisa los campos marcados en las líneas.");
        if (inv.pickerInput) inv.pickerInput.focusInput();
        else if (inv.field) { try { inv.field.focus(); } catch (err) {} }
        else if (inv.picker && inv.picker.focusInput) inv.picker.focusInput();
        return;
      }
      const fd = new FormData(form);
      const body = {
        contact_id: client.id,
        issue_date: String(fd.get("issue_date") || ""),
        expiration_date: String(fd.get("expiration_date") || ""),
        notes: String(fd.get("notes") || ""),
        lines: res.lines.map((l) => ({product_id: l.product_id, variant_id: l.variant_id,
                                      quantity: l.quantity, unit_price: l.unit_price,
                                      discount_amount: l.discount_amount, tax_rate: l.tax_rate}))
      };
      submitting = true; btn.disabled = true;
      ERP.setBtnLoading(btn, true, "Guardando…");
      try {
        await api("/erp/api/sales/quotes", {method: "POST", body: body});
        close(true);
        toast("Cotización creada.");
        pages.cotizaciones = 1;
        if (currentTab === "cotizaciones") await loadQuotes(); else if (ERP.setActiveTab) ERP.setActiveTab("cotizaciones");
      } catch (err) {
        submitting = false; btn.disabled = false;
        ERP.setBtnLoading(btn, false);
        formErr(panel, err && err.message ? err.message : String(err));
        const fe = panel.querySelector("[data-form-err]");
        if (fe) { try { fe.scrollIntoView({block: "nearest"}); } catch (e2) {} }
      }
    });
    setTimeout(() => { try { clientPicker.focusInput(); } catch (e) {} }, 80);
  }});
}

/* ================= PEDIDOS ================= */
function orderRowHtml(o) {
  const meta = [dmyDate(o.issue_date), o.branch_name || branchName(o.branch_id) || "Sucursal", o.currency];
  const sub = (o.quote_id ? "Desde cotización" : "Pedido directo") + (o.notes ? " · " + o.notes : "");
  return itemOpen(o.id, "order", o.number + " · " + (o.contact_name || "Cliente"), meta, sub, money(o.grand_total), o.status);
}
async function loadOrders() {
  venShowBanner("ordersBanner", null);
  const box = $("#ordersList");
  if (!box) return;
  if (!box._loaded) box.innerHTML = skeletonHtml();
  const params = new URLSearchParams({limit: String(VEN_LIMIT), offset: String((pages.pedidos - 1) * VEN_LIMIT)});
  const q = ($("#ordersSearch").value || "").trim();
  const st = $("#ordersStatusFilter").value || "";
  if (q) params.set("q", q);
  if (st) params.set("status", st);
  let r;
  try { r = await api("/erp/api/sales/orders?" + params.toString(), {quiet: true}); }
  catch (e) { box.innerHTML = ""; box._loaded = true; venShowBanner("ordersBanner", e, venBannerRetry("ordersBanner", loadOrders)); return; }
  box._loaded = true;
  rows.orders = {};
  const list = r.orders || [];
  list.forEach((x) => { rows.orders[x.id] = x; });
  box.innerHTML = list.length ? list.map(orderRowHtml).join("") :
    emptyHtml(q || st ? "Sin resultados con estos filtros." : "Aún no hay pedidos.",
      q || st ? "Prueba otro término o limpia los filtros." : "Crea un pedido directo o convierte una cotización aceptada.");
  bindRows(box, rows.orders, (x) => openOrderDetail(x.id), (x, anchor) => orderMenu(x, anchor));
  if (pagers.pedidos) pagers.pedidos.set(pages.pedidos, (r.pagination || {}).total || 0, VEN_LIMIT);
}
function orderMenu(o, anchor) {
  const items = [{label: "Ver detalle", onClick: () => openOrderDetail(o.id)}];
  if (o.status === "draft") {
    items.push({label: "Confirmar pedido", onClick: () => openOrderConfirmModal(o)});
    items.push({label: "Eliminar borrador", danger: true, onClick: () => deleteOrder(o)});
  } else if (["confirmed", "partially_fulfilled", "fulfilled"].includes(o.status)) {
    items.push({label: "Despachar", onClick: () => openDispatchModal(o)});
  }
  if (!["draft", "cancelled"].includes(o.status) && !["invoiced"].includes(o.status)) {
    items.push({label: "Crear factura", onClick: () => openInvoiceEditor({sales_order_id: o.id})});
  }
  if (["draft", "confirmed"].includes(o.status)) {
    items.push({label: "Cancelar pedido", danger: true, onClick: () => openCancelOrderModal(o)});
  }
  ERP.menu(anchor, items);
}
async function deleteOrder(o) {
  const ok = await confirmDialog({title: "Eliminar pedido", message: "¿Eliminar el borrador " + o.number + "?", confirmText: "Eliminar", danger: true});
  if (!ok) return;
  try { await api("/erp/api/sales/orders/" + o.id, {method: "DELETE"}); toast("Pedido eliminado."); await loadOrders(); }
  catch (e) { venErr(e); }
}
async function openOrderDetail(id) {
  let d;
  try { const r = await api("/erp/api/sales/orders/" + id, {quiet: true}); d = r.order; }
  catch (e) { venErr(e); return; }
  if (!d) return;
  const reservations = d.reservations || [];
  const body = '<div class="ven-print-head"><h4>Pedido ' + esc(d.number) + "</h4>"
    + "<p><strong>Cliente:</strong> " + esc(d.contact_name || d.contact_id) + "</p>"
    + "<p>Sucursal " + esc(d.branch_name || branchName(d.branch_id) || d.branch_id) + " · Emisión " + esc(dmyDate(d.issue_date))
    + (d.expected_delivery_date ? " · Entrega " + esc(dmyDate(d.expected_delivery_date)) : "") + "</p></div>"
    + '<div class="ven-badge-row">' + badgeHtml(d.status) + (d.quote_id ? '<span class="badge info">Desde cotización</span>' : "") + "</div>"
    + (d.status !== "draft" ? '<p class="ven-locked">Pedido confirmado: las líneas y condiciones quedan en solo lectura; las operaciones se realizan con acciones explícitas (despacho, facturación o cancelación).</p>' : "")
    + docLinesHtml(d.lines, {showQuantities: true}) + totalsHtml(d)
    + (reservations.length ? '<div class="ven-inline-actions">' + reservations.map((r) => '<span class="badge ' + (r.status === "active" ? "info" : "badge-neutral") + '">Reserva ' + esc(r.quantity) + " · " + esc(r.status) + "</span>").join("") + "</div>" : "")
    + '<dl class="ven-kv"><dt>Notas</dt><dd>' + esc(d.notes || "—") + "</dd><dt>Moneda</dt><dd>" + esc(d.currency) + "</dd>"
    + (d.cancel_reason ? "<dt>Motivo cancelación</dt><dd>" + esc(d.cancel_reason) + "</dd>" : "") + "</dl>";
  const actions = [];
  if (d.status === "draft") {
    actions.push({label: "Confirmar pedido", className: "btn-primary", onClick: (close) => { close(null); setTimeout(() => openOrderConfirmModal(d), 0); return false; }});
  } else if (["confirmed", "partially_fulfilled", "fulfilled"].includes(d.status)) {
    actions.push({label: "Despachar", className: "btn-primary", onClick: (close) => { close(null); setTimeout(() => openDispatchModal(d), 0); return false; }});
  }
  if (!["draft", "cancelled"].includes(d.status) && d.status !== "invoiced") {
    actions.push({label: "Crear factura", onClick: (close) => { close(null); setTimeout(() => openInvoiceEditor({sales_order_id: d.id}), 0); return false; }});
  }
  if (["draft", "confirmed"].includes(d.status)) {
    actions.push({label: "Cancelar", danger: true, onClick: (close) => { close(null); setTimeout(() => openCancelOrderModal(d), 0); return false; }});
  }
  actions.push({label: "Imprimir", onClick: () => { printDocument(); return false; }});
  actions.push({label: "Cerrar"});
  ERP.modal({title: "Pedido " + d.number, bodyHTML: body, size: "lg", actions: actions});
}
function openOrderConfirmModal(o) {
  const whDefault = (cache.warehouses.find((w) => w.branch_id === o.branch_id) || {}).id || "";
  const bodyHTML = '<form id="venOrderConfirmForm">'
    + "<p class=\"hint\">Confirmar <strong>" + esc(o.number) + "</strong>. Confirmar no despacha ni factura: solo habilita las operaciones posteriores.</p>"
    + '<label class="check-row"><input type="checkbox" name="reserve_stock"><span>Reservar existencias al confirmar</span></label>'
    + '<label>Almacén para reserva<select name="warehouse_id">' + warehouseOptions(whDefault, o.branch_id) + "</select></label>"
    + '<label>Ubicación<select name="location_id"><option value="">Sin ubicación</option></select></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Confirmar pedido</button></div></form>';
  ERP.modal({title: "Confirmar pedido " + o.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
    const form = panel.querySelector("#venOrderConfirmForm"), btn = panel.querySelector("[data-form-save]");
    const whSel = form.querySelector('[name="warehouse_id"]'), locSel = form.querySelector('[name="location_id"]');
    const refillLoc = () => { locSel.innerHTML = locationOptions("", whSel.value); };
    refillLoc(); whSel.addEventListener("change", refillLoc);
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); formErr(panel, null);
      const fd = new FormData(form);
      const reserve = !!form.querySelector('[name="reserve_stock"]').checked;
      const body = {reserve_stock: reserve, idempotency_key: idemKey("confirm")};
      if (reserve) {
        if (!whSel.value) { formErr(panel, "Selecciona el almacén para reservar."); return; }
        body.warehouse_id = whSel.value; if (locSel.value) body.location_id = locSel.value;
      }
      ERP.setBtnLoading(btn, true, "Confirmando…");
      try {
        await api("/erp/api/sales/orders/" + o.id + "/confirm", {method: "POST", body: body});
        ERP.setBtnLoading(btn, false); close(true);
        toast(reserve ? "Pedido confirmado con reserva de existencias." : "Pedido confirmado.");
        pages.pedidos = 1;
        if (currentTab === "pedidos") await loadOrders(); else if (ERP.setActiveTab) ERP.setActiveTab("pedidos");
      } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
    });
  }});
}
function openDispatchModal(o) {
  const whDefault = (cache.warehouses.find((w) => w.branch_id === o.branch_id) || {}).id || "";
  if (!cache.warehouses.some((w) => w.branch_id === o.branch_id)) {
    toast("No tienes almacenes accesibles para la sucursal del pedido.", true); return;
  }
  const bodyHTML = '<form id="venDispatchForm">'
    + "<p class=\"hint\">Despacho explícito de <strong>" + esc(o.number) + "</strong>. Genera salida física mediante Inventario solo por las cantidades indicadas (o todo lo pendiente si se dejan vacías).</p>"
    + "<label>Almacén<select name=\"warehouse_id\" required>" + warehouseOptions(whDefault, o.branch_id) + "</select></label>"
    + '<label>Ubicación<select name="location_id"><option value="">Sin ubicación</option></select></label>'
    + '<label>Fecha de despacho<input type="date" name="dispatch_date" value="' + esc(new Date().toISOString().slice(0, 10)) + '"></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Despachar</button></div></form>';
  ERP.modal({title: "Despachar pedido " + o.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
    const form = panel.querySelector("#venDispatchForm"), btn = panel.querySelector("[data-form-save]");
    const whSel = form.querySelector('[name="warehouse_id"]'), locSel = form.querySelector('[name="location_id"]');
    const refillLoc = () => { locSel.innerHTML = locationOptions("", whSel.value); };
    refillLoc(); whSel.addEventListener("change", refillLoc);
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); formErr(panel, null);
      const fd = new FormData(form);
      const body = {warehouse_id: whSel.value || "", dispatch_date: String(fd.get("dispatch_date") || ""),
                    idempotency_key: idemKey("dispatch")};
      if (locSel.value) body.location_id = locSel.value;
      if (!body.warehouse_id) { formErr(panel, "Selecciona el almacén."); return; }
      ERP.setBtnLoading(btn, true, "Despachando…");
      try {
        const r = await api("/erp/api/sales/orders/" + o.id + "/dispatch", {method: "POST", body: body});
        ERP.setBtnLoading(btn, false); close(true);
        toast("Despacho registrado: " + ((r.dispatch || {}).number || "") + ".");
        if (currentTab === "pedidos") await loadOrders(); else if (ERP.setActiveTab) ERP.setActiveTab("pedidos");
      } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
    });
  }});
}
function openCancelOrderModal(o) {
  const bodyHTML = '<form id="venCancelOrderForm">'
    + "<p class=\"hint\">Cancelar <strong>" + esc(o.number) + "</strong>. Si tenía reservas activas y no tiene operaciones, se liberarán.</p>"
    + '<label>Motivo<input name="reason" maxlength="300" placeholder="Opcional"></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Volver</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-danger btn-sm" data-form-save>Cancelar pedido</button></div></form>';
  ERP.modal({title: "Cancelar pedido " + o.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
    const form = panel.querySelector("#venCancelOrderForm"), btn = panel.querySelector("[data-form-save]");
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); formErr(panel, null);
      ERP.setBtnLoading(btn, true, "Cancelando…");
      try {
        await api("/erp/api/sales/orders/" + o.id + "/cancel", {method: "POST", body: {reason: String(new FormData(form).get("reason") || "")}});
        ERP.setBtnLoading(btn, false); close(true); toast("Pedido cancelado.");
        if (currentTab === "pedidos") await loadOrders(); else if (ERP.setActiveTab) ERP.setActiveTab("pedidos");
      } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
    });
  }});
}
function openOrderEditor() {
  if (!cache.branches.length) { toast("No tienes sucursales accesibles. Pide acceso a un administrador.", true); return; }
  const bodyHTML = '<form id="venOrderForm">'
    + "<label>Cliente<select name=\"contact_id\" required>" + clientOptions("") + "</select></label>"
    + '<div class="ven-inline-actions"><label style="flex:1">Sucursal<select name="branch_id" required>' + branchOptions(cache.branches[0].id) + "</select></label>"
    + '<label style="flex:1">Fecha<input type="date" name="issue_date" value="' + esc(new Date().toISOString().slice(0, 10)) + '"></label></div>'
    + '<label>Entrega esperada<input type="date" name="expected_delivery_date"></label>'
    + '<div class="ven-form-lines"><div id="venOrderLines"></div><button type="button" class="btn-mini" id="venOrderAddLine">＋ Agregar línea</button></div>'
    + '<label>Notas<input name="notes" maxlength="1000" placeholder="Condiciones de entrega"></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Guardar pedido</button></div></form>';
  ERP.modal({title: "Nuevo pedido", bodyHTML: bodyHTML, size: "lg", onMount: (panel, close) => {
    const form = panel.querySelector("#venOrderForm"), btn = panel.querySelector("[data-form-save]");
    bindLineEditor(panel, panel.querySelector("#venOrderLines"), panel.querySelector("#venOrderAddLine"));
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); formErr(panel, null);
      const fd = new FormData(form);
      let lines;
      try { lines = collectEditorLines(panel); } catch (err) { formErr(panel, err.message); return; }
      const contact_id = String(fd.get("contact_id") || ""), branch_id = String(fd.get("branch_id") || "");
      if (!contact_id || !branch_id) { formErr(panel, "Selecciona cliente y sucursal."); return; }
      const body = {contact_id: contact_id, branch_id: branch_id, issue_date: String(fd.get("issue_date") || ""),
                    expected_delivery_date: String(fd.get("expected_delivery_date") || ""), notes: String(fd.get("notes") || ""), lines: lines};
      ERP.setBtnLoading(btn, true, "Guardando…");
      try {
        await api("/erp/api/sales/orders", {method: "POST", body: body});
        ERP.setBtnLoading(btn, false); close(true); toast("Pedido creado.");
        pages.pedidos = 1;
        if (currentTab === "pedidos") await loadOrders(); else if (ERP.setActiveTab) ERP.setActiveTab("pedidos");
      } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
    });
  }});
}

/* ================= FACTURAS ================= */
function invoiceRowHtml(v) {
  const meta = [dmyDate(v.issue_date), v.fiscal_document_number ? "NCF " + v.fiscal_document_number : "Sin NCF", v.currency];
  const sub = "Saldo " + money(v.balance_due) + (v.paid_total ? " · Pagado " + money(v.paid_total) : "") +
    (v.credited_total ? " · Acreditado " + money(v.credited_total) : "");
  return itemOpen(v.id, "invoice", v.number + " · " + (v.contact_name || "Cliente"), meta, sub, money(v.grand_total), v.status);
}
async function loadInvoices() {
  venShowBanner("invoicesBanner", null);
  const box = $("#invoicesList");
  if (!box) return;
  if (!box._loaded) box.innerHTML = skeletonHtml();
  const params = new URLSearchParams({limit: String(VEN_LIMIT), offset: String((pages.facturas - 1) * VEN_LIMIT)});
  const q = ($("#invoicesSearch").value || "").trim();
  const st = $("#invoicesStatusFilter").value || "";
  const out = $("#invoicesOutstanding") && $("#invoicesOutstanding").checked;
  if (q) params.set("q", q);
  if (st) params.set("status", st);
  if (out) params.set("outstanding", "true");
  let r;
  try { r = await api("/erp/api/sales/invoices?" + params.toString(), {quiet: true}); }
  catch (e) { box.innerHTML = ""; box._loaded = true; venShowBanner("invoicesBanner", e, venBannerRetry("invoicesBanner", loadInvoices)); return; }
  box._loaded = true;
  rows.invoices = {};
  const list = r.invoices || [];
  list.forEach((x) => { rows.invoices[x.id] = x; });
  box.innerHTML = list.length ? list.map(invoiceRowHtml).join("") :
    emptyHtml(q || st || out ? "Sin resultados con estos filtros." : "Aún no hay facturas.",
      q || st || out ? "Prueba otro término o limpia los filtros." : "Crea una factura directa o desde un pedido.");
  bindRows(box, rows.invoices, (x) => openInvoiceDetail(x.id), (x, anchor) => invoiceMenu(x, anchor));
  if (pagers.facturas) pagers.facturas.set(pages.facturas, (r.pagination || {}).total || 0, VEN_LIMIT);
}
function invoiceMenu(v, anchor) {
  const items = [{label: "Ver factura", onClick: () => openInvoiceDetail(v.id)}];
  if (v.status === "draft") {
    items.push({label: "Emitir factura", onClick: () => openInvoiceIssueModal(v)});
    items.push({label: "Eliminar borrador", danger: true, onClick: () => deleteInvoice(v)});
  } else if (["issued", "partially_paid", "paid"].includes(v.status)) {
    if (["issued", "partially_paid"].includes(v.status)) {
      items.push({label: "Registrar cobro", onClick: () => openPaymentEditor({contact_id: v.contact_id, invoice_id: v.id, amount: fmtDecimalCents(v.balance_due)})});
    }
    items.push({label: "Crear nota de crédito", onClick: () => openCreditEditor({invoice_id: v.id})});
    items.push({label: "Crear devolución", onClick: () => openReturnEditor({invoice_id: v.id})});
    if (isAdmin && v.status === "issued" && !v.paid_total && !v.credited_total) {
      items.push({label: "Anular factura", danger: true, onClick: () => openInvoiceVoidModal(v)});
    }
  }
  ERP.menu(anchor, items);
}
async function deleteInvoice(v) {
  const ok = await confirmDialog({title: "Eliminar borrador", message: "¿Eliminar la factura en borrador " + v.number + "?", confirmText: "Eliminar", danger: true});
  if (!ok) return;
  try { await api("/erp/api/sales/invoices/" + v.id, {method: "DELETE"}); toast("Factura eliminada."); await loadInvoices(); }
  catch (e) { venErr(e); }
}
function invoicePrintHead(v) {
  const iss = v.issuer_snapshot || {}, cust = v.customer_snapshot || {};
  return '<div class="ven-print-head"><h4>' + esc(iss.legal_name || "Factura") + " · " + esc(v.number) + "</h4>"
    + (iss.rnc ? "<p><strong>RNC:</strong> " + esc(iss.rnc) + "</p>" : "")
    + "<p><strong>Cliente:</strong> " + esc(cust.name || v.contact_name || v.contact_id)
    + (cust.doc_number ? " · " + esc(cust.doc_type || "Doc.") + " " + esc(cust.doc_number) : "") + "</p>"
    + (v.fiscal_document_number ? "<p><strong>Comprobante fiscal:</strong> " + esc(v.fiscal_document_type) + " " + esc(v.fiscal_document_number) + "</p>" : "<p>Sin comprobante fiscal asignado</p>")
    + "<p>Emisión " + esc(dmyDate(v.issue_date)) + (v.due_date ? " · Vence " + esc(dmyDate(v.due_date)) : "") + "</p></div>";
}
async function openInvoiceDetail(id) {
  let d;
  try { const r = await api("/erp/api/sales/invoices/" + id, {quiet: true}); d = r.invoice; }
  catch (e) { venErr(e); return; }
  if (!d) return;
  const allocations = d.allocations || [];
  const body = invoicePrintHead(d) + '<div class="ven-badge-row">' + badgeHtml(d.status) + "</div>"
    + (d.status !== "draft" ? '<p class="ven-locked">Factura emitida inmutable: no se edita ni elimina; los ajustes se realizan con nota de crédito, devolución o anulación administrativa.</p>' : "")
    + docLinesHtml(d.lines, {showQuantities: true}) + totalsHtml(d)
    + '<dl class="ven-kv"><dt>Pagado</dt><dd class="ven-mono">' + esc(money(d.paid_total)) + "</dd>"
    + '<dt>Acreditado</dt><dd class="ven-mono">' + esc(money(d.credited_total)) + "</dd>"
    + '<dt>Saldo pendiente</dt><dd class="ven-mono"><strong>' + esc(money(d.balance_due)) + "</strong></dd>"
    + "<dt>Moneda</dt><dd>" + esc(d.currency) + "</dd>"
    + "<dt>Notas</dt><dd>" + esc(d.notes || "—") + "</dd></dl>"
    + (allocations.length ? '<h4 class="ven-section-title">Aplicaciones de cobros</h4><div class="ven-lines">' +
        allocations.map((a) => '<div class="ven-doc-line"><div class="ven-doc-desc">Pago ' + esc(a.payment_id) + " · " + esc(dmyTime(a.created_at)) +
          (a.voided_at ? " · ANULADA" : "") + '</div><div class="ven-doc-amt">' + esc(money(a.amount)) + "</div></div>").join("") + "</div>" : "");
  const actions = [];
  if (d.status === "draft") {
    actions.push({label: "Emitir factura", className: "btn-primary", onClick: (close) => { close(null); setTimeout(() => openInvoiceIssueModal(d), 0); return false; }});
    actions.push({label: "Eliminar borrador", danger: true, onClick: async (close) => {
      try { await api("/erp/api/sales/invoices/" + d.id, {method: "DELETE"}); close(true); toast("Factura eliminada."); await loadInvoices(); }
      catch (e) { venErr(e); return false; }
    }});
  } else {
    if (["issued", "partially_paid", "paid"].includes(d.status)) {
      if (["issued", "partially_paid"].includes(d.status)) {
        actions.push({label: "Registrar cobro", className: "btn-primary", onClick: (close) => { close(null); setTimeout(() => openPaymentEditor({contact_id: d.contact_id, invoice_id: d.id, amount: fmtDecimalCents(d.balance_due)}), 0); return false; }});
      }
      actions.push({label: "Nota de crédito", onClick: (close) => { close(null); setTimeout(() => openCreditEditor({invoice_id: d.id}), 0); return false; }});
      actions.push({label: "Devolución", onClick: (close) => { close(null); setTimeout(() => openReturnEditor({invoice_id: d.id}), 0); return false; }});
    }
    if (isAdmin && d.status === "issued" && !d.paid_total && !d.credited_total) {
      actions.push({label: "Anular", danger: true, onClick: (close) => { close(null); setTimeout(() => openInvoiceVoidModal(d), 0); return false; }});
    }
    actions.push({label: "Imprimir", onClick: () => { printDocument(); return false; }});
  }
  actions.push({label: "Cerrar"});
  ERP.modal({title: "Factura " + d.number, bodyHTML: body, size: "lg", actions: actions});
}
function openInvoiceEditor(pre) {
  pre = pre || {};
  const orderId = pre.sales_order_id || "";
  if (!cache.clients.length) { toast("No hay clientes activos. Crea un cliente en Contactos.", true); return; }
  const bodyHTML = '<form id="venInvoiceForm">'
    + '<label>Pedido (opcional; factura todas las cantidades pendientes)<select name="sales_order_id" id="venInvOrder"><option value="">Sin pedido (factura directa)</option></select></label>'
    + '<div id="venInvDirect">'
    + "<label>Cliente<select name=\"contact_id\">" + clientOptions("") + "</select></label>"
    + '<div class="ven-inline-actions"><label style="flex:1">Sucursal<select name="branch_id">' + branchOptions("") + "</select></label>"
    + '<label style="flex:1">Fecha<input type="date" name="issue_date" value="' + esc(new Date().toISOString().slice(0, 10)) + '"></label></div>'
    + '<div class="ven-form-lines"><div id="venInvoiceLines"></div><button type="button" class="btn-mini" id="venInvoiceAddLine">＋ Agregar línea</button></div>'
    + "</div>"
    + '<label>Vencimiento<input type="date" name="due_date"></label>'
    + '<label>Notas<input name="notes" maxlength="1000" placeholder="Observaciones de la factura"></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Guardar factura</button></div></form>';
  ERP.modal({title: "Nueva factura", bodyHTML: bodyHTML, size: "lg", onMount: (panel, close) => {
    const form = panel.querySelector("#venInvoiceForm"), btn = panel.querySelector("[data-form-save]");
    const orderSel = panel.querySelector("#venInvOrder"), direct = panel.querySelector("#venInvDirect");
    const linesBox = panel.querySelector("#venInvoiceLines");
    bindLineEditor(panel, linesBox, panel.querySelector("#venInvoiceAddLine"));
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    const toggle = () => { direct.classList.toggle("hidden", !!orderSel.value); };
    toggle(); orderSel.addEventListener("change", toggle);
    api("/erp/api/sales/orders?limit=200", {quiet: true}).then((r) => {
      const list = (r.orders || []).filter((o) => !["draft", "cancelled", "invoiced"].includes(o.status));
      orderSel.innerHTML = '<option value="">Sin pedido (factura directa)</option>' + list.map((o) =>
        '<option value="' + esc(o.id) + '"' + (o.id === orderId ? " selected" : "") + ">" + esc(o.number + " · " + (o.contact_name || "Cliente") + " · " + money(o.grand_total)) + "</option>").join("");
      toggle();
    }).catch(() => {});
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); formErr(panel, null);
      const fd = new FormData(form);
      const order_id = orderSel.value || "";
      let body;
      try {
        if (order_id) {
          body = {sales_order_id: order_id, due_date: String(fd.get("due_date") || ""), notes: String(fd.get("notes") || "")};
        } else {
          const contact_id = String(fd.get("contact_id") || "");
          if (!contact_id) throw new Error("Selecciona un cliente.");
          body = {contact_id: contact_id, branch_id: String(fd.get("branch_id") || ""),
                  issue_date: String(fd.get("issue_date") || ""), due_date: String(fd.get("due_date") || ""),
                  notes: String(fd.get("notes") || ""), lines: collectEditorLines(panel)};
        }
      } catch (err) { formErr(panel, err.message); return; }
      ERP.setBtnLoading(btn, true, "Guardando…");
      try {
        const r = await api("/erp/api/sales/invoices", {method: "POST", body: body});
        ERP.setBtnLoading(btn, false); close(true);
        toast("Factura en borrador creada.");
        pages.facturas = 1;
        if (currentTab === "facturas") await loadInvoices(); else if (ERP.setActiveTab) ERP.setActiveTab("facturas");
        if (r.invoice && r.invoice.id) setTimeout(() => openInvoiceDetail(r.invoice.id), 150);
      } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
    });
  }});
}
function openInvoiceIssueModal(inv) {
  loadSequenceCache().then(() => {
    const seqOpts = sequenceOptions(inv.fiscal_sequence_id || "");
    const bodyHTML = '<form id="venInvoiceIssueForm">'
      + "<p class=\"hint\">Emitir la factura <strong>" + esc(inv.number) + "</strong> (" + esc(money(inv.grand_total)) + "). Al emitir queda inmutable y se congela la numeración fiscal y los snapshots de cliente/emisor.</p>"
      + "<label>Secuencia fiscal (opcional si solo se requiere número comercial)<select name=\"fiscal_sequence_id\">" + seqOpts + "</select></label>"
      + '<label>Fecha de emisión<input type="date" name="issue_date" value="' + esc(inv.issue_date || new Date().toISOString().slice(0, 10)) + '"></label>'
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="submit" class="btn-primary btn-sm" data-form-save>Emitir factura</button></div></form>';
    ERP.modal({title: "Emitir factura " + inv.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
      const form = panel.querySelector("#venInvoiceIssueForm"), btn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); formErr(panel, null);
        const fd = new FormData(form);
        const seqId = String(fd.get("fiscal_sequence_id") || "");
        const seq = cache.sequences.find((s) => s.id === seqId);
        const body = {issue_date: String(fd.get("issue_date") || ""), idempotency_key: idemKey("issue")};
        if (seqId && seq) { body.fiscal_sequence_id = seqId; body.fiscal_document_type = seq.document_type; }
        ERP.setBtnLoading(btn, true, "Emitiendo…");
        try {
          const r = await api("/erp/api/sales/invoices/" + inv.id + "/issue", {method: "POST", body: body});
          ERP.setBtnLoading(btn, false); close(true);
          toast("Factura emitida" + ((r.invoice || {}).fiscal_document_number ? " · NCF " + r.invoice.fiscal_document_number : "") + ".");
          if (currentTab === "facturas") await loadInvoices(); else if (ERP.setActiveTab) ERP.setActiveTab("facturas");
          if (r.invoice && r.invoice.id) setTimeout(() => openInvoiceDetail(r.invoice.id), 180);
        } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
      });
    }});
  });
}
function openInvoiceVoidModal(v) {
  const bodyHTML = '<form id="venInvoiceVoidForm">'
    + "<p class=\"hint\">Anular la factura <strong>" + esc(v.number) + "</strong>. Solo procede emitida, sin pagos ni notas de crédito. La factura conserva su historial y queda en estado anulada.</p>"
    + '<label>Motivo (obligatorio)<textarea name="reason" rows="2" required maxlength="300"></textarea></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Volver</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-danger btn-sm" data-form-save>Anular factura</button></div></form>';
  ERP.modal({title: "Anular factura " + v.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
    const form = panel.querySelector("#venInvoiceVoidForm"), btn = panel.querySelector("[data-form-save]");
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); formErr(panel, null);
      const reason = String(new FormData(form).get("reason") || "").trim();
      if (!reason) { formErr(panel, "El motivo es obligatorio."); return; }
      ERP.setBtnLoading(btn, true, "Anulando…");
      try {
        await api("/erp/api/sales/invoices/" + v.id + "/void", {method: "POST", body: {reason: reason}});
        ERP.setBtnLoading(btn, false); close(true); toast("Factura anulada.");
        if (currentTab === "facturas") await loadInvoices(); else if (ERP.setActiveTab) ERP.setActiveTab("facturas");
      } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
    });
  }});
}

/* ================= NOTAS DE CREDITO ================= */
function creditRowHtml(n) {
  return itemOpen(n.id, "credit", n.number + " · " + (n.contact_name || "Cliente"),
    [dmyDate(n.issue_date), n.fiscal_document_number ? "NCF " + n.fiscal_document_number : "Sin NCF",
     n.invoice_number ? "Factura " + n.invoice_number : ""], n.reason || "Nota de crédito",
    money(n.grand_total), n.status);
}
async function loadCredit() {
  venShowBanner("creditBanner", null);
  const box = $("#creditList");
  if (!box) return;
  if (!box._loaded) box.innerHTML = skeletonHtml();
  const params = new URLSearchParams({limit: String(VEN_LIMIT), offset: String((pages["notas-credito"] - 1) * VEN_LIMIT)});
  const q = ($("#creditSearch").value || "").trim();
  const st = $("#creditStatusFilter").value || "";
  if (q) params.set("q", q);
  if (st) params.set("status", st);
  let r;
  try { r = await api("/erp/api/sales/credit-notes?" + params.toString(), {quiet: true}); }
  catch (e) { box.innerHTML = ""; box._loaded = true; venShowBanner("creditBanner", e, venBannerRetry("creditBanner", loadCredit)); return; }
  box._loaded = true;
  rows.credit = {};
  const list = r.credit_notes || [];
  list.forEach((x) => { rows.credit[x.id] = x; });
  box.innerHTML = list.length ? list.map(creditRowHtml).join("") :
    emptyHtml(q || st ? "Sin resultados con estos filtros." : "Aún no hay notas de crédito.",
      q || st ? "Prueba otro término o limpia los filtros." : "Crea una nota de crédito desde una factura emitida.");
  bindRows(box, rows.credit, (x) => openCreditDetail(x.id), (x, anchor) => {
    const items = [{label: "Ver detalle", onClick: () => openCreditDetail(x.id)}];
    if (x.status === "draft") {
      items.push({label: "Emitir nota", onClick: () => openCreditIssueModal(x)});
      items.push({label: "Eliminar borrador", danger: true, onClick: () => deleteCredit(x)});
    }
    ERP.menu(anchor, items);
  });
  if (pagers["notas-credito"]) pagers["notas-credito"].set(pages["notas-credito"], (r.pagination || {}).total || 0, VEN_LIMIT);
}
async function deleteCredit(n) {
  const ok = await confirmDialog({title: "Eliminar nota de crédito", message: "¿Eliminar el borrador " + n.number + "?", confirmText: "Eliminar", danger: true});
  if (!ok) return;
  try { await api("/erp/api/sales/credit-notes/" + n.id, {method: "DELETE"}); toast("Nota de crédito eliminada."); await loadCredit(); }
  catch (e) { venErr(e); }
}
async function openCreditDetail(id) {
  let d;
  try { const r = await api("/erp/api/sales/credit-notes/" + id, {quiet: true}); d = r.credit_note; }
  catch (e) { venErr(e); return; }
  if (!d) return;
  const body = '<div class="ven-print-head"><h4>Nota de crédito ' + esc(d.number) + "</h4>"
    + "<p><strong>Cliente:</strong> " + esc(d.contact_name || d.contact_id) + "</p>"
    + "<p>Factura " + esc(d.invoice_number || d.invoice_id) + " · Emisión " + esc(dmyDate(d.issue_date)) + "</p>"
    + (d.fiscal_document_number ? "<p><strong>Comprobante fiscal:</strong> " + esc(d.fiscal_document_number) + "</p>" : "") + "</div>"
    + '<div class="ven-badge-row">' + badgeHtml(d.status) + "</div>"
    + (d.status !== "draft" ? '<p class="ven-locked">Nota de crédito emitida inmutable: solo lectura e impresión.</p>' : "")
    + docLinesHtml(d.lines, {showQuantities: true}) + totalsHtml(d)
    + '<dl class="ven-kv"><dt>Motivo</dt><dd>' + esc(d.reason || "—") + "</dd><dt>Moneda</dt><dd>" + esc(d.currency) + "</dd></dl>";
  const actions = [];
  if (d.status === "draft") {
    actions.push({label: "Emitir nota", className: "btn-primary", onClick: (close) => { close(null); setTimeout(() => openCreditIssueModal(d), 0); return false; }});
  } else {
    actions.push({label: "Imprimir", onClick: () => { printDocument(); return false; }});
  }
  actions.push({label: "Cerrar"});
  ERP.modal({title: "Nota de crédito " + d.number, bodyHTML: body, size: "lg", actions: actions});
}
function openCreditIssueModal(cn) {
  loadSequenceCache().then(() => {
    const bodyHTML = '<form id="venCreditIssueForm">'
      + "<p class=\"hint\">Emitir nota de crédito <strong>" + esc(cn.number) + "</strong> por " + esc(money(cn.grand_total)) + ". Reduce el saldo acreditable de la factura y queda inmutable.</p>"
      + "<label>Secuencia fiscal (opcional)<select name=\"fiscal_sequence_id\">" + sequenceOptions("") + "</select></label>"
      + '<label>Fecha de emisión<input type="date" name="issue_date" value="' + esc(cn.issue_date || new Date().toISOString().slice(0, 10)) + '"></label>'
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="submit" class="btn-primary btn-sm" data-form-save>Emitir nota</button></div></form>';
    ERP.modal({title: "Emitir nota de crédito " + cn.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
      const form = panel.querySelector("#venCreditIssueForm"), btn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); formErr(panel, null);
        const fd = new FormData(form);
        const seqId = String(fd.get("fiscal_sequence_id") || "");
        const seq = cache.sequences.find((s) => s.id === seqId);
        const body = {issue_date: String(fd.get("issue_date") || ""), idempotency_key: idemKey("cn")};
        if (seqId && seq) { body.fiscal_sequence_id = seqId; body.fiscal_document_type = seq.document_type; }
        ERP.setBtnLoading(btn, true, "Emitiendo…");
        try {
          const r = await api("/erp/api/sales/credit-notes/" + cn.id + "/issue", {method: "POST", body: body});
          ERP.setBtnLoading(btn, false); close(true); toast("Nota de crédito emitida.");
          if (currentTab === "notas-credito") await loadCredit(); else if (ERP.setActiveTab) ERP.setActiveTab("notas-credito");
          if (r.credit_note && r.credit_note.id) setTimeout(() => openCreditDetail(r.credit_note.id), 150);
        } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
      });
    }});
  });
}
function openCreditEditor(pre) {
  pre = pre || {};
  const bodyHTML = '<form id="venCreditForm">'
    + '<label>Factura emitida<select name="invoice_id" id="venCreditInvoice" required><option value="">Cargando facturas…</option></select></label>'
    + '<label>Motivo<textarea name="reason" rows="2" required maxlength="400" placeholder="Ej.: descuento acordado o ajuste de precio"></textarea></label>'
    + '<div id="venCreditLinesBox" class="ven-form-lines"><p class="hint">Selecciona una factura para cargar sus líneas acreditables.</p></div>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Guardar nota de crédito</button></div></form>';
  ERP.modal({title: "Nueva nota de crédito", bodyHTML: bodyHTML, size: "lg", onMount: (panel, close) => {
    const form = panel.querySelector("#venCreditForm"), btn = panel.querySelector("[data-form-save]");
    const invSel = panel.querySelector("#venCreditInvoice"), linesBox = panel.querySelector("#venCreditLinesBox");
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    let currentInv = null;
    const loadInvLines = async () => {
      currentInv = null;
      if (!invSel.value) { linesBox.innerHTML = '<p class="hint">Selecciona una factura para cargar sus líneas acreditables.</p>'; return; }
      try {
        const r = await api("/erp/api/sales/invoices/" + invSel.value, {quiet: true});
        currentInv = r.invoice;
        const lines = (currentInv.lines || []).map((l) => {
          const avail = Math.max(0, Number(l.quantity) - Number(l.returned_quantity || 0) - Number(l.credited_quantity || 0));
          return {l: l, avail: avail};
        }).filter((x) => x.avail > 0);
        linesBox.innerHTML = lines.length ? lines.map((x) =>
          '<div class="ven-line-row" data-cn-line data-line-id="' + esc(x.l.id) + '">'
          + '<div><strong>' + esc(x.l.description_snapshot || "Línea") + '</strong><br><span class="hint">Facturado ' + esc(x.l.quantity) + " · Disponible " + x.avail + "</span></div>"
          + '<label>Cantidad a acreditar<input class="ven-cn-qty" inputmode="decimal" value="' + esc(String(x.avail)) + '"></label></div>').join("")
          : '<p class="hint">La factura no tiene cantidades acreditables disponibles.</p>';
      } catch (e) { linesBox.innerHTML = '<p class="form-err">' + esc(e.message || String(e)) + "</p>"; }
    };
    invSel.addEventListener("change", loadInvLines);
    api("/erp/api/sales/invoices?limit=200", {quiet: true}).then((r) => {
      const list = (r.invoices || []).filter((i) => ["issued", "partially_paid", "paid"].includes(i.status));
      invSel.innerHTML = '<option value="">Selecciona una factura…</option>' + list.map((i) =>
        '<option value="' + esc(i.id) + '"' + (i.id === pre.invoice_id ? " selected" : "") + ">" +
        esc(i.number + " · " + (i.contact_name || "Cliente") + " · saldo " + money(i.balance_due)) + "</option>").join("");
      if (pre.invoice_id) loadInvLines();
    }).catch((e) => { invSel.innerHTML = '<option value="">Error cargando facturas</option>'; });
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); formErr(panel, null);
      const fd = new FormData(form);
      const invoice_id = invSel.value || "", reason = String(fd.get("reason") || "").trim();
      if (!invoice_id) { formErr(panel, "Selecciona la factura."); return; }
      if (!reason) { formErr(panel, "El motivo es obligatorio."); return; }
      const lines = [];
      linesBox.querySelectorAll("[data-cn-line]").forEach((row) => {
        const qty = row.querySelector(".ven-cn-qty").value.trim();
        if (qty && Number(qty) > 0) lines.push({invoice_line_id: row.dataset.lineId, quantity: qty});
      });
      if (!lines.length) { formErr(panel, "Indica al menos una cantidad a acreditar."); return; }
      ERP.setBtnLoading(btn, true, "Guardando…");
      try {
        const r = await api("/erp/api/sales/credit-notes", {method: "POST", body: {invoice_id: invoice_id, reason: reason, lines: lines}});
        ERP.setBtnLoading(btn, false); close(true); toast("Nota de crédito en borrador creada.");
        pages["notas-credito"] = 1;
        if (currentTab === "notas-credito") await loadCredit(); else if (ERP.setActiveTab) ERP.setActiveTab("notas-credito");
        if (r.credit_note && r.credit_note.id) setTimeout(() => openCreditDetail(r.credit_note.id), 150);
      } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
    });
  }});
}

/* ================= DEVOLUCIONES ================= */
function returnRowHtml(r) {
  return itemOpen(r.id, "return", r.number + " · " + (r.contact_name || "Cliente"),
    [dmyDate(r.return_date), r.invoice_number ? "Factura " + r.invoice_number : "", r.branch_name || branchName(r.branch_id)],
    r.reason || "Devolución", "", r.status);
}
async function loadReturns() {
  venShowBanner("returnsBanner", null);
  const box = $("#returnsList");
  if (!box) return;
  if (!box._loaded) box.innerHTML = skeletonHtml();
  const params = new URLSearchParams({limit: String(VEN_LIMIT), offset: String((pages.devoluciones - 1) * VEN_LIMIT)});
  const q = ($("#returnsSearch").value || "").trim();
  const st = $("#returnsStatusFilter").value || "";
  if (q) params.set("q", q);
  if (st) params.set("status", st);
  let r;
  try { r = await api("/erp/api/sales/returns?" + params.toString(), {quiet: true}); }
  catch (e) { box.innerHTML = ""; box._loaded = true; venShowBanner("returnsBanner", e, venBannerRetry("returnsBanner", loadReturns)); return; }
  box._loaded = true;
  rows.returns = {};
  const list = r.returns || [];
  list.forEach((x) => { rows.returns[x.id] = x; });
  box.innerHTML = list.length ? list.map(returnRowHtml).join("") :
    emptyHtml(q || st ? "Sin resultados con estos filtros." : "Aún no hay devoluciones.",
      q || st ? "Prueba otro término o limpia los filtros." : "Crea una devolución sobre una factura emitida.");
  bindRows(box, rows.returns, (x) => openReturnDetail(x.id), (x, anchor) => {
    const items = [{label: "Ver detalle", onClick: () => openReturnDetail(x.id)}];
    if (x.status === "draft") {
      items.push({label: "Aprobar devolución", onClick: () => returnAction(x, "approve")});
      items.push({label: "Rechazar", onClick: () => openReturnReasonModal(x, "reject")});
      items.push({label: "Eliminar borrador", danger: true, onClick: () => deleteReturn(x)});
    } else if (x.status === "approved") {
      items.push({label: "Recibir físicamente", onClick: () => openReturnReceiveModal(x)});
      items.push({label: "Rechazar", onClick: () => openReturnReasonModal(x, "reject")});
      items.push({label: "Cancelar", danger: true, onClick: () => openReturnReasonModal(x, "cancel")});
    }
    ERP.menu(anchor, items);
  });
  if (pagers.devoluciones) pagers.devoluciones.set(pages.devoluciones, (r.pagination || {}).total || 0, VEN_LIMIT);
}
async function deleteReturn(r) {
  const ok = await confirmDialog({title: "Eliminar devolución", message: "¿Eliminar el borrador " + r.number + "? Se liberarán las cantidades reservadas.", confirmText: "Eliminar", danger: true});
  if (!ok) return;
  try { await api("/erp/api/sales/returns/" + r.id, {method: "DELETE"}); toast("Devolución eliminada."); await loadReturns(); }
  catch (e) { venErr(e); }
}
async function returnAction(r, action) {
  try {
    await api("/erp/api/sales/returns/" + r.id + "/" + action, {method: "POST", body: {}});
    toast(action === "approve" ? "Devolución aprobada." : "Devolución actualizada.");
    await loadReturns();
  } catch (e) { venErr(e); }
}
function openReturnReasonModal(r, action) {
  const title = action === "reject" ? "Rechazar devolución" : "Cancelar devolución";
  const bodyHTML = '<form id="venReturnReasonForm">'
    + '<p class="hint">' + (action === "reject" ? "La devolución será rechazada y se liberarán las cantidades reservadas." : "La devolución será cancelada y se liberarán las cantidades reservadas.") + "</p>"
    + '<label>Motivo (opcional)<input name="reason" maxlength="300"></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Volver</button><span class="spacer"></span>'
    + '<button type="submit" class="' + (action === "reject" ? "btn-danger" : "btn-primary") + ' btn-sm" data-form-save>' + esc(title) + "</button></div></form>";
  ERP.modal({title: title + " " + r.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
    const form = panel.querySelector("#venReturnReasonForm"), btn = panel.querySelector("[data-form-save]");
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); formErr(panel, null);
      ERP.setBtnLoading(btn, true, "Procesando…");
      try {
        await api("/erp/api/sales/returns/" + r.id + "/" + action, {method: "POST", body: {reason: String(new FormData(form).get("reason") || "")}});
        ERP.setBtnLoading(btn, false); close(true); toast(title + " completada.");
        if (currentTab === "devoluciones") await loadReturns(); else if (ERP.setActiveTab) ERP.setActiveTab("devoluciones");
      } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
    });
  }});
}
async function openReturnDetail(id) {
  let d;
  try { const r = await api("/erp/api/sales/returns/" + id, {quiet: true}); d = r.return; }
  catch (e) { venErr(e); return; }
  if (!d) return;
  const body = '<div class="ven-print-head"><h4>Devolución ' + esc(d.number) + "</h4>"
    + "<p><strong>Cliente:</strong> " + esc(d.contact_name || d.contact_id) + "</p>"
    + "<p>Factura " + esc(d.invoice_number || d.invoice_id) + " · Fecha " + esc(dmyDate(d.return_date)) + " · Sucursal " + esc(d.branch_name || branchName(d.branch_id) || d.branch_id) + "</p></div>"
    + '<div class="ven-badge-row">' + badgeHtml(d.status) + "</div>"
    + (["rejected", "cancelled", "received"].includes(d.status) ? '<p class="ven-locked">Devolución ' + esc(statusLabel(d.status).toLowerCase()) + ": historial en solo lectura.</p>" : "")
    + '<div class="ven-lines">' + (d.lines || []).map((l) => '<div class="ven-doc-line"><div class="ven-doc-desc"><strong>' + esc(l.description_snapshot || "Línea") + "</strong>"
      + "<br>Cantidad " + esc(l.quantity) + " · Condición " + esc(l.condition || "—") + " · Disposición " + esc(l.disposition) + (l.movement_id ? " · Movimiento " + esc(l.movement_id) : "") + "</div></div>").join("") + "</div>"
    + '<dl class="ven-kv"><dt>Motivo</dt><dd>' + esc(d.reason || "—") + "</dd>"
    + (d.reject_reason ? "<dt>Motivo rechazo</dt><dd>" + esc(d.reject_reason) + "</dd>" : "") + "</dl>";
  const actions = [];
  if (d.status === "draft") {
    actions.push({label: "Aprobar", className: "btn-primary", onClick: async (close) => {
      try { await api("/erp/api/sales/returns/" + d.id + "/approve", {method: "POST", body: {}}); close(true); toast("Devolución aprobada."); await loadReturns(); }
      catch (e) { venErr(e); return false; }
    }});
    actions.push({label: "Rechazar", onClick: (close) => { close(null); setTimeout(() => openReturnReasonModal(d, "reject"), 0); return false; }});
  } else if (d.status === "approved") {
    actions.push({label: "Recibir físicamente", className: "btn-primary", onClick: (close) => { close(null); setTimeout(() => openReturnReceiveModal(d), 0); return false; }});
    actions.push({label: "Cancelar", danger: true, onClick: (close) => { close(null); setTimeout(() => openReturnReasonModal(d, "cancel"), 0); return false; }});
  }
  if (d.status !== "draft") actions.push({label: "Imprimir", onClick: () => { printDocument(); return false; }});
  actions.push({label: "Cerrar"});
  ERP.modal({title: "Devolución " + d.number, bodyHTML: body, size: "lg", actions: actions});
}
function openReturnReceiveModal(r) {
  if (!cache.warehouses.length) { toast("No tienes almacenes accesibles para recibir la devolución.", true); return; }
  const whDefault = (cache.warehouses.find((w) => w.branch_id === r.branch_id) || cache.warehouses[0]).id;
  const bodyHTML = '<form id="venReturnReceiveForm">'
    + "<p class=\"hint\">Recepción física de <strong>" + esc(r.number) + "</strong>. Solo las líneas con disposición <em>restock</em> ingresan stock mediante un movimiento de Inventario. La operación es idempotente.</p>"
    + "<label>Almacén<select name=\"warehouse_id\" required>" + warehouseOptions(whDefault, r.branch_id) + "</select></label>"
    + '<label>Ubicación<select name="location_id"><option value="">Sin ubicación</option></select></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Recibir devolución</button></div></form>';
  ERP.modal({title: "Recibir devolución " + r.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
    const form = panel.querySelector("#venReturnReceiveForm"), btn = panel.querySelector("[data-form-save]");
    const whSel = form.querySelector('[name="warehouse_id"]'), locSel = form.querySelector('[name="location_id"]');
    const refillLoc = () => { locSel.innerHTML = locationOptions("", whSel.value); };
    refillLoc(); whSel.addEventListener("change", refillLoc);
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); formErr(panel, null);
      const body = {warehouse_id: whSel.value || "", idempotency_key: idemKey("return-recv")};
      if (locSel.value) body.location_id = locSel.value;
      if (!body.warehouse_id) { formErr(panel, "Selecciona el almacén."); return; }
      ERP.setBtnLoading(btn, true, "Recibiendo…");
      try {
        await api("/erp/api/sales/returns/" + r.id + "/receive", {method: "POST", body: body});
        ERP.setBtnLoading(btn, false); close(true); toast("Devolución recibida físicamente.");
        if (currentTab === "devoluciones") await loadReturns(); else if (ERP.setActiveTab) ERP.setActiveTab("devoluciones");
      } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
    });
  }});
}
function openReturnEditor(pre) {
  pre = pre || {};
  const bodyHTML = '<form id="venReturnForm">'
    + '<label>Factura emitida<select name="invoice_id" id="venReturnInvoice" required><option value="">Cargando facturas…</option></select></label>'
    + '<label>Motivo<input name="reason" maxlength="400" placeholder="Ej.: producto defectuoso o entrega incorrecta"></label>'
    + '<div id="venReturnLinesBox" class="ven-form-lines"><p class="hint">Selecciona una factura para cargar sus líneas devolubles.</p></div>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Guardar devolución</button></div></form>';
  ERP.modal({title: "Nueva devolución", bodyHTML: bodyHTML, size: "lg", onMount: (panel, close) => {
    const form = panel.querySelector("#venReturnForm"), btn = panel.querySelector("[data-form-save]");
    const invSel = panel.querySelector("#venReturnInvoice"), linesBox = panel.querySelector("#venReturnLinesBox");
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    let currentInv = null;
    const loadInvLines = async () => {
      currentInv = null;
      if (!invSel.value) { linesBox.innerHTML = '<p class="hint">Selecciona una factura para cargar sus líneas devolubles.</p>'; return; }
      try {
        const r = await api("/erp/api/sales/invoices/" + invSel.value, {quiet: true});
        currentInv = r.invoice;
        const lines = (currentInv.lines || []).map((l) => ({l: l, avail: Math.max(0, Number(l.quantity) - Number(l.returned_quantity || 0) - Number(l.credited_quantity || 0))})).filter((x) => x.avail > 0);
        linesBox.innerHTML = lines.length ? lines.map((x) =>
          '<div class="ven-line-row" data-ret-line data-line-id="' + esc(x.l.id) + '">'
          + '<div><strong>' + esc(x.l.description_snapshot || "Línea") + '</strong><br><span class="hint">Facturado ' + esc(x.l.quantity) + " · Disponible " + x.avail + "</span></div>"
          + '<label>Cantidad<input class="ven-ret-qty" inputmode="decimal" value="' + esc(String(x.avail)) + '"></label>'
          + '<label>Condición<input class="ven-ret-cond" maxlength="80" placeholder="bueno"></label>'
          + '<label>Disposición<select class="ven-ret-disp"><option value="restock">Reintegrar a stock</option><option value="discard">Descartar</option><option value="quarantine">Cuarentena</option></select></label></div>').join("")
          : '<p class="hint">La factura no tiene cantidades disponibles para devolución.</p>';
      } catch (e) { linesBox.innerHTML = '<p class="form-err">' + esc(e.message || String(e)) + "</p>"; }
    };
    invSel.addEventListener("change", loadInvLines);
    api("/erp/api/sales/invoices?limit=200", {quiet: true}).then((r) => {
      const list = (r.invoices || []).filter((i) => ["issued", "partially_paid", "paid"].includes(i.status));
      invSel.innerHTML = '<option value="">Selecciona una factura…</option>' + list.map((i) =>
        '<option value="' + esc(i.id) + '"' + (i.id === pre.invoice_id ? " selected" : "") + ">" +
        esc(i.number + " · " + (i.contact_name || "Cliente")) + "</option>").join("");
      if (pre.invoice_id) loadInvLines();
    }).catch(() => { invSel.innerHTML = '<option value="">Error cargando facturas</option>'; });
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); formErr(panel, null);
      const fd = new FormData(form);
      const invoice_id = invSel.value || "";
      if (!invoice_id) { formErr(panel, "Selecciona la factura."); return; }
      const lines = [];
      linesBox.querySelectorAll("[data-ret-line]").forEach((row) => {
        const qty = row.querySelector(".ven-ret-qty").value.trim();
        if (qty && Number(qty) > 0) lines.push({invoice_line_id: row.dataset.lineId, quantity: qty,
          condition: row.querySelector(".ven-ret-cond").value.trim() || "bueno",
          disposition: row.querySelector(".ven-ret-disp").value || "restock"});
      });
      if (!lines.length) { formErr(panel, "Indica al menos una cantidad a devolver."); return; }
      const body = {invoice_id: invoice_id, reason: String(fd.get("reason") || ""), lines: lines};
      const retBranch = (currentInv && currentInv.branch_id) || (cache.branches[0] || {}).id || "";
      if (retBranch) body.branch_id = retBranch;
      ERP.setBtnLoading(btn, true, "Guardando…");
      try {
        const r = await api("/erp/api/sales/returns", {method: "POST", body: body});
        ERP.setBtnLoading(btn, false); close(true); toast("Devolución en borrador creada.");
        pages.devoluciones = 1;
        if (currentTab === "devoluciones") await loadReturns(); else if (ERP.setActiveTab) ERP.setActiveTab("devoluciones");
        if (r.return && r.return.id) setTimeout(() => openReturnDetail(r.return.id), 150);
      } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
    });
  }});
}

/* ================= COBROS ================= */
function paymentRowHtml(p) {
  const meta = [dmyDate(p.payment_date), p.payment_method_name || p.payment_method_id, p.reference || "Sin referencia"];
  return itemOpen(p.id, "payment", p.number + " · " + (p.contact_name || "Cliente"), meta,
    "Cobro al cliente", money(p.amount), p.status);
}
async function loadPayments() {
  venShowBanner("paymentsBanner", null);
  const box = $("#paymentsList");
  if (!box) return;
  if (!box._loaded) box.innerHTML = skeletonHtml();
  const params = new URLSearchParams({limit: String(VEN_LIMIT), offset: String((pages.cobros - 1) * VEN_LIMIT)});
  const q = ($("#paymentsSearch").value || "").trim();
  const st = $("#paymentsStatusFilter").value || "";
  if (q) params.set("q", q);
  if (st) params.set("status", st);
  let r;
  try { r = await api("/erp/api/sales/payments?" + params.toString(), {quiet: true}); }
  catch (e) { box.innerHTML = ""; box._loaded = true; venShowBanner("paymentsBanner", e, venBannerRetry("paymentsBanner", loadPayments)); return; }
  box._loaded = true;
  rows.payments = {};
  const list = r.payments || [];
  list.forEach((x) => { rows.payments[x.id] = x; });
  box.innerHTML = list.length ? list.map(paymentRowHtml).join("") :
    emptyHtml(q || st ? "Sin resultados con estos filtros." : "Aún no hay cobros.",
      q || st ? "Prueba otro término o limpia los filtros." : "Registra un cobro de cliente y aplícalo a sus facturas.");
  bindRows(box, rows.payments, (x) => openPaymentDetail(x.id), (x, anchor) => {
    const items = [{label: "Ver detalle", onClick: () => openPaymentDetail(x.id)}];
    if (x.status === "draft") {
      items.push({label: "Contabilizar", onClick: () => postPayment(x)});
      items.push({label: "Eliminar borrador", danger: true, onClick: () => deletePayment(x)});
    } else if (x.status === "posted" && isAdmin) {
      items.push({label: "Anular pago", danger: true, onClick: () => openPaymentVoidModal(x)});
    }
    ERP.menu(anchor, items);
  });
  if (pagers.cobros) pagers.cobros.set(pages.cobros, (r.pagination || {}).total || 0, VEN_LIMIT);
}
async function postPayment(p) {
  try {
    await api("/erp/api/sales/payments/" + p.id + "/post", {method: "POST", body: {idempotency_key: idemKey("postpay")}});
    toast("Cobro contabilizado."); await loadPayments();
  } catch (e) { venErr(e); }
}
async function deletePayment(p) {
  const ok = await confirmDialog({title: "Eliminar cobro", message: "¿Eliminar el borrador " + p.number + "?", confirmText: "Eliminar", danger: true});
  if (!ok) return;
  try { await api("/erp/api/sales/payments/" + p.id, {method: "DELETE"}); toast("Cobro eliminado."); await loadPayments(); }
  catch (e) { venErr(e); }
}
async function openPaymentDetail(id) {
  let d;
  try { const r = await api("/erp/api/sales/payments/" + id, {quiet: true}); d = r.payment; }
  catch (e) { venErr(e); return; }
  if (!d) return;
  const ftx = d.financial_transaction;
  const body = '<div class="ven-print-head"><h4>Cobro ' + esc(d.number) + "</h4>"
    + "<p><strong>Cliente:</strong> " + esc(d.contact_name || d.contact_id) + "</p>"
    + "<p>Fecha " + esc(dmyDate(d.payment_date)) + " · Método " + esc(d.payment_method_name || d.payment_method_id) + "</p></div>"
    + '<div class="ven-badge-row">' + badgeHtml(d.status) + "</div>"
    + (d.status === "posted" ? '<p class="ven-locked">Cobro contabilizado: la transacción financiera es única y el pago no se edita; si corresponde, un administrador puede anularlo.</p>' : "")
    + '<dl class="ven-kv"><dt>Importe</dt><dd class="ven-mono"><strong>' + esc(money(d.amount)) + "</strong></dd>"
    + "<dt>Moneda</dt><dd>" + esc(d.currency) + "</dd><dt>Referencia</dt><dd>" + esc(d.reference || "—") + "</dd>"
    + "<dt>Notas</dt><dd>" + esc(d.notes || "—") + "</dd>"
    + (d.void_reason ? "<dt>Motivo anulación</dt><dd>" + esc(d.void_reason) + "</dd>" : "")
    + (ftx ? "<dt>Transacción financiera</dt><dd>" + esc(ftx.id + " · " + ftx.status + " · " + money(ftx.amount_cents)) + "</dd>" : "") + "</dl>"
    + '<h4 class="ven-section-title">Aplicaciones</h4>'
    + '<div class="ven-lines">' + ((d.allocations || []).length ? d.allocations.map((a) =>
        '<div class="ven-doc-line"><div class="ven-doc-desc">Factura ' + esc(a.invoice_number || a.invoice_id) + (a.voided_at ? " · ANULADA" : "") +
        '</div><div class="ven-doc-amt">' + esc(money(a.amount)) + "</div></div>").join("") : '<p class="hint">Sin aplicaciones (pago anticipado o a cuenta).</p>') + "</div>";
  const actions = [];
  if (d.status === "draft") {
    actions.push({label: "Contabilizar", className: "btn-primary", onClick: async (close) => {
      try { await api("/erp/api/sales/payments/" + d.id + "/post", {method: "POST", body: {idempotency_key: idemKey("postpay")}});
        close(true); toast("Cobro contabilizado."); await loadPayments(); } catch (e) { venErr(e); return false; }
    }});
  } else if (d.status === "posted" && isAdmin) {
    actions.push({label: "Anular pago", danger: true, onClick: (close) => { close(null); setTimeout(() => openPaymentVoidModal(d), 0); return false; }});
  }
  if (d.status === "posted") actions.push({label: "Imprimir", onClick: () => { printDocument(); return false; }});
  actions.push({label: "Cerrar"});
  ERP.modal({title: "Cobro " + d.number, bodyHTML: body, size: "lg", actions: actions});
}
function openPaymentVoidModal(p) {
  const bodyHTML = '<form id="venPaymentVoidForm">'
    + "<p class=\"hint\">Anular el cobro <strong>" + esc(p.number) + "</strong> por " + esc(money(p.amount)) + ". Se revierten sus aplicaciones y la transacción financiera asociada; las facturas recuperan el saldo.</p>"
    + '<label>Motivo<input name="reason" maxlength="300" placeholder="Ej.: pago duplicado"></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Volver</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-danger btn-sm" data-form-save>Anular pago</button></div></form>';
  ERP.modal({title: "Anular cobro " + p.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
    const form = panel.querySelector("#venPaymentVoidForm"), btn = panel.querySelector("[data-form-save]");
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); formErr(panel, null);
      ERP.setBtnLoading(btn, true, "Anulando…");
      try {
        await api("/erp/api/sales/payments/" + p.id + "/void", {method: "POST", body: {reason: String(new FormData(form).get("reason") || "")}});
        ERP.setBtnLoading(btn, false); close(true); toast("Cobro anulado.");
        if (currentTab === "cobros") await loadPayments(); else if (ERP.setActiveTab) ERP.setActiveTab("cobros");
      } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
    });
  }});
}
function openPaymentEditor(pre) {
  pre = pre || {};
  if (!cache.clients.length) { toast("No hay clientes activos. Crea un cliente en Contactos.", true); return; }
  if (!cache.methods.length) { toast("No hay métodos de pago activos.", true); return; }
  const bodyHTML = '<form id="venPaymentForm">'
    + "<label>Cliente<select name=\"contact_id\" required>" + clientOptions(pre.contact_id || "") + "</select></label>"
    + '<div class="ven-inline-actions"><label style="flex:1">Método de pago<select name="payment_method_id" required>' + methodOptions((cache.methods[0] || {}).id) + "</select></label>"
    + '<label style="flex:1">Fecha<input type="date" name="payment_date" value="' + esc(new Date().toISOString().slice(0, 10)) + '"></label></div>'
    + '<label>Importe (RD$)<input name="amount" inputmode="decimal" required value="' + esc(pre.amount || "") + '" placeholder="0.00"></label>'
    + '<label>Referencia<input name="reference" maxlength="120" placeholder="Nro. transferencia, cheque o recibo"></label>'
    + '<label>Factura a aplicar (opcional)<select name="invoice_id" id="venPayInvoice"><option value="">Pago anticipado / a cuenta</option></select></label>'
    + '<label>Importe a aplicar (vacío = todo el cobro)<input name="allocation_amount" inputmode="decimal" placeholder="0.00"></label>'
    + '<label class="check-row"><input type="checkbox" name="post" checked><span>Contabilizar inmediatamente (genera FinancialTransaction y aplica)</span></label>'
    + '<label>Notas<input name="notes" maxlength="500"></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Guardar cobro</button></div></form>';
  ERP.modal({title: "Nuevo cobro", bodyHTML: bodyHTML, size: "lg", onMount: (panel, close) => {
    const form = panel.querySelector("#venPaymentForm"), btn = panel.querySelector("[data-form-save]");
    const invSel = panel.querySelector("#venPayInvoice");
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    api("/erp/api/sales/invoices?outstanding=true&limit=200", {quiet: true}).then((r) => {
      const list = r.invoices || [];
      invSel.innerHTML = '<option value="">Pago anticipado / a cuenta</option>' + list.map((i) =>
        '<option value="' + esc(i.id) + '"' + (i.id === pre.invoice_id ? " selected" : "") + ">" +
        esc(i.number + " · " + (i.contact_name || "Cliente") + " · saldo " + money(i.balance_due)) + "</option>").join("");
    }).catch(() => {});
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); formErr(panel, null);
      const fd = new FormData(form);
      const contact_id = String(fd.get("contact_id") || "");
      if (!contact_id) { formErr(panel, "Selecciona un cliente."); return; }
      let amountCents;
      try { amountCents = centsFromInput(fd.get("amount"), "Importe"); } catch (err) { formErr(panel, err.message); return; }
      const post = !!form.querySelector('[name="post"]').checked;
      const body = {contact_id: contact_id, payment_method_id: String(fd.get("payment_method_id") || ""),
                    payment_date: String(fd.get("payment_date") || ""), amount: amountCents,
                    reference: String(fd.get("reference") || ""), notes: String(fd.get("notes") || ""),
                    post: post, idempotency_key: idemKey("pay")};
      if (!body.payment_method_id) { formErr(panel, "Selecciona el método de pago."); return; }
      if (invSel.value) {
        let allocCents = amountCents;
        const rawAlloc = String(fd.get("allocation_amount") || "").trim();
        if (rawAlloc) { try { allocCents = centsFromInput(rawAlloc, "Importe a aplicar"); } catch (err) { formErr(panel, err.message); return; } }
        body.allocations = [{invoice_id: invSel.value, amount: allocCents}];
      }
      ERP.setBtnLoading(btn, true, "Guardando…");
      try {
        const r = await api("/erp/api/sales/payments", {method: "POST", body: body});
        ERP.setBtnLoading(btn, false); close(true);
        toast(post ? "Cobro contabilizado." : "Cobro en borrador creado.");
        pages.cobros = 1;
        if (currentTab === "cobros") await loadPayments(); else if (ERP.setActiveTab) ERP.setActiveTab("cobros");
        if (r.payment && r.payment.id) setTimeout(() => openPaymentDetail(r.payment.id), 180);
      } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
    });
  }});
}

/* ================= SECUENCIAS FISCALES ================= */
function sequenceRowHtml(s) {
  const meta = ["Tipo " + s.document_type, "Prefijo " + (s.prefix || "(vacío)"), "Rango " + s.range_start + "–" + s.range_end,
                "Próximo " + s.next_number];
  const sub = (s.valid_from ? "Desde " + dmyDate(s.valid_from) : "Sin inicio") +
    (s.valid_until ? " · Hasta " + dmyDate(s.valid_until) : " · Sin vencimiento") +
    (s.issued_count !== undefined ? " · Emitidos " + s.issued_count : "");
  return '<div class="item compact ven-item" data-ven-kind="sequence" data-ven-id="' + esc(s.id) + '">'
    + '<div class="ven-open" style="cursor:default">'
    + '<span class="avatar ven-avatar" aria-hidden="true">' + esc(venInitials(s.document_type)) + "</span>"
    + '<span class="item-main"><span class="item-title">' + esc(s.document_type) + " · " + esc(s.prefix || "(sin prefijo)") + "</span>"
    + '<span class="item-meta">' + meta.map((x) => "<span>" + esc(x) + "</span>").join('<span aria-hidden="true">·</span>') + "</span>"
    + '<span class="ven-seq-meta">' + esc(sub) + "</span></span></div>"
    + '<div class="item-side">' + badgeHtml(s.status)
    + '<button type="button" class="icon-btn ven-more" data-ven-menu="' + esc(s.id) + '" aria-label="Acciones de la secuencia ' + esc(s.document_type) + '" title="Acciones" aria-haspopup="menu">' + icon("moreVertical") + "</button>"
    + "</div></div>";
}
async function loadSequences() {
  const note = $("#seqAdminNote"), area = $("#seqAdminArea");
  if (!isAdmin) {
    if (note) note.classList.remove("hidden");
    if (area) area.classList.add("hidden");
    return;
  }
  if (note) note.classList.add("hidden");
  if (area) area.classList.remove("hidden");
  venShowBanner("seqBanner", null);
  const box = $("#seqList");
  if (!box) return;
  if (!box._loaded) box.innerHTML = skeletonHtml();
  const params = new URLSearchParams({limit: String(VEN_LIMIT), offset: String((pages.secuencias - 1) * VEN_LIMIT)});
  const q = ($("#seqSearch").value || "").trim();
  const st = $("#seqStatusFilter").value || "";
  if (q) params.set("q", q);
  if (st) params.set("status", st);
  let r;
  try { r = await api("/erp/api/sales/fiscal-sequences?" + params.toString(), {quiet: true}); }
  catch (e) { box.innerHTML = ""; box._loaded = true; venShowBanner("seqBanner", e, venBannerRetry("seqBanner", loadSequences)); return; }
  box._loaded = true;
  cache.sequences = r.sequences || [];
  rows.sequences = {};
  const list = r.sequences || [];
  list.forEach((x) => { rows.sequences[x.id] = x; });
  box.innerHTML = list.length ? list.map(sequenceRowHtml).join("") :
    emptyHtml(q || st ? "Sin resultados con estos filtros." : "Aún no hay secuencias fiscales configuradas.",
      q || st ? "Prueba otro término o limpia los filtros." : "Configura un rango y vigencia para emitir facturas con NCF/e-CF.");
  box.querySelectorAll("[data-ven-menu]").forEach((b) => b.addEventListener("click", () => {
    const s = rows.sequences[b.dataset.venMenu]; if (!s) return;
    const items = [];
    if (s.status === "active") items.push({label: "Desactivar", onClick: () => patchSequenceStatus(s, "inactive")});
    else if (s.status === "inactive") items.push({label: "Activar", onClick: () => patchSequenceStatus(s, "active")});
    items.push({label: "Eliminar", danger: true, onClick: () => deleteSequence(s)});
    ERP.menu(b, items);
  }));
  if (pagers.secuencias) pagers.secuencias.set(pages.secuencias, (r.pagination || {}).total || 0, VEN_LIMIT);
}
async function patchSequenceStatus(s, status) {
  try {
    await api("/erp/api/sales/fiscal-sequences/" + s.id, {method: "PATCH", body: {status: status}});
    toast("Secuencia actualizada: " + statusLabel(status) + "."); await loadSequences();
  } catch (e) { venErr(e); }
}
async function deleteSequence(s) {
  const ok = await confirmDialog({title: "Eliminar secuencia", message: "¿Eliminar la secuencia " + s.document_type + " prefijo " + s.prefix + "? No se puede eliminar si tiene documentos emitidos.", confirmText: "Eliminar", danger: true});
  if (!ok) return;
  try { await api("/erp/api/sales/fiscal-sequences/" + s.id, {method: "DELETE"}); toast("Secuencia eliminada."); await loadSequences(); }
  catch (e) { venErr(e); }
}
function openSequenceEditor() {
  const bodyHTML = '<form id="venSequenceForm">'
    + '<div class="ven-inline-actions"><label style="flex:1">Tipo de documento<input name="document_type" required maxlength="20" placeholder="B01, B02, ECF31…"></label>'
    + '<label style="flex:1">Prefijo<input name="prefix" maxlength="20" placeholder="B01"></label></div>'
    + '<div class="ven-inline-actions"><label style="flex:1">Inicio de rango<input name="range_start" inputmode="numeric" required placeholder="1"></label>'
    + '<label style="flex:1">Fin de rango<input name="range_end" inputmode="numeric" required placeholder="100"></label></div>'
    + '<div class="ven-inline-actions"><label style="flex:1">Válida desde<input type="date" name="valid_from"></label>'
    + '<label style="flex:1">Válida hasta<input type="date" name="valid_until"></label></div>'
    + '<label>Estado<select name="status"><option value="active">Activa</option><option value="inactive">Inactiva</option></select></label>'
    + '<p class="hint">La numeración fiscal es independiente de la numeración comercial y se asigna de forma atómica sin reutilizar números.</p>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>Guardar secuencia</button></div></form>';
  ERP.modal({title: "Nueva secuencia fiscal", bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
    const form = panel.querySelector("#venSequenceForm"), btn = panel.querySelector("[data-form-save]");
    panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); formErr(panel, null);
      const fd = new FormData(form);
      const rs = Number(String(fd.get("range_start") || "").trim());
      const re = Number(String(fd.get("range_end") || "").trim());
      if (!Number.isInteger(rs) || !Number.isInteger(re) || rs < 1 || re < rs) { formErr(panel, "Rango inválido: enteros con inicio >= 1 y fin >= inicio."); return; }
      const body = {document_type: String(fd.get("document_type") || "").trim().toUpperCase(),
                    prefix: String(fd.get("prefix") || "").trim(), range_start: rs, range_end: re,
                    valid_from: String(fd.get("valid_from") || ""), valid_until: String(fd.get("valid_until") || ""),
                    status: String(fd.get("status") || "active")};
      ERP.setBtnLoading(btn, true, "Guardando…");
      try {
        await api("/erp/api/sales/fiscal-sequences", {method: "POST", body: body});
        ERP.setBtnLoading(btn, false); close(true); toast("Secuencia fiscal creada.");
        pages.secuencias = 1;
        if (currentTab === "secuencias") await loadSequences(); else if (ERP.setActiveTab) ERP.setActiveTab("secuencias");
      } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
    });
  }});
}

/* ================= TABS / INIT ================= */
function loadTab(id) {
  if (id === "cotizaciones") return loadQuotes();
  if (id === "pedidos") return loadOrders();
  if (id === "facturas") return loadInvoices();
  if (id === "notas-credito") return loadCredit();
  if (id === "devoluciones") return loadReturns();
  if (id === "cobros") return loadPayments();
  if (id === "secuencias") return loadSequences();
  return loadSummary();
}
function bindSearchInput(id, tab) {
  const el = $("#" + id); if (!el) return;
  el.addEventListener("input", debounce(() => {
    if (pages[tab] !== undefined) pages[tab] = 1;
    loadTab(tab).catch(venErr);
  }, 300));
}
function bindSelect(id, tab) {
  const el = $("#" + id); if (!el) return;
  el.addEventListener("change", () => { if (pages[tab] !== undefined) pages[tab] = 1; loadTab(tab).catch(venErr); });
}
bindSearchInput("quotesSearch", "cotizaciones");
bindSelect("quotesStatusFilter", "cotizaciones");
bindSearchInput("ordersSearch", "pedidos");
bindSelect("ordersStatusFilter", "pedidos");
bindSearchInput("invoicesSearch", "facturas");
bindSelect("invoicesStatusFilter", "facturas");
const invOut = $("#invoicesOutstanding");
if (invOut) invOut.addEventListener("change", () => { pages.facturas = 1; loadInvoices().catch(venErr); });
bindSearchInput("creditSearch", "notas-credito");
bindSelect("creditStatusFilter", "notas-credito");
bindSearchInput("returnsSearch", "devoluciones");
bindSelect("returnsStatusFilter", "devoluciones");
bindSearchInput("paymentsSearch", "cobros");
bindSelect("paymentsStatusFilter", "cobros");
bindSearchInput("seqSearch", "secuencias");
bindSelect("seqStatusFilter", "secuencias");

const newQuoteBtns = ["#btnNewQuote", "#btnQuickQuote"];
newQuoteBtns.forEach((sel) => { const b = $(sel); if (b) b.addEventListener("click", () => openQuoteEditor()); });
["#btnNewOrder", "#btnQuickOrder"].forEach((sel) => { const b = $(sel); if (b) b.addEventListener("click", () => openOrderEditor()); });
["#btnNewInvoice", "#btnQuickInvoice"].forEach((sel) => { const b = $(sel); if (b) b.addEventListener("click", () => openInvoiceEditor({})); });
["#btnNewPayment", "#btnQuickPayment"].forEach((sel) => { const b = $(sel); if (b) b.addEventListener("click", () => openPaymentEditor({})); });
const btnNewCredit = $("#btnNewCredit"); if (btnNewCredit) btnNewCredit.addEventListener("click", () => openCreditEditor({}));
const btnNewReturn = $("#btnNewReturn"); if (btnNewReturn) btnNewReturn.addEventListener("click", () => openReturnEditor({}));
const btnNewSequence = $("#btnNewSequence"); if (btnNewSequence) btnNewSequence.addEventListener("click", () => openSequenceEditor());

function setMorePanelExpanded(open) {
  const root = (window.ERP && window.ERP.activeViewEl) || document;
  const top = root.querySelector("#btnMoreSections");
  if (top) top.setAttribute("aria-expanded", open ? "true" : "false");
  if (window.ERP && ERP.setModuleTabExpanded) ERP.setModuleTabExpanded("mas", open);
}
const VEN_SECONDARY_SECTIONS = [
  {id: "notas-credito", label: "Notas de crédito", icon: "undo", desc: "Correcciones y rebajas de facturas emitidas", adminOnly: false},
  {id: "devoluciones", label: "Devoluciones", icon: "refresh", desc: "Aprobación y recepción física de devoluciones", adminOnly: false},
  {id: "cobros", label: "Cobros", icon: "banknote", desc: "Pagos recibidos, aplicaciones y anulaciones", adminOnly: false},
  {id: "secuencias", label: "Secuencias fiscales", icon: "settings", desc: "Rangos y vigencias de NCF/e-CF", adminOnly: true}
];
function venSecondaryIds() { return VEN_SECONDARY_SECTIONS.map((x) => x.id); }
function syncMoreButton(sectionId) {
  const b = $("#btnMoreSections");
  if (!b) return;
  const active = venSecondaryIds().includes(sectionId);
  b.classList.toggle("active", active);
  b.setAttribute("aria-selected", active ? "true" : "false");
}
function openMorePanel(origin) {
  const viewRoot = (window.ERP && window.ERP.activeViewEl) || document;
  const trigger = origin === "bottom"
    ? viewRoot.querySelector('#moduleTabbar [data-mtab="mas"]')
    : viewRoot.querySelector("#btnMoreSections");
  const visible = VEN_SECONDARY_SECTIONS.filter((x) => !x.adminOnly || isAdmin);
  const activeId = currentTab;
  const bodyHTML = '<div id="venMoreSectionsPanel" class="ven-more-list" role="menu" aria-label="Más secciones de Ventas">'
    + visible.map((x) => {
      const active = activeId === x.id;
      return '<button type="button" role="menuitem" class="ven-more-item' + (active ? " active" : "") + '" data-more-section="' + esc(x.id) + '"' + (active ? ' aria-current="page"' : "") + '>'
        + '<span class="ven-more-item-ico" aria-hidden="true">' + icon(x.icon) + "</span>"
        + '<span class="ven-more-item-main"><strong>' + esc(x.label) + "</strong>"
        + '<span class="ven-more-item-desc">' + esc(x.desc) + "</span></span>"
        + (active ? '<span class="badge info">Actual</span>' : "")
        + "</button>";
    }).join("") + "</div>";
  setMorePanelExpanded(true);
  ERP.modal({title: "Más secciones de Ventas", bodyHTML: bodyHTML, size: "sm", onClose: () => {
    setMorePanelExpanded(false);
    if (trigger && trigger.isConnected) {
      setTimeout(() => { try { trigger.focus({preventScroll: true}); } catch (e) {} }, 30);
    }
  }, onMount: (panel, close) => {
    const box = panel.querySelector("#venMoreSectionsPanel");
    const items = Array.from(panel.querySelectorAll("[data-more-section]"));
    items.forEach((btn) => btn.addEventListener("click", () => {
      const id = btn.dataset.moreSection;
      close(null);
      setTimeout(() => { if (ERP.setActiveTab) ERP.setActiveTab(id); }, 0);
    }));
    panel.addEventListener("keydown", (e) => {
      const idx = items.indexOf(document.activeElement);
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (!items.length) return;
        const n = e.key === "ArrowDown" ? (idx + 1) % items.length : (idx <= 0 ? items.length - 1 : idx - 1);
        items[n].focus();
      } else if (e.key === "Home") { e.preventDefault(); if (items[0]) items[0].focus(); }
      else if (e.key === "End") { e.preventDefault(); if (items.length) items[items.length - 1].focus(); }
    });
    if (items.length) setTimeout(() => { try { items[0].focus(); } catch (e) {} }, 60);
  }});
}

(async function initVentas() {
  try {
    const r = await api("/erp/api/me");
    me = r.user;
    isAdmin = !!(me && (me.role === "admin" || me.is_super));
    if (me) { const av = $("#btnAvatar"); if (av) av.textContent = ((me.name || me.username || "?").trim().charAt(0) || "?").toUpperCase(); }
  } catch (e) { location.href = "/erp/"; return; }
  try { await ensureLookups(true); } catch (e) { toast(e.message || String(e), true); }
  if (isAdmin) await loadSequenceCache();
  if (ERP.paginator) {
    const cfg = [
      ["cotizaciones", "#quotesPager", loadQuotes],
      ["pedidos", "#ordersPager", loadOrders],
      ["facturas", "#invoicesPager", loadInvoices],
      ["notas-credito", "#creditPager", loadCredit],
      ["devoluciones", "#returnsPager", loadReturns],
      ["cobros", "#paymentsPager", loadPayments],
      ["secuencias", "#seqPager", loadSequences]
    ];
    cfg.forEach(([key, sel, loader]) => {
      if ($(sel)) pagers[key] = ERP.paginator($(sel), {page: 1, total: 0, pageSize: VEN_LIMIT,
        onChange: (p) => { pages[key] = p; loader().catch(venErr); }});
    });
  }
  const usp = new URLSearchParams(location.search);
  const vista = usp.get("vista") || "";
  const accion = usp.get("accion") || "";
  const qInit = (usp.get("q") || "").trim();
  if (qInit) {
    const qmap = {cotizaciones: "#quotesSearch", pedidos: "#ordersSearch", facturas: "#invoicesSearch",
                  "notas-credito": "#creditSearch", devoluciones: "#returnsSearch", cobros: "#paymentsSearch", secuencias: "#seqSearch"};
    const inp = $(qmap[vista] || "#quotesSearch");
    if (inp) inp.value = qInit;
  }
  const moreBtn = $("#btnMoreSections");
  if (moreBtn) moreBtn.addEventListener("click", () => openMorePanel("top"));
  ERP.initModuleTabs({
    tabs: [
      {id: "resumen", label: "Resumen", icon: "landmark"},
      {id: "cotizaciones", label: "Cotizaciones", icon: "file"},
      {id: "pedidos", label: "Pedidos", icon: "list"},
      {id: "facturas", label: "Facturas", icon: "receipt"},
      {id: "mas", label: "Más", icon: "moreVertical", ariaHaspopup: "dialog", go: () => openMorePanel("bottom")},
      {id: "notas-credito", label: "Notas de crédito", icon: "undo", hidden: true, parent: "mas"},
      {id: "devoluciones", label: "Devoluciones", icon: "refresh", hidden: true, parent: "mas"},
      {id: "cobros", label: "Cobros", icon: "banknote", hidden: true, parent: "mas"},
      {id: "secuencias", label: "Secuencias fiscales", icon: "settings", hidden: true, parent: "mas"}
    ],
    onTab: (id) => {
      syncMoreButton(id);
      if (!tabReady || currentTab !== id) {
        tabReady = true; currentTab = id;
        loadTab(id).catch(venErr);
      }
    }
  });
  if (vista && vista !== "resumen") setTimeout(() => { if (ERP.setActiveTab) ERP.setActiveTab(vista); }, 120);
  if (accion) {
    setTimeout(() => {
      if (accion === "cotizacion") openQuoteEditor();
      else if (accion === "pedido") openOrderEditor();
      else if (accion === "factura") openInvoiceEditor({});
      else if (accion === "cobro") openPaymentEditor({});
    }, 350);
  }
})();
window.__erpMount = () => { loadTab(currentTab || "resumen").catch(() => {}); };
