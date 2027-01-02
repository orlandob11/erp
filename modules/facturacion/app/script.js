/* Facturación: módulo independiente del ERP. Consume la API central /api/sales/*.
   La representación canónica erp.invoice.representation.v1 se comparte para
   vista previa, PDF, impresión, correo y WhatsApp. */
(function () {
  "use strict";
  const S = window.SalesShared;
  if (!S) { console.error("SalesShared no cargado"); return; }
  const qs = S.qs, qsa = S.qsa;
  const { money, dmyDate, dmyTime, venInitials, statusLabel, statusClass, badgeHtml,
    formErr, idemKey, skeletonHtml, quoteLinePreview, quoteLineRecalc, quoteLineClearError,
    collectQuoteLines, createRemotePicker, variantItem, contactItem, openQuickClientModal,
    openQuickProductModal, centsFromInput, parseDecScaled, emptyHtml } = S;
  const cache = S.cache;
  const PAGE = 20;
  const ORIGIN_LABEL = {direct: "Directo", order: "Pedido", delivery: "Entrega"};
  const returnFocus = {el: null};
  let me = null, isAdmin = false, can = {}, catalog = [];
  let settings = {template: "classic", templates: ["classic", "modern", "minimal"], color: "#0f766e",
    show_logo: true, footer: "", contact: "", terms: "Pago segun condiciones acordadas.", logo_data_url: "", issuer: {}};
  let prefs = {};
  let viewMode = "cards";
  let currentTab = "resumen", tabReady = false;
  let pages = {facturas: 1, pendientes: 1, notas: 1, fiscales: 1};
  const pagers = {};
  let pendingCache = {order: [], delivery: []};
  let lastInvoices = [];

  function hasPerm(p) { return !!(isAdmin || can[p]); }
  function showBanner(id, e, retry) {
    const b = qs("#" + id);
    if (!b) return;
    if (!e) { b.classList.add("hidden"); b.innerHTML = ""; return; }
    b.innerHTML = '<span>' + esc(e && e.message ? e.message : String(e)) + '</span>'
      + (retry ? ' <button type="button" class="btn-mini" data-retry>Reintentar</button>' : "");
    b.classList.remove("hidden");
    const rb = b.querySelector("[data-retry]");
    if (rb && retry) rb.addEventListener("click", retry);
  }
  function retryBanner(id, loader) { return () => loader().catch(() => {}); }
  function debounce(fn, ms) {
    let t = null;
    return function () {
      const args = arguments, ctx = this;
      clearTimeout(t);
      t = setTimeout(() => fn.apply(ctx, args), ms == null ? 250 : ms);
    };
  }
  function go(url) { location.href = url; }
  function safeErr(e) { if (e) toast(e && e.message ? e.message : String(e), true); }
  function permissionNote() { return "No tienes permiso para esta acción."; }
  function requirePerm(p) {
    if (hasPerm(p)) return true;
    toast(permissionNote(), true);
    return false;
  }

  function applyPermissionUI() {
    const fab = qs("#fab");
    if (fab) fab.classList.toggle("hidden", !hasPerm("sales.invoices.manage"));
    ["#btnNewInvoice", "#btnQuickInvoice"].forEach((sel) => {
      const b = qs(sel); if (b) { b.classList.toggle("hidden", !hasPerm("sales.invoices.manage")); }
    });
    const btnOrder = qs("#btnPendingOrder");
    if (btnOrder) btnOrder.classList.toggle("hidden", !hasPerm("sales.invoices.manage"));
    const btnCredit = qs("#btnNewCredit");
    if (btnCredit) btnCredit.classList.toggle("hidden", !hasPerm("sales.credit_notes.manage"));
    const btnSeq = qs("#btnNewSequence");
    if (btnSeq) btnSeq.classList.toggle("hidden", !hasPerm("sales.fiscal_sequences.manage"));
  }

  /* ================= PERMISOS, SETTINGS, PREFS ================= */
  async function loadPermissions() {
    try {
      const r = await api("/erp/api/sales/me/permissions", {quiet: true});
      can = r.can || {};
      catalog = r.catalog || [];
      isAdmin = !!r.is_admin;
    } catch (e) { can = {}; catalog = []; isAdmin = false; }
    applyPermissionUI();
  }
  async function loadSettings() {
    try {
      const r = await api("/erp/api/sales/billing-settings", {quiet: true});
      if (r && r.settings) settings = Object.assign({}, settings, r.settings);
    } catch (e) { /* la vista previa usa valores por defecto */ }
  }
  async function loadPrefs() {
    try {
      const r = await api("/erp/api/prefs", {quiet: true});
      prefs = (r && r.prefs) || {};
    } catch (e) { prefs = {}; }
    viewMode = prefs["ui.facturacion.invoices.view"] === "table" ? "table" : "cards";
    applyViewMode();
  }
  function applyViewMode() {
    const box = qs("#invoicesList");
    if (box) box.classList.toggle("fac-view-table", viewMode === "table"), box.classList.toggle("fac-view-cards", viewMode !== "table");
    qsa("[data-fac-view]").forEach((b) => {
      const on = b.getAttribute("data-fac-view") === viewMode;
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.classList.toggle("active", on);
    });
  }
  async function setViewMode(mode) {
    if (mode !== "table" && mode !== "cards") return;
    viewMode = mode;
    applyViewMode();
    if (currentTab === "facturas") renderInvoices(lastInvoices);
    try {
      await api("/erp/api/prefs", {method: "PATCH", body: {prefs: {"ui.facturacion.invoices.view": mode}}});
      prefs["ui.facturacion.invoices.view"] = mode;
    } catch (e) { toast("No se pudo guardar la preferencia de vista.", true); }
  }
  async function loadLookups() {
    const res = await Promise.allSettled([
      api("/erp/api/org/branches", {quiet: true}),
      api("/erp/api/sales/fiscal-sequences?limit=200", {quiet: true})
    ]);
    cache.branches = res[0].status === "fulfilled" ? ((res[0].value.branches || []).filter((b) => b.active !== false)) : [];
    cache.sequences = res[1].status === "fulfilled" ? (res[1].value.sequences || []) : [];
  }

  /* ================= RESUMEN ================= */
  function card(label, value, sub, id) {
    return '<div class="fac-card"><span class="fac-card-label">' + esc(label) + "</span>"
      + '<span class="fac-card-value"' + (id ? ' id="' + esc(id) + '"' : "") + ">" + esc(value) + "</span>"
      + (sub ? '<span class="fac-card-sub">' + esc(sub) + "</span>" : "") + "</div>";
  }
  async function loadSummary() {
    showBanner("facOverviewBanner", null);
    const box = qs("#facSummary"), recent = qs("#facRecentList");
    if (!box) return;
    box.innerHTML = skeletonHtml(3); if (recent) recent.innerHTML = skeletonHtml(2);
    const res = await Promise.allSettled([
      api("/erp/api/sales/finance/summary", {quiet: true}),
      api("/erp/api/sales/pending-billing?limit=100", {quiet: true}),
      api("/erp/api/sales/invoices?document_status=draft&limit=1", {quiet: true}),
      api("/erp/api/sales/invoices?limit=8", {quiet: true})
    ]);
    const fin = res[0].status === "fulfilled" ? res[0].value : {};
    const pend = res[1].status === "fulfilled" ? res[1].value : {items: [], pagination: {total: 0}};
    const drafts = res[2].status === "fulfilled" ? ((res[2].value.pagination || {}).total || 0) : 0;
    const invs = res[3].status === "fulfilled" ? (res[3].value.invoices || []) : [];
    if (res[3].status === "rejected") showBanner("facOverviewBanner", res[3].reason, retryBanner("facOverviewBanner", loadSummary));
    const pendTotal = (pend.pagination && pend.pagination.total) || (pend.items || []).length;
    const rec = fin.receivables || {};
    const recTotal = fin.receivables_total_cents != null ? fin.receivables_total_cents
      : (rec.outstanding_total_cents != null ? rec.outstanding_total_cents : (fin.receivable_total_cents || 0));
    const recCount = fin.open_invoices != null ? fin.open_invoices : (rec.count != null ? rec.count : 0);
    const overdueTotal = fin.overdue_total_cents != null ? fin.overdue_total_cents : (rec.overdue_total_cents || 0);
    const overdueCount = fin.overdue_invoices != null ? fin.overdue_invoices : (rec.overdue_count != null ? rec.overdue_count : 0);
    box.innerHTML = card("Por facturar", pendTotal, "pedidos/entregas con cantidades pendientes", "facCardPending")
      + card("Borradores", drafts, "facturas sin emitir", "facCardDrafts")
      + card("Por cobrar", money(recTotal), recCount + " factura(s) con saldo", "facCardReceivable")
      + card("Vencido", money(overdueTotal), overdueCount + " factura(s) vencida(s)", "facCardOverdue")
      + card("Estado fiscal pendiente", (fin.fiscal_pending_count != null ? fin.fiscal_pending_count : "—"), "integración fiscal preparada", "facCardFiscal");
    if (recent) {
      recent.innerHTML = invs.length ? invs.map(invoiceItemHtml).join("")
        : emptyHtml("Aún no hay facturas.", "Crea una factura directa o factura un pedido/entrega pendiente.");
      bindInvoiceRows(recent);
    }
  }

  /* ================= LISTADO DE FACTURAS ================= */
  function statusBadges(x) {
    const doc = x.document_status || "draft", fis = x.fiscal_status || "not_applicable",
      fin = x.financial_status || "not_applicable";
    return '<span class="fac-badges" aria-label="Estados de la factura">'
      + '<span class="badge ' + statusClass(doc) + '" title="Estado documental: ' + esc(statusLabel(doc)) + '">' + esc(statusLabel(doc)) + "</span>"
      + '<span class="badge ' + statusClass(fis) + '" title="Estado fiscal: ' + esc(statusLabel(fis)) + '">Fiscal: ' + esc(statusLabel(fis)) + "</span>"
      + '<span class="badge ' + statusClass(fin) + '" title="Estado financiero: ' + esc(statusLabel(fin)) + '">' + esc(statusLabel(fin)) + "</span>"
      + "</span>";
  }
  function invoiceItemHtml(x) {
    const contact = x.contact_name || "Cliente";
    const meta = [dmyDate(x.issue_date), x.fiscal_document_number ? ((x.fiscal_document_type || "Comprobante") + " " + x.fiscal_document_number) : "Sin comprobante fiscal",
      x.order_number ? "Pedido " + x.order_number : "", x.dispatch_number ? "Entrega " + x.dispatch_number : ""];
    const sub = "Total " + money(x.grand_total_cents) + (x.balance_due_cents != null ? " · Saldo " + money(x.balance_due_cents) : "");
    return '<div class="fac-item" data-fac-id="' + esc(x.id) + '">'
      + '<button type="button" class="fac-item-main" data-fac-open="' + esc(x.id) + '" aria-label="Ver factura ' + esc(x.number) + '">'
      + '<span class="fac-avatar" aria-hidden="true">' + esc(venInitials(contact)) + "</span>"
      + '<span class="fac-item-body"><span class="fac-item-title">' + esc(x.number) + " · " + esc(contact) + "</span>"
      + '<span class="fac-item-meta">' + meta.filter(Boolean).map((m) => "<span>" + esc(m) + "</span>").join('<span aria-hidden="true">·</span>') + "</span>"
      + '<span class="fac-item-sub">' + esc(sub) + "</span></span></button>"
      + '<span class="fac-item-side"><span class="fac-amount">' + esc(money(x.grand_total_cents)) + "</span>"
      + statusBadges(x) + "</span>"
      + '<button type="button" class="fac-menu-btn" data-fac-menu="' + esc(x.id) + '" aria-label="Acciones de factura ' + esc(x.number) + '" title="Acciones" aria-haspopup="menu">' + icon("moreVertical") + "</button>"
      + "</div>";
  }
  function renderInvoices(list) {
    const box = qs("#invoicesList");
    if (!box) return;
    lastInvoices = list || [];
    box.classList.toggle("fac-view-table", viewMode === "table");
    box.classList.toggle("fac-view-cards", viewMode !== "table");
    if (!list.length) {
      box.innerHTML = emptyHtml("Sin facturas para mostrar.", "Prueba con otros filtros o crea una nueva factura.");
      return;
    }
    if (viewMode === "table") {
      box.innerHTML = '<div class="fac-table-wrap"><table class="fac-table">'
        + "<thead><tr><th>Número</th><th>Cliente</th><th>Emisión</th><th>Estado documental</th><th>Estado fiscal</th><th>Estado financiero</th><th class=\"fac-right\">Total</th><th class=\"fac-right\">Saldo</th><th></th></tr></thead><tbody>"
        + list.map((x) => '<tr data-fac-row="' + esc(x.id) + '">'
          + '<td><button type="button" class="fac-row-link" data-fac-open="' + esc(x.id) + '">' + esc(x.number) + "</button></td>"
          + "<td>" + esc(x.contact_name || "Cliente") + "</td>"
          + "<td>" + esc(dmyDate(x.issue_date)) + "</td>"
          + '<td><span class="badge ' + statusClass(x.document_status || "draft") + '">' + esc(statusLabel(x.document_status || "draft")) + "</span></td>"
          + '<td><span class="badge ' + statusClass(x.fiscal_status || "not_applicable") + '">' + esc(statusLabel(x.fiscal_status || "not_applicable")) + "</span></td>"
          + '<td><span class="badge ' + statusClass(x.financial_status || "not_applicable") + '">' + esc(statusLabel(x.financial_status || "not_applicable")) + "</span></td>"
          + '<td class="fac-right">' + esc(money(x.grand_total_cents)) + "</td>"
          + '<td class="fac-right">' + esc(money(x.balance_due_cents || 0)) + "</td>"
          + '<td><button type="button" class="icon-btn" data-fac-menu="' + esc(x.id) + '" aria-label="Acciones de factura ' + esc(x.number) + '">' + icon("moreVertical") + "</button></td></tr>").join("")
        + "</tbody></table></div>";
    } else {
      box.innerHTML = list.map(invoiceItemHtml).join("");
    }
    bindInvoiceRows(box);
  }
  function findInvoice(id) { return lastInvoices.find((x) => x.id === id) || null; }
  function invoiceMenu(x, anchor) {
    const items = [{label: "Ver detalle", onClick: () => openInvoiceDetail(x.id)}];
    if (x.document_status === "draft") {
      if (hasPerm("sales.invoices.manage")) items.push({label: "Editar borrador", onClick: () => openInvoiceEditor({invoice: x})});
      if (hasPerm("sales.invoices.issue")) items.push({label: "Emitir factura", onClick: () => openIssueModal(x)});
    }
    if (x.document_status === "issued") {
      if (hasPerm("sales.invoices.download")) items.push({label: "Descargar PDF", onClick: () => downloadInvoicePdf(x.id, x.number)});
      if (hasPerm("sales.payments.manage")) items.push({label: "Cobrar en Finanzas", onClick: () => goPayInvoice(x)});
      if (hasPerm("sales.credit_notes.manage")) items.push({label: "Nota de crédito", onClick: () => openNewCreditModal(x.id)});
    }
    ERP.menu(anchor, items);
  }
  function bindInvoiceRows(box) {
    box.querySelectorAll("[data-fac-open]").forEach((b) => b.addEventListener("click", () => {
      const x = findInvoice(b.getAttribute("data-fac-open"));
      openInvoiceDetail(b.getAttribute("data-fac-open"), x);
    }));
    box.querySelectorAll("[data-fac-menu]").forEach((b) => b.addEventListener("click", (e) => {
      e.stopPropagation();
      const x = findInvoice(b.getAttribute("data-fac-menu"));
      if (x) invoiceMenu(x, b);
    }));
  }
  async function loadInvoices() {
    showBanner("invoicesBanner", null);
    const box = qs("#invoicesList");
    if (!box) return;
    if (!box._loaded) box.innerHTML = skeletonHtml(3);
    const params = new URLSearchParams({limit: String(PAGE), offset: String((pages.facturas - 1) * PAGE)});
    const q = (qs("#invoicesSearch").value || "").trim();
    const doc = qs("#invoicesStatusFilter").value || "";
    const fis = qs("#invoicesFiscalFilter").value || "";
    const fin = qs("#invoicesFinancialFilter").value || "";
    if (q) params.set("q", q);
    if (doc) params.set("document_status", doc);
    if (fis) params.set("fiscal_status", fis);
    if (fin) params.set("financial_status", fin);
    let r;
    try { r = await api("/erp/api/sales/invoices?" + params.toString(), {quiet: true}); }
    catch (e) {
      box._loaded = true; box.innerHTML = "";
      showBanner("invoicesBanner", e, retryBanner("invoicesBanner", loadInvoices));
      return;
    }
    box._loaded = true;
    renderInvoices(r.invoices || []);
    if (pagers.facturas) pagers.facturas.set(pages.facturas, (r.pagination || {}).total || 0, PAGE);
  }

  /* ================= POR FACTURAR ================= */
  async function loadPending() {
    showBanner("pendingBanner", null);
    const box = qs("#pendingList");
    if (!box) return;
    if (!box._loaded) box.innerHTML = skeletonHtml(3);
    const params = new URLSearchParams({limit: String(PAGE), offset: String((pages.pendientes - 1) * PAGE)});
    const q = (qs("#pendingSearch").value || "").trim();
    const src = qs("#pendingSourceFilter").value || "";
    if (q) params.set("q", q);
    if (src) params.set("source", src);
    let r;
    try { r = await api("/erp/api/sales/pending-billing?" + params.toString(), {quiet: true}); }
    catch (e) {
      box._loaded = true; box.innerHTML = "";
      showBanner("pendingBanner", e, retryBanner("pendingBanner", loadPending));
      return;
    }
    box._loaded = true;
    const items = r.items || [];
    if (!items.length) {
      box.innerHTML = emptyHtml(q || src ? "Sin resultados con estos filtros." : "No hay cantidades pendientes por facturar.",
        "Los pedidos confirmados y las entregas despachadas con cantidades pendientes aparecerán aquí.");
    } else {
      box.innerHTML = items.map((x) => {
        const isDelivery = x.source_type === "delivery";
        const title = (isDelivery ? "Entrega " + x.number : "Pedido " + x.number) + " · " + (x.contact_name || "Cliente");
        const lines = (x.lines || []).map((l) => (l.description_snapshot || "Línea") + " × " + l.quantity_pending);
        const meta = [dmyDate(x.date), isDelivery ? ("Pedido " + (x.order_number || "")) : "Pedido", x.branch_name || S.branchName(x.branch_id) || ""].filter(Boolean);
        return '<div class="fac-item" data-fac-pending="' + esc(x.source_type + ":" + x.source_id) + '">'
          + '<button type="button" class="fac-item-main" data-fac-pending-open="' + esc(x.source_type + ":" + x.source_id) + '" aria-label="Facturar ' + esc(title) + '">'
          + '<span class="fac-avatar" aria-hidden="true">' + esc(venInitials(x.contact_name || title)) + "</span>"
          + '<span class="fac-item-body"><span class="fac-item-title">' + esc(title) + "</span>"
          + '<span class="fac-item-meta">' + meta.map((m) => "<span>" + esc(m) + "</span>").join('<span aria-hidden="true">·</span>') + "</span>"
          + '<span class="fac-item-sub">' + esc(lines.join(" · ")) + "</span></span></button>"
          + '<span class="fac-item-side"><span class="fac-amount">' + esc(money(x.estimated_total_cents || 0)) + "</span>"
          + '<span class="badge info">' + (isDelivery ? "Entrega" : "Pedido") + " por facturar</span></span>"
          + '<button type="button" class="fac-menu-btn" data-fac-pending-menu="' + esc(x.source_type + ":" + x.source_id) + '" aria-label="Acciones de ' + esc(title) + '" title="Acciones">' + icon("moreVertical") + "</button>"
          + "</div>";
      }).join("");
      box.querySelectorAll("[data-fac-pending-open]").forEach((b) => b.addEventListener("click", () => {
        const [kind, id] = b.getAttribute("data-fac-pending-open").split(":");
        openEditorFromSource(kind, id);
      }));
      box.querySelectorAll("[data-fac-pending-menu]").forEach((b) => b.addEventListener("click", (e) => {
        e.stopPropagation();
        const [kind, id] = b.getAttribute("data-fac-pending-menu").split(":");
        ERP.menu(b, [{label: "Facturar", onClick: () => openEditorFromSource(kind, id)}]);
      }));
    }
    if (pagers.pendientes) pagers.pendientes.set(pages.pendientes, (r.pagination || {}).total || 0, PAGE);
  }
  async function fetchPendingSource(kind, force) {
    if (!force && pendingCache[kind] && pendingCache[kind].length) return pendingCache[kind];
    const apiSource = kind === "delivery" ? "delivery" : "order";
    const r = await api("/erp/api/sales/pending-billing?source=" + apiSource + "&limit=200", {quiet: true});
    pendingCache[kind] = r.items || [];
    return pendingCache[kind];
  }
  async function openEditorFromSource(kind, id) {
    if (!hasPerm("sales.invoices.manage")) { toast(permissionNote(), true); return; }
    try {
      const list = await fetchPendingSource(kind, true);
      const src = list.find((x) => x.source_id === id);
      if (!src) { toast("No hay cantidades pendientes por facturar para este origen.", true); return; }
      await openInvoiceEditor(kind === "delivery" ? {dispatch_id: id, sourceItem: src} : {order_id: id, sourceItem: src});
    } catch (e) { safeErr(e); }
  }

  /* ================= CONFIGURACIÓN / PLANTILLAS ================= */
  function openSettingsModal() {
    const canEdit = hasPerm("sales.billing_settings.manage");
    const tplLabels = S.REP_TEMPLATE_LABELS || {classic: "Clásica", modern: "Moderna", minimal: "Minimal"};
    const cur = settings.template || "classic";
    const bodyHTML = '<form id="facSettingsForm" class="fac-editor-form" novalidate>'
      + '<div class="fac-note">Personalización empresarial de la representación de facturas. Los documentos ya emitidos conservan su representación histórica congelada; estos cambios solo afectan borradores y nuevas facturas.</div>'
      + '<div class="fac-form-section"><h5>Plantilla</h5><div class="fac-template-cards" role="group" aria-label="Plantilla de factura">'
      + Object.keys(tplLabels).map((k) => '<button type="button" class="fac-template-opt' + (k === cur ? " active" : "") + '" data-tpl-opt="' + esc(k) + '" aria-pressed="' + (k === cur ? "true" : "false") + '"><strong>' + esc(tplLabels[k]) + "</strong><span>"
        + (k === "classic" ? "Encabezado sobrio y tabla clara." : k === "modern" ? "Acento de color y cabecera destacada." : "Líneas finas y sin rellenos.") + "</span></button>").join("")
      + '</div><input type="hidden" name="template" value="' + esc(cur) + '"></div>'
      + '<div class="fac-form-section"><h5>Marca y pie</h5><div class="fac-form-grid">'
      + '<label>Color empresarial<div class="fac-color-row"><input type="color" name="color" value="' + esc(settings.color || "#0f766e") + '" aria-label="Color empresarial"></div></label>'
      + '<label class="fac-check"><input type="checkbox" name="show_logo"' + (settings.show_logo ? " checked" : "") + "> Mostrar logo de la empresa</label>"
      + '<label class="fac-form-wide">Contacto en factura<input name="contact" maxlength="300" value="' + esc(settings.contact || "") + '" placeholder="Teléfono, correo o dirección de contacto"></label>'
      + '<label class="fac-form-wide">Pie de factura<input name="footer" maxlength="500" value="' + esc(settings.footer || "") + '" placeholder="Texto de cierre o agradecimiento"></label>'
      + '<label class="fac-form-wide">Condiciones de pago por defecto<input name="terms" maxlength="500" value="' + esc(settings.terms || "") + '"></label>'
      + "</div></div>"
      + '<p class="hint">La misma representación se usa para vista previa, PDF, impresión, correo y WhatsApp. Correo/WhatsApp solo preparan el mensaje localmente; no se simula envío.</p>'
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cerrar</button><span class="spacer"></span>'
      + (canEdit ? '<button type="submit" class="btn-primary btn-sm" data-form-save>Guardar configuración</button>' : "")
      + "</div></form>";
    ERP.modal({title: "Plantillas y personalización de facturación", bodyHTML: bodyHTML, size: "lg", onMount: (panel, close) => {
      const form = panel.querySelector("#facSettingsForm"), tplInput = form.querySelector('[name="template"]');
      const btn = form.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      panel.querySelectorAll("[data-tpl-opt]").forEach((b) => b.addEventListener("click", () => {
        tplInput.value = b.getAttribute("data-tpl-opt");
        panel.querySelectorAll("[data-tpl-opt]").forEach((x) => {
          const on = x === b;
          x.classList.toggle("active", on);
          x.setAttribute("aria-pressed", on ? "true" : "false");
        });
      }));
      if (!btn) return;
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); formErr(panel, null);
        const fd = new FormData(form);
        const body = {
          template: tplInput.value, color: String(fd.get("color") || "#0f766e"),
          show_logo: !!form.querySelector('[name="show_logo"]').checked,
          contact: String(fd.get("contact") || ""), footer: String(fd.get("footer") || ""),
          terms: String(fd.get("terms") || "")
        };
        ERP.setBtnLoading(btn, true, "Guardando…");
        try {
          const r = await api("/erp/api/sales/billing-settings", {method: "PATCH", body: body});
          settings = Object.assign({}, settings, r.settings || body);
          ERP.setBtnLoading(btn, false); close(true); toast("Configuración de facturación guardada.");
          if (currentTab === "resumen") await loadSummary();
          else if (currentTab === "facturas") await loadInvoices();
        } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
      });
    }});
  }

  /* ================= DETALLE DE FACTURA ================= */
  function makeMessage(channel, inv, rep) {
    const cust = rep.customer || {};
    const totals = rep.totals || {};
    const invd = rep.invoice || {};
    const issuer = rep.issuer || {};
    const company = issuer.legal_name || issuer.trade_name || "ERP";
    const saldo = inv && inv.balance_due_cents != null ? inv.balance_due_cents : (rep.payment && rep.payment.balance_due_cents);
    if (channel === "whatsapp") {
      return "Hola " + (cust.name || "cliente") + ", te compartimos la factura " + (invd.number || "") + " de " + company
        + ". Total: " + money(totals.grand_total_cents || 0) + ". Saldo pendiente: " + money(saldo || 0)
        + ". Gracias por su preferencia.";
    }
    return "Asunto: Factura " + (invd.number || "") + " — " + company + "\n\n"
      + "Hola " + (cust.name || "cliente") + ",\n\nAdjuntamos la factura " + (invd.number || "")
      + (invd.fiscal_document_number ? " (comprobante " + invd.fiscal_document_number + ")" : "") + ".\n\n"
      + "Total: " + money(totals.grand_total_cents || 0) + "\nSaldo pendiente: " + money(saldo || 0)
      + (invd.due_date ? "\nVencimiento: " + dmyDate(invd.due_date) : "") + "\n\nGracias,\n" + company;
  }
  function openPrepareMessage(channel, inv, rep) {
    rep = rep || (inv && inv.representation) || {};
    const cust = rep.customer || (inv && inv.customer_snapshot) || {};
    const isMail = channel === "email";
    const recipient = isMail ? (cust.email || "") : (cust.phone || "");
    const msg = makeMessage(channel, inv, rep);
    const bodyHTML = '<div class="fac-msg-wrap">'
      + '<div class="fac-note">Preparación local del mensaje usando la representación canónica de la factura. El ERP no envía correo ni WhatsApp automáticamente.</div>'
      + '<label>' + (isMail ? "Destinatario (correo)" : "Destinatario (teléfono)") + '<input id="facMsgRecipient" readonly value="' + esc(recipient) + '" placeholder="No registrado en el cliente"></label>'
      + '<label style="margin-top:8px">Mensaje preparado<textarea id="facMsgText" rows="8" readonly>' + esc(msg) + "</textarea></label>"
      + '<div class="fac-inline-actions">'
      + '<button type="button" class="btn-primary btn-sm" id="facCopyMessage">Copiar mensaje</button>'
      + (recipient ? '<button type="button" class="btn-ghost btn-sm" id="facCopyRecipient">Copiar destinatario</button>' : "")
      + (isMail ? '<a class="btn-ghost btn-sm" href="mailto:' + encodeURIComponent(recipient) + "?subject=" + encodeURIComponent("Factura " + ((rep.invoice || {}).number || "")) + "&body=" + encodeURIComponent(msg) + '">Abrir borrador de correo</a>' : "")
      + "</div>"
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><span class="spacer"></span><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cerrar</button></div></div>';
    ERP.modal({title: isMail ? "Preparar correo" : "Preparar WhatsApp", bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      async function copy(text, okMsg) {
        try {
          if (navigator.clipboard && navigator.clipboard.writeText) await navigator.clipboard.writeText(text);
          else throw new Error("clipboard no disponible");
          toast(okMsg);
        } catch (e) {
          const ta = panel.querySelector(isMail ? "#facMsgText" : "#facMsgText");
          if (ta) { ta.focus(); ta.select(); try { document.execCommand("copy"); toast(okMsg); } catch (e2) { formErr(panel, "Copia manualmente el contenido del mensaje."); } }
        }
      }
      const b1 = panel.querySelector("#facCopyMessage");
      if (b1) b1.addEventListener("click", () => copy(panel.querySelector("#facMsgText").value, "Mensaje copiado."));
      const b2 = panel.querySelector("#facCopyRecipient");
      if (b2) b2.addEventListener("click", () => copy(panel.querySelector("#facMsgRecipient").value, "Destinatario copiado."));
    }});
  }
  function openPrintView(rep) {
    const bodyHTML = '<div class="fac-print-wrap"><div id="facPrintArea">' + S.repHtml(rep) + "</div>"
      + '<div class="sheet-actions"><span class="spacer"></span><button type="button" class="btn-ghost btn-sm" data-print-close>Cerrar</button>'
      + '<button type="button" class="btn-primary btn-sm" id="facPrintBtn">Imprimir</button></div></div>';
    ERP.modal({title: "Imprimir factura", bodyHTML: bodyHTML, size: "lg", onMount: (panel, close) => {
      panel.querySelector("[data-print-close]").addEventListener("click", () => close(null));
      panel.querySelector("#facPrintBtn").addEventListener("click", () => window.print());
    }});
  }
  async function downloadInvoicePdf(id, number) {
    if (!requirePerm("sales.invoices.download")) return;
    try {
      const res = await fetch("/erp/api/sales/invoices/" + encodeURIComponent(id) + "/pdf", {credentials: "same-origin"});
      if (!res.ok) {
        let msg = "No se pudo descargar el PDF.";
        try { const j = await res.json(); if (j && j.error) msg = j.error; } catch (e) {}
        throw new Error(msg);
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url; a.download = (number || "factura") + ".pdf";
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1500);
      toast("PDF descargado.");
      return blob;
    } catch (e) { safeErr(e); }
  }
  function goPayInvoice(inv) {
    const p = new URLSearchParams({accion: "cobro", invoice_id: inv.id, contact_id: inv.contact_id || ""});
    if (inv.balance_due_cents != null) p.set("amount", (Number(inv.balance_due_cents) / 100).toFixed(2));
    go("/erp/modules/finanzas/?" + p.toString());
  }
  function detailStatusBox(label, status, extra) {
    return '<div class="fac-status-box" data-fac-status="' + esc(label.toLowerCase()) + '"><strong>' + esc(label) + "</strong>"
      + '<span class="badge ' + statusClass(status) + '">' + esc(statusLabel(status)) + "</span>"
      + (extra ? '<div class="fac-item-sub" style="margin-top:4px">' + esc(extra) + "</div>" : "") + "</div>";
  }
  function invoiceActionDefs(inv) {
    const doc = inv.document_status || "draft";
    const items = [];
    if (doc === "draft") {
      if (hasPerm("sales.invoices.manage")) items.push({key: "edit", label: "Editar borrador"});
      if (hasPerm("sales.invoices.issue")) items.push({key: "issue", label: "Emitir factura"});
      if (hasPerm("sales.invoices.manage")) items.push({key: "delete", label: "Eliminar borrador", danger: true});
    }
    if (doc === "issued") {
      if (inv.balance_due_cents > 0 && hasPerm("sales.payments.manage")) items.push({key: "pay", label: "Cobrar en Finanzas"});
      if (hasPerm("sales.credit_notes.manage")) items.push({key: "credit", label: "Crear nota de crédito"});
      if (hasPerm("sales.invoices.fiscal_status")) items.push({key: "fiscal", label: "Consultar estado fiscal"});
      if (hasPerm("sales.invoices.void") && !inv.paid_total_cents && !inv.credited_total_cents) {
        items.push({key: "void", label: "Anular factura", danger: true});
      }
    }
    return items;
  }
  function invoiceExportDefs(inv) {
    const doc = inv.document_status || "draft";
    const items = [];
    if (hasPerm("sales.invoices.download")) {
      items.push({key: "pdf", label: "Descargar PDF"});
      if (doc !== "draft") items.push({key: "print", label: "Imprimir"});
    }
    if (doc === "issued") {
      items.push({key: "email", label: "Preparar correo"});
      items.push({key: "whatsapp", label: "Preparar WhatsApp"});
    }
    return items;
  }
  function renderDetailBody(inv) {
    const rep = inv.representation || {document_status: inv.document_status, template: inv.template_key || "classic",
      schema: "erp.invoice.representation.v1", lines: inv.lines || [], totals: {grand_total_cents: inv.grand_total_cents},
      customer: inv.customer_snapshot || {name: inv.contact_name}, issuer: inv.issuer_snapshot || {},
      invoice: {number: inv.number, issue_date: inv.issue_date, due_date: inv.due_date, notes: inv.notes}};
    const doc = inv.document_status || "draft";
    const actionDefs = invoiceActionDefs(inv);
    const exportDefs = invoiceExportDefs(inv);
    const menus = (actionDefs.length || exportDefs.length)
      ? '<div class="fac-detail-actions fac-detail-menus" role="group" aria-label="Acciones de factura">'
        + (actionDefs.length ? '<button type="button" class="btn-ghost btn-sm fac-menu-trigger" data-inv-menu="actions" aria-haspopup="menu" aria-expanded="false" aria-label="Acciones de la factura">' + icon("moreVertical") + '<span>Acciones</span></button>' : "")
        + (exportDefs.length ? '<button type="button" class="btn-ghost btn-sm fac-menu-trigger" data-inv-menu="export" aria-haspopup="menu" aria-expanded="false" aria-label="Exportar factura">' + icon("download") + '<span>Exportar</span></button>' : "")
        + "</div>"
      : "";
    const allocRows = (inv.allocations || []).map((a) => '<div class="fac-item-sub">Cobro ' + esc(a.payment_number || a.payment_id)
      + " · " + esc(dmyDate(a.created_at)) + " · " + esc(money(a.amount_cents)) + (a.voided_at ? " (anulado)" : "") + "</div>").join("");
    return '<div class="fac-detail">'
      + '<div class="fac-detail-head"><div><strong>' + esc(inv.number) + "</strong> · " + esc(inv.contact_name || (rep.customer || {}).name || "Cliente")
      + '<div class="fac-item-sub">' + (inv.sales_order_id ? "Pedido " + esc(inv.order_number || inv.sales_order_id) : "")
      + (inv.sales_dispatch_id ? " · Entrega " + esc(inv.dispatch_number || inv.sales_dispatch_id) : "") + "</div></div>"
      + menus + "</div>"
      + '<div class="fac-status-grid">'
      + detailStatusBox("Documental", doc)
      + detailStatusBox("Fiscal", inv.fiscal_status || "not_applicable", inv.fiscal_document_number ? "Comprobante " + inv.fiscal_document_number : "Sin comprobante fiscal")
      + detailStatusBox("Financiero", inv.financial_status || "not_applicable", "Saldo " + money(inv.balance_due_cents || 0) + " · Pagado " + money(inv.paid_total_cents || 0) + (inv.credited_total_cents ? " · Acreditado " + money(inv.credited_total_cents) : ""))
      + "</div>"
      + '<dl class="fac-kv"><div><dt>Emisión</dt><dd>' + esc(dmyDate(inv.issue_date)) + "</dd></div>"
      + "<div><dt>Vencimiento</dt><dd>" + esc(inv.due_date ? dmyDate(inv.due_date) : "—") + "</dd></div>"
      + "<div><dt>Moneda</dt><dd>" + esc(inv.currency || "DOP") + "</dd></div>"
      + "<div><dt>Plantilla</dt><dd>" + esc((S.REP_TEMPLATE_LABELS || {})[inv.template_key] || inv.template_key || "Clásica") + "</dd></div></dl>"
      + (allocRows ? '<div class="fac-section-box"><strong>Cobros aplicados</strong>' + allocRows + "</div>" : "")
      + (doc === "issued" || doc === "voided" ? '<div class="fac-note">Representación histórica congelada al emitir. Los cambios posteriores de plantilla, logo o color no alteran este documento.</div>' : "")
      + '<div id="facDetailRep">' + S.repHtml(rep) + "</div>"
      + "</div>";
  }
  async function openInvoiceDetail(id, cached) {
    let inv = cached || null;
    if (!inv || !inv.lines) {
      try {
        const r = await api("/erp/api/sales/invoices/" + encodeURIComponent(id), {quiet: true});
        inv = r.invoice;
      } catch (e) { safeErr(e); return; }
    }
    returnFocus.el = document.activeElement;
    ERP.modal({title: "Factura " + (inv.number || ""), bodyHTML: renderDetailBody(inv), size: "lg", onMount: (panel, close) => {
      const runAction = (act) => {
        if (act === "edit") { close(null); setTimeout(() => openInvoiceEditor({invoice: inv}), 20); }
        else if (act === "issue") { close(null); setTimeout(() => openIssueModal(inv), 20); }
        else if (act === "delete") { close(null); setTimeout(() => confirmDeleteInvoice(inv), 20); }
        else if (act === "pdf") { downloadInvoicePdf(inv.id, inv.number); }
        else if (act === "print") { openPrintView(inv.representation || {invoice: {number: inv.number}, lines: inv.lines || [], totals: {grand_total_cents: inv.grand_total_cents}}); }
        else if (act === "email") { openPrepareMessage("email", inv, inv.representation); }
        else if (act === "whatsapp") { openPrepareMessage("whatsapp", inv, inv.representation); }
        else if (act === "pay") { close(null); goPayInvoice(inv); }
        else if (act === "credit") { close(null); setTimeout(() => openNewCreditModal(inv.id), 20); }
        else if (act === "void") { close(null); setTimeout(() => openVoidInvoiceModal(inv), 20); }
        else if (act === "fiscal") { close(null); setTimeout(() => openFiscalStatusModal(inv), 20); }
      };
      panel.querySelectorAll("[data-inv-menu]").forEach((btn) => btn.addEventListener("click", (e) => {
        e.stopPropagation();
        if (btn.getAttribute("aria-expanded") === "true") { ERP.closePopover(); return; }
        const which = btn.getAttribute("data-inv-menu");
        const defs = which === "actions" ? invoiceActionDefs(inv) : invoiceExportDefs(inv);
        if (!defs.length) return;
        ERP.menu(btn, defs.map((d) => ({
          label: d.label, danger: !!d.danger,
          onClick: () => runAction(d.key)
        })));
      }));
    }});
  }
  function confirmDeleteInvoice(inv) {
    if (!hasPerm("sales.invoices.manage")) { toast(permissionNote(), true); return; }
    const bodyHTML = '<div class="fac-note">Se eliminará el borrador <strong>' + esc(inv.number) + "</strong>. Esta acción no se puede deshacer.</div>"
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="button" class="btn-danger btn-sm" id="facConfirmDelete">Eliminar borrador</button></div>';
    ERP.modal({title: "Eliminar borrador", bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      const btn = panel.querySelector("#facConfirmDelete");
      btn.addEventListener("click", async () => {
        ERP.setBtnLoading(btn, true, "Eliminando…");
        try {
          await api("/erp/api/sales/invoices/" + inv.id, {method: "DELETE"});
          ERP.setBtnLoading(btn, false); close(null); toast("Borrador eliminado.");
          refreshCurrentTab();
        } catch (e) { ERP.setBtnLoading(btn, false); formErr(panel, e && e.message ? e.message : String(e)); }
      });
    }});
  }
  async function loadIssueSequences() {
    try {
      const r = await api("/erp/api/sales/fiscal-sequences?limit=200", {quiet: true});
      cache.sequences = r.sequences || [];
    } catch (e) { cache.sequences = cache.sequences || []; }
    return (cache.sequences || []).filter((s) => s.status === "active");
  }
  async function openIssueModal(inv) {
    if (!requirePerm("sales.invoices.issue")) return;
    const seqs = await loadIssueSequences();
    const today = new Date().toISOString().slice(0, 10);
    const bodyHTML = '<form id="facIssueForm" novalidate>'
      + '<p class="hint">Emitir <strong>' + esc(inv.number) + "</strong> congela la representación histórica. El estado fiscal queda preparado para integración; no se simula aceptación DGII.</p>"
      + '<div class="fac-form-grid">'
      + '<label>Fecha de emisión<input type="date" name="issue_date" value="' + esc(inv.issue_date || today) + '" required></label>'
      + '<label>Vencimiento<input type="date" name="due_date" value="' + esc(inv.due_date || "") + '"></label>'
      + '<label class="fac-form-wide">Secuencia fiscal (opcional)<select name="fiscal_sequence_id" id="facIssueSeq"><option value="">Sin comprobante fiscal (solo número comercial)</option>'
      + seqs.map((s) => '<option value="' + esc(s.id) + '">' + esc(s.document_type) + " · prefijo " + esc(s.prefix) + " · próximo " + esc(String(s.next_number)) + " de " + esc(String(s.range_end)) + "</option>").join("")
      + "</select></label>"
      + '<label class="fac-form-wide">Tipo de documento fiscal (opcional, si no eliges secuencia)<input name="fiscal_document_type" maxlength="40" value="' + esc(inv.fiscal_document_type || "") + '" placeholder="Ej.: B01"></label>'
      + "</div><p class=\"form-err hidden\" data-form-err role=\"alert\"></p>"
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="submit" class="btn-primary btn-sm" data-form-save>Emitir factura</button></div></form>';
    ERP.modal({title: "Emitir factura " + inv.number, bodyHTML: bodyHTML, size: "md", onMount: (panel, close) => {
      const form = panel.querySelector("#facIssueForm"), btn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); formErr(panel, null);
        const fd = new FormData(form);
        const seqId = String(fd.get("fiscal_sequence_id") || "").trim();
        const body = {issue_date: String(fd.get("issue_date") || ""), due_date: String(fd.get("due_date") || ""),
          idempotency_key: idemKey("issue")};
        if (seqId) body.fiscal_sequence_id = seqId;
        const dtype = String(fd.get("fiscal_document_type") || "").trim();
        if (dtype) body.fiscal_document_type = dtype;
        ERP.setBtnLoading(btn, true, "Emitiendo…");
        try {
          const r = await api("/erp/api/sales/invoices/" + inv.id + "/issue", {method: "POST", body: body});
          ERP.setBtnLoading(btn, false); close(true);
          toast("Factura emitida: " + ((r.invoice || {}).number || inv.number) + ".");
          pendingCache = {order: [], delivery: []};
          refreshCurrentTab();
          if (r.invoice) setTimeout(() => openInvoiceDetail(r.invoice.id, r.invoice), 100);
        } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
      });
    }});
  }
  function openVoidInvoiceModal(inv) {
    if (!requirePerm("sales.invoices.void")) return;
    const bodyHTML = '<form id="facVoidForm" novalidate><p class="hint">Anular <strong>' + esc(inv.number) + "</strong>. Solo se permite sin pagos ni notas de crédito. El documento emitido conserva su historial.</p>"
      + '<label>Motivo de anulación <span class="fac-req" style="color:var(--error)">*</span><textarea name="reason" rows="3" maxlength="300" required></textarea></label>'
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="submit" class="btn-danger btn-sm" data-form-save>Anular factura</button></div></form>';
    ERP.modal({title: "Anular factura " + inv.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
      const form = panel.querySelector("#facVoidForm"), btn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); formErr(panel, null);
        const reason = String(new FormData(form).get("reason") || "").trim();
        if (!reason) { formErr(panel, "El motivo es obligatorio."); return; }
        ERP.setBtnLoading(btn, true, "Anulando…");
        try {
          await api("/erp/api/sales/invoices/" + inv.id + "/void", {method: "POST", body: {reason: reason}});
          ERP.setBtnLoading(btn, false); close(true); toast("Factura anulada.");
          refreshCurrentTab();
        } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
      });
    }});
  }
  function openFiscalStatusModal(inv) {
    if (!requirePerm("sales.invoices.fiscal_status")) return;
    const opts = ["pending", "in_process", "accepted", "rejected", "attention", "cancelled", "not_applicable"];
    const bodyHTML = '<form id="facFiscalForm" novalidate><p class="hint">Actualiza el estado fiscal de <strong>' + esc(inv.number) + "</strong> como punto de integración/auditoría. No simula la respuesta de la DGII.</p>"
      + '<div class="fac-form-grid"><label>Estado fiscal<select name="status">' + opts.map((s) => '<option value="' + s + '"' + (s === (inv.fiscal_status || "pending") ? " selected" : "") + ">" + esc(statusLabel(s)) + "</option>").join("") + "</select></label>"
      + '<label class="fac-form-wide">Motivo/observación<input name="reason" maxlength="300" placeholder="Opcional"></label></div>'
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="submit" class="btn-primary btn-sm" data-form-save>Guardar estado fiscal</button></div></form>';
    ERP.modal({title: "Estado fiscal · " + inv.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
      const form = panel.querySelector("#facFiscalForm"), btn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); formErr(panel, null);
        const fd = new FormData(form);
        ERP.setBtnLoading(btn, true, "Guardando…");
        try {
          await api("/erp/api/sales/invoices/" + inv.id + "/fiscal-status", {method: "POST", body: {status: String(fd.get("status") || ""), reason: String(fd.get("reason") || "")}});
          ERP.setBtnLoading(btn, false); close(true); toast("Estado fiscal actualizado.");
          refreshCurrentTab();
        } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
      });
    }});
  }

  /* ================= EDITOR DE FACTURA ================= */
  function branchesOptions(selected) {
    const list = cache.branches || [];
    return '<option value="">Sin sucursal</option>' + list.map((b) =>
      '<option value="' + esc(b.id) + '"' + (b.id === selected ? " selected" : "") + ">" + esc(b.name) + "</option>").join("");
  }
  function templatesOptions(selected) {
    const tpl = settings.templates || ["classic", "modern", "minimal"];
    const labels = S.REP_TEMPLATE_LABELS || {};
    return tpl.map((k) => '<option value="' + esc(k) + '"' + (k === selected ? " selected" : "") + ">" + esc(labels[k] || k) + "</option>").join("");
  }
  function sourceSelectOptions(kind, list, selectedId) {
    const label = kind === "delivery" ? "entrega" : "pedido";
    return '<option value="">Selecciona ' + label + " pendiente…</option>" + (list || []).map((x) => {
      const title = kind === "delivery"
        ? "Entrega " + x.number + " · Pedido " + (x.order_number || "") + " · " + (x.contact_name || "Cliente")
        : "Pedido " + x.number + " · " + (x.contact_name || "Cliente");
      return '<option value="' + esc(x.source_id) + '"' + (x.source_id === selectedId ? " selected" : "") + ">" + esc(title) + "</option>";
    }).join("");
  }
  function variantFromInvoiceLine(l) {
    return variantItem({
      id: l.variant_id || "", product_id: l.product_id || "",
      product_name: l.description_snapshot || l.description || "Producto",
      product_description: l.description_snapshot || "",
      product_type: "product", variant_name: "Predeterminada",
      sku: l.sku_snapshot || l.sku || "", is_default: true, variants_count: 1
    });
  }
  function calcEditorLines(rawLines, globalCents) {
    globalCents = Math.max(0, Number(globalCents) || 0);
    const base = [];
    for (const l of rawLines) {
      const qtyStr = String(l.quantity == null ? "0" : l.quantity);
      const qty4 = parseDecScaled(qtyStr, 4);
      const rate6 = parseDecScaled(String(l.tax_rate == null ? "0" : l.tax_rate), 6);
      if (qty4 === null || qty4 <= 0 || rate6 === null || rate6 > 1000000) continue;
      const price = Math.max(0, Math.round(Number(l.unit_price_cents) || 0));
      const gross = Math.round(price * qty4 / 10000);
      let baseDisc = Math.max(0, Math.round(Number(l.base_discount_cents != null ? l.base_discount_cents : l.discount_amount_cents) || 0));
      if (baseDisc > gross) baseDisc = gross;
      base.push({raw: l, qty4, rate6, price, gross, baseDisc, taxable: gross - baseDisc, share: 0});
    }
    const totalTaxable = base.reduce((a, x) => a + x.taxable, 0);
    let g = globalCents;
    if (g > totalTaxable) g = totalTaxable;
    if (g > 0 && totalTaxable > 0) {
      let allocated = 0;
      const exact = base.map((x) => {
        if (x.taxable <= 0) return 0;
        return (g * x.taxable) / totalTaxable;
      });
      const shares = exact.map((e) => Math.floor(e));
      allocated = shares.reduce((a, b) => a + b, 0);
      const remainder = g - allocated;
      if (remainder > 0) {
        const order = base.map((x, i) => ({r: exact[i] - shares[i], i})).sort((a, b) => b.r - a.r || a.i - b.i);
        for (let k = 0; k < remainder && k < order.length; k++) shares[order[k].i] += 1;
      }
      base.forEach((x, i) => { x.share = shares[i]; });
    }
    let subtotal = 0, discountTotal = 0, taxTotal = 0, grand = 0;
    const lines = base.map((x) => {
      const disc = x.baseDisc + x.share;
      const taxable = x.gross - disc;
      const tax = Math.round(taxable * x.rate6 / 1000000);
      const total = taxable + tax;
      subtotal += x.gross; discountTotal += disc; taxTotal += tax; grand += total;
      return Object.assign({}, x.raw, {
        gross_cents: x.gross, discount_amount_cents: disc, base_discount_amount_cents: x.baseDisc,
        taxable_cents: taxable, tax_amount_cents: tax, line_total_cents: total,
        global_discount_share_cents: x.share
      });
    });
    return {lines, totals: {subtotal_cents: subtotal, discount_total_cents: discountTotal,
      global_discount_cents: g, taxable_base_cents: subtotal - discountTotal,
      tax_total_cents: taxTotal, grand_total_cents: grand}};
  }

  async function openInvoiceEditor(opts) {
    opts = opts || {};
    if (!requirePerm("sales.invoices.manage")) return;
    const existing = opts.invoice || null;
    const prefillOrderId = opts.order_id || "";
    const prefillDispatchId = opts.dispatch_id || "";
    let sourceItem = opts.sourceItem || null;
    let origin = existing ? (existing.sales_dispatch_id ? "delivery" : (existing.sales_order_id ? "order" : "direct"))
      : (prefillDispatchId ? "delivery" : (prefillOrderId ? "order" : "direct"));
    if (!existing && !sourceItem && origin !== "direct") {
      try {
        const kind = origin;
        const list = await fetchPendingSource(kind, true);
        const findId = kind === "delivery" ? prefillDispatchId : prefillOrderId;
        sourceItem = list.find((x) => x.source_id === findId) || null;
      } catch (e) { safeErr(e); return; }
      if (!sourceItem) {
        toast(origin === "delivery" ? "La entrega no tiene cantidades pendientes por facturar." : "El pedido no tiene cantidades pendientes por facturar.", true);
        return;
      }
    }
    if (!existing && origin === "order" && !cache.branches.length) { /* branches opcional */ }
    const today = new Date().toISOString().slice(0, 10);
    const initialDate = existing ? (existing.issue_date || today) : today;
    const initialDue = existing ? (existing.due_date || "") : "";
    const initialTemplate = existing ? (existing.template_key || settings.template || "classic") : (settings.template || "classic");
    const initialTerms = existing ? (existing.payment_terms || settings.terms || "") : (settings.terms || "");
    const initialRef = existing ? (existing.commercial_reference || "") : (sourceItem ? (sourceItem.order_number || sourceItem.number || "") : "");
    const initialNotes = existing ? (existing.notes || "") : (sourceItem ? (sourceItem.notes || "") : "");
    const initialBranch = existing ? (existing.branch_id || "") : (sourceItem ? (sourceItem.branch_id || "") : (cache.branches[0] ? cache.branches[0].id : ""));
    const bodyHTML = '<form id="facInvoiceForm" class="fac-editor-form" novalidate>'
      + '<div class="fac-editor-grid">'
      + '<div class="fac-editor-col">'
      + '<div class="fac-form-section"><h5>Origen de la factura</h5>'
      + '<div class="fac-form-grid">'
      + '<label>Origen<select name="origin" id="facOrigin"' + (existing ? " disabled" : "") + ">"
      + Object.keys(ORIGIN_LABEL).map((k) => '<option value="' + k + '"' + (k === origin ? " selected" : "") + ">" + esc(ORIGIN_LABEL[k]) + "</option>").join("")
      + "</select></label>"
      + '<label class="fac-form-wide' + (origin === "order" ? "" : " hidden") + '" id="facOrderField">Pedido pendiente<select id="facOrderSelect" name="sales_order_id">' + sourceSelectOptions("order", origin === "order" && sourceItem ? [sourceItem] : [], sourceItem ? sourceItem.source_id : "") + "</select></label>"
      + '<label class="fac-form-wide' + (origin === "delivery" ? "" : " hidden") + '" id="facDeliveryField">Entrega pendiente<select id="facDeliverySelect" name="sales_dispatch_id">' + sourceSelectOptions("delivery", origin === "delivery" && sourceItem ? [sourceItem] : [], sourceItem ? sourceItem.source_id : "") + "</select></label>"
      + "</div>"
      + '<p class="fac-origin-note" id="facOriginNote">' + (origin === "direct" ? "Factura directa: elige el cliente, agrega líneas y guarda el borrador." :
        origin === "order" ? "Factura desde pedido: se facturan las cantidades pendientes del pedido seleccionado." :
        "Factura desde entrega: se facturan las cantidades pendientes de la entrega seleccionada.") + "</p>"
      + '<div class="fac-source-pick hidden" id="facSourceInfo"></div></div>'
      + '<div class="fac-form-section"><h5>Cliente y datos</h5>'
      + '<div id="facDirectClientBox" class="' + (origin === "direct" ? "" : "hidden") + '">'
      + '<label style="display:block">Cliente <span style="color:var(--error)">*</span><div id="facClientPicker"></div><input type="hidden" name="contact_id" id="facContactId"></label>'
      + '<p class="field-error hidden" id="facClientError" role="alert" style="color:var(--error);font-size:.8rem"></p>'
      + "</div>"
      + '<div id="facSourceClientBox" class="fac-source-pick' + (origin === "direct" ? " hidden" : "") + '"></div>'
      + '<div class="fac-form-grid" style="margin-top:8px">'
      + '<label>Sucursal<select name="branch_id" id="facBranch">' + branchesOptions(initialBranch) + "</select></label>"
      + '<label>Emisión<input type="date" name="issue_date" value="' + esc(initialDate) + '" required></label>'
      + '<label>Vencimiento<input type="date" name="due_date" value="' + esc(initialDue) + '"></label>'
      + '<label>Plantilla<select name="template_key" id="facTemplate">' + templatesOptions(initialTemplate) + "</select></label>"
      + "</div></div>"
      + '<div class="fac-form-section"><h5>Líneas</h5>'
      + '<div id="facLines" class="fac-lines"></div>'
      + '<button type="button" id="facAddLine" class="btn-ghost btn-sm' + (origin === "direct" ? "" : " hidden") + '" style="margin-top:8px">+ Agregar línea</button>'
      + '<div class="fac-form-grid" style="margin-top:10px">'
      + '<label>Descuento global (monto)<input name="global_discount" id="facGlobalDiscount" inputmode="decimal" placeholder="0.00" value="' + esc(existing && existing.global_discount_cents ? (existing.global_discount_cents / 100).toFixed(2) : "") + '"></label>'
      + '<label>Referencia comercial<input name="commercial_reference" maxlength="80" value="' + esc(initialRef) + '" placeholder="Orden de compra / referencia"></label>'
      + "</div>"
      + '<p class="fac-origin-note" id="facDiscountHint">' + (hasPerm("sales.invoices.discount.special") ? "Descuento global prorrateado sobre la base imponible." : "El descuento global requiere autorización especial (permiso de descuentos especiales).") + "</p>"
      + '<div id="facTotalsPreview" class="fac-totals-preview" aria-live="polite"></div>'
      + "</div>"
      + '<div class="fac-form-section"><h5>Condiciones y notas</h5><div class="fac-form-grid">'
      + '<label class="fac-form-wide">Condiciones de pago<input name="payment_terms" maxlength="300" value="' + esc(initialTerms) + '"></label>'
      + '<label class="fac-form-wide">Notas<textarea name="notes" rows="2" maxlength="1000" placeholder="Observaciones de la factura">' + esc(initialNotes) + "</textarea></label>"
      + "</div></div>"
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions fac-editor-actions">'
      + '<button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button>'
      + '<button type="button" class="btn-ghost btn-sm fac-mobile-preview-btn" id="facPreviewMobileBtn">Vista previa</button>'
      + '<span class="spacer"></span>'
      + '<button type="submit" class="btn-ghost btn-sm" data-form-save>Guardar borrador</button>'
      + (hasPerm("sales.invoices.issue") ? '<button type="submit" class="btn-primary btn-sm" data-form-save-issue>Guardar y emitir</button>' : "")
      + "</div></div>"
      + '<aside class="fac-preview-pane" aria-label="Vista previa de la factura">'
      + '<div class="fac-preview-head"><strong>Vista previa · representación canónica</strong>'
      + '<div class="fac-preview-actions">'
      + '<button type="button" class="btn-mini" data-prev-action="pdf">PDF</button>'
      + '<button type="button" class="btn-mini" data-prev-action="print">Imprimir</button>'
      + '<button type="button" class="btn-mini" data-prev-action="email">Correo</button>'
      + '<button type="button" class="btn-mini" data-prev-action="whatsapp">WhatsApp</button>'
      + "</div></div>"
      + '<div id="facPreviewBody" aria-live="polite"></div>'
      + '<p class="fac-origin-note" style="margin-top:8px">La misma representación se usa para PDF, impresión, correo y WhatsApp. Documentos emitidos quedan congelados.</p>'
      + "</aside></div></form>";

    ERP.modal({title: existing ? ("Editar borrador " + existing.number) : "Nueva factura", bodyHTML: bodyHTML, size: "lg", onMount: (panel, close) => {
      const form = panel.querySelector("#facInvoiceForm");
      const linesBox = panel.querySelector("#facLines");
      const addBtn = panel.querySelector("#facAddLine");
      const originSel = panel.querySelector("#facOrigin");
      const clientBox = panel.querySelector("#facDirectClientBox");
      const sourceClientBox = panel.querySelector("#facSourceClientBox");
      const sourceInfo = panel.querySelector("#facSourceInfo");
      const orderField = panel.querySelector("#facOrderField"), deliveryField = panel.querySelector("#facDeliveryField");
      const orderSel = panel.querySelector("#facOrderSelect"), deliverySel = panel.querySelector("#facDeliverySelect");
      const previewBody = panel.querySelector("#facPreviewBody");
      const totalsBox = panel.querySelector("#facTotalsPreview");
      const globalInput = panel.querySelector("#facGlobalDiscount");
      const templateSel = panel.querySelector("#facTemplate");
      const branchSel = panel.querySelector("#facBranch");
      const contactIdInput = panel.querySelector("#facContactId");
      const clientError = panel.querySelector("#facClientError");
      const submitBtns = panel.querySelectorAll("[data-form-save],[data-form-save-issue]");
      let destroyed = false, submitting = false, issueAfter = false;
      const linePickers = [];
      let clientPicker = null;
      const state = {lastRep: null, lastTotals: null, sourceItem: sourceItem, origin: origin};

      if (origin === "direct") {
        clientPicker = createRemotePicker(panel.querySelector("#facClientPicker"), {
          kind: "contact", ariaLabel: "Buscar cliente", placeholder: "Buscar por nombre, RNC, cédula o correo…",
          createLabel: "Crear cliente",
          initial: existing && existing.customer_snapshot && existing.contact_id ? contactItem({
            id: existing.contact_id, name: existing.customer_snapshot.name || existing.contact_name || "",
            legal_name: existing.customer_snapshot.legal_name || "", type: existing.customer_snapshot.type || "company",
            doc_type: existing.customer_snapshot.doc_type || "", doc_number: existing.customer_snapshot.doc_number || "",
            email: existing.customer_snapshot.email || "", phone: existing.customer_snapshot.phone || ""
          }) : null,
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
            clientPicker.setSelected(ci);
            contactIdInput.value = ci.id;
            if (clientError) clientError.classList.add("hidden");
          }}),
          onChange: (val) => { contactIdInput.value = val ? val.id : ""; if (val && clientError) clientError.classList.add("hidden"); updatePreview(); }
        });
        if (existing && existing.contact_id) contactIdInput.value = existing.contact_id;
      }

      function clearClientError() { if (clientError) { clientError.textContent = ""; clientError.classList.add("hidden"); } }
      function setSourceItem(item) {
        state.sourceItem = item;
        if (!item) {
          sourceClientBox.innerHTML = "";
          linesBox.innerHTML = "";
          updatePreview();
          return;
        }
        if (item.branch_id) branchSel.value = item.branch_id;
        const isDelivery = item.source_type === "delivery";
        const lines = item.lines || [];
        sourceClientBox.innerHTML = '<strong>' + esc(item.contact_name || "Cliente") + "</strong>"
          + " · " + (isDelivery ? "Entrega " + esc(item.number) + " (pedido " + esc(item.order_number || "") + ")" : "Pedido " + esc(item.number))
          + '<div class="fac-item-sub">' + lines.map((l) => esc(l.description_snapshot || "Línea") + " × " + esc(String(l.quantity_pending))).join(" · ") + "</div>";
        const refInput = form.querySelector('[name="commercial_reference"]');
        if (refInput && !refInput.value) refInput.value = isDelivery ? (item.order_number || item.number) : item.number;
        const notesInput = form.querySelector('[name="notes"]');
        if (notesInput && !notesInput.value && item.notes) notesInput.value = item.notes;
        renderSourceLines(item, existing && origin === state.origin ? existing : null);
      }
      function renderSourceLines(item, inv) {
        const list = inv ? (inv.lines || []).map((l) => ({
          key: (state.origin === "delivery" ? (l.sales_dispatch_line_id || l.id) : (l.sales_order_line_id || l.id)),
          order_line_id: l.sales_order_line_id || "", dispatch_line_id: l.sales_dispatch_line_id || "",
          description: l.description_snapshot || l.description || "Línea",
          sku: l.sku_snapshot || l.sku || "",
          quantity_pending: l.quantity, unit_price_cents: l.unit_price_cents,
          discount_amount_cents: l.base_discount_amount_cents != null ? l.base_discount_amount_cents : l.discount_amount_cents,
          tax_rate: l.tax_rate, product_id: l.product_id || "", variant_id: l.variant_id || ""
        })) : (item.lines || []).map((l) => ({
          key: state.origin === "delivery" ? (l.dispatch_line_id || l.order_line_id) : l.order_line_id,
          order_line_id: l.order_line_id || "", dispatch_line_id: l.dispatch_line_id || "",
          description: l.description_snapshot || "Línea", sku: l.sku_snapshot || "",
          quantity_pending: l.quantity_pending, unit_price_cents: l.unit_price_cents,
          discount_amount_cents: l.discount_amount_cents, tax_rate: l.tax_rate,
          product_id: l.product_id || "", variant_id: l.variant_id || ""
        }));
        if (!list.length) { linesBox.innerHTML = emptyHtml("Sin líneas pendientes.", "El origen seleccionado no tiene cantidades por facturar."); updatePreview(); return; }
        const ro = !!inv;
        linesBox.innerHTML = list.map((l, idx) => {
          const key = state.origin === "delivery" ? (l.dispatch_line_id || l.key) : (l.order_line_id || l.key);
          return '<div class="fac-line fac-source-line" data-fac-source-line="1" data-key="' + esc(key) + '" data-order-line-id="' + esc(l.order_line_id || "") + '" data-dispatch-line-id="' + esc(l.dispatch_line_id || "") + '" data-product-id="' + esc(l.product_id || "") + '" data-variant-id="' + esc(l.variant_id || "") + '" data-description="' + esc(l.description) + '" data-sku="' + esc(l.sku || "") + '" data-unit-price="' + esc(String(l.unit_price_cents || 0)) + '" data-base-discount-original="' + esc(String(l.discount_amount_cents || 0)) + '" data-original-qty="' + esc(String(l.quantity_pending || 1)) + '" data-tax-rate="' + esc(String(l.tax_rate || "0")) + '" data-max-qty="' + esc(String(l.quantity_pending || 1)) + '">'
            + '<div class="fac-line-product"><label>Producto / descripción</label><strong>' + esc(l.description) + "</strong>"
            + (l.sku ? '<span class="fac-item-sub">SKU ' + esc(l.sku) + "</span>" : "") + "</div>"
            + '<label>Cantidad<input class="fac-source-qty" inputmode="decimal" value="' + esc(String(l.quantity_pending)) + '"' + (ro ? " readonly" : "") + ' aria-label="Cantidad pendiente"></label>'
            + '<label>Precio<input value="' + esc(money(l.unit_price_cents || 0)) + '" readonly aria-label="Precio unitario"></label>'
            + '<label>Desc. base<input value="' + esc(money(l.discount_amount_cents || 0)) + '" readonly aria-label="Descuento base"></label>'
            + '<label>Impuesto<input value="' + esc(String(l.tax_rate || "0")) + '" readonly aria-label="Impuesto"></label>'
            + '<div class="fac-line-total" data-source-total>—</div>'
            + '<p class="fac-line-error hidden" data-source-line-error role="alert" style="grid-column:1/-1;margin:0;color:var(--error);font-size:.78rem"></p>'
            + "</div>";
        }).join("");
        linesBox.querySelectorAll(".fac-source-qty").forEach((inp) => inp.addEventListener("input", () => updatePreview()));
        updatePreview();
      }
      function addDirectLine(initial, focus) {
        const lineEl = document.createElement("div");
        lineEl.className = "fac-line";
        lineEl.setAttribute("data-ven-line", "1");
        lineEl.innerHTML = '<div class="fac-line-product"><label>Producto o servicio *</label><div class="fac-line-product-picker"></div></div>'
          + '<label>Cantidad<input class="ven-line-qty" inputmode="decimal" value="' + esc(initial && initial.quantity != null ? String(initial.quantity) : "1") + '" aria-label="Cantidad"></label>'
          + '<label>Precio unit.<input class="ven-line-price" inputmode="decimal" value="' + esc(initial && initial.unit_price_cents != null ? (initial.unit_price_cents / 100).toFixed(2) : "") + '" placeholder="0.00" aria-label="Precio unitario"></label>'
          + '<label>Descuento<input class="ven-line-discount" inputmode="decimal" value="' + esc(initial && initial.base_discount_cents ? (initial.base_discount_cents / 100).toFixed(2) : "0") + '" aria-label="Descuento"></label>'
          + '<label>Impuesto<input class="ven-line-tax" inputmode="decimal" value="' + esc(initial && initial.tax_rate != null ? String(initial.tax_rate) : "0.18") + '" aria-label="Impuesto"></label>'
          + '<div><div class="fac-line-total" data-line-total>RD$ 0.00</div><button type="button" class="icon-btn fac-line-remove" data-remove-line aria-label="Eliminar línea" title="Eliminar línea">' + icon("trash") + "</button></div>"
          + '<p class="fac-line-error hidden" data-line-error role="alert" style="grid-column:1/-1;margin:0;color:var(--error);font-size:.78rem"></p>';
        linesBox.appendChild(lineEl);
        const picker = createRemotePicker(lineEl.querySelector(".fac-line-product-picker"), {
          kind: "variant", ariaLabel: "Buscar producto o servicio", pageSize: 8,
          placeholder: "Buscar por nombre, código o SKU…", createLabel: "Crear producto o servicio",
          initial: initial && initial.variant ? initial.variant : null,
          normalize: variantItem,
          fetcher: async (term, limit, offset, signal) => {
            const params = new URLSearchParams({limit: String(limit), offset: String(offset)});
            if (term) params.set("q", term);
            const r = await api("/erp/api/sales/variants?" + params.toString(), {quiet: true, signal: signal});
            return {items: r.variants || [], hasMore: !!(r.pagination && r.pagination.has_more)};
          },
          onCreate: () => {
            if (!isAdmin) { toast("Solo administradores pueden crear productos o servicios.", true); return; }
            openQuickProductModal({onCreated: (item) => {
              if (destroyed) return;
              const vi = variantItem(item);
              picker.setSelected(vi);
            }});
          },
          onChange: () => { quoteLineClearError(lineEl); quoteLineRecalc(lineEl); updatePreview(); }
        });
        lineEl._venPicker = picker;
        linePickers.push(picker);
        lineEl.querySelectorAll(".ven-line-qty,.ven-line-price,.ven-line-discount,.ven-line-tax").forEach((inp) => {
          inp.addEventListener("input", () => { quoteLineClearError(lineEl, inp); quoteLineRecalc(lineEl); updatePreview(); });
        });
        lineEl.querySelector("[data-remove-line]").addEventListener("click", () => {
          const idx = Array.from(linesBox.querySelectorAll("[data-ven-line]")).indexOf(lineEl);
          picker.destroy();
          const pi = linePickers.indexOf(picker);
          if (pi > -1) linePickers.splice(pi, 1);
          lineEl.remove();
          const rest = Array.from(linesBox.querySelectorAll("[data-ven-line]"));
          if (rest.length) { const next = rest[Math.min(idx, rest.length - 1)]; if (next && next._venPicker) next._venPicker.focusInput(); }
          else { try { addBtn.focus(); } catch (e) {} }
          updatePreview();
        });
        quoteLineRecalc(lineEl);
        if (focus) setTimeout(() => { try { picker.focusInput(); } catch (e) {} }, 30);
        updatePreview();
        return lineEl;
      }
      function readSourceLines(validate) {
        const out = [];
        let error = "";
        linesBox.querySelectorAll("[data-fac-source-line]").forEach((el) => {
          const errEl = el.querySelector("[data-source-line-error]");
          if (errEl) { errEl.textContent = ""; errEl.classList.add("hidden"); }
          const qtyInput = el.querySelector(".fac-source-qty");
          const qtyStr = String(qtyInput ? qtyInput.value : "0").trim();
          const qty4 = parseDecScaled(qtyStr, 4);
          const max4 = parseDecScaled(el.getAttribute("data-max-qty") || "0", 4) || 0;
          let bad = false;
          if (qty4 === null || qty4 <= 0 || qty4 > max4) {
            bad = true;
            if (validate) {
              const msg = "Cantidad inválida: debe ser mayor que 0 y no superar lo pendiente (" + (el.getAttribute("data-max-qty") || "0") + ").";
              if (errEl) { errEl.textContent = msg; errEl.classList.remove("hidden"); }
              if (!error) error = msg;
              if (qtyInput) { qtyInput.classList.add("invalid"); qtyInput.setAttribute("aria-invalid", "true"); }
            }
          } else if (qtyInput) { qtyInput.classList.remove("invalid"); qtyInput.removeAttribute("aria-invalid"); }
          const origQty = Number(el.getAttribute("data-original-qty") || 1) || 1;
          const origDisc = Number(el.getAttribute("data-base-discount-original") || 0) || 0;
          const qtyNum = qty4 === null ? 0 : qty4 / 10000;
          const baseDisc = bad && !validate ? 0 : Math.round(origDisc * qtyNum / origQty);
          const line = {
            key: el.getAttribute("data-key") || "", order_line_id: el.getAttribute("data-order-line-id") || "",
            dispatch_line_id: el.getAttribute("data-dispatch-line-id") || "",
            product_id: el.getAttribute("data-product-id") || "", variant_id: el.getAttribute("data-variant-id") || "",
            description: el.getAttribute("data-description") || "Línea", sku: el.getAttribute("data-sku") || "",
            quantity: qtyStr, unit_price_cents: Number(el.getAttribute("data-unit-price") || 0),
            base_discount_cents: baseDisc, tax_rate: el.getAttribute("data-tax-rate") || "0",
            _el: el, _bad: bad
          };
          out.push(line);
        });
        return {lines: out, error: error};
      }
      function readDirectPreviewLines() {
        const out = [];
        linesBox.querySelectorAll("[data-ven-line]").forEach((el) => {
          const item = el._venPicker ? el._venPicker.getSelected() : null;
          const qty = el.querySelector(".ven-line-qty").value.trim() || "1";
          const priceRaw = el.querySelector(".ven-line-price").value.trim() || "0";
          const discRaw = el.querySelector(".ven-line-discount").value.trim() || "0";
          const tax = el.querySelector(".ven-line-tax").value.trim() || "0.18";
          let price = 0, disc = 0;
          try { price = centsFromInput(priceRaw, "Precio"); } catch (e) { price = 0; }
          try { disc = centsFromInput(discRaw, "Descuento", {allowZero: true}); } catch (e) { disc = 0; }
          out.push({
            product_id: item ? item.product_id : "", variant_id: item ? item.id : "",
            description: item ? (item.product_name + (item.variant_name && item.variant_name !== "Predeterminada" ? " · " + item.variant_name : "")) : "Producto",
            sku: item ? item.sku : "", quantity: qty, unit_price_cents: price,
            base_discount_cents: disc, tax_rate: tax
          });
        });
        return out;
      }
      function currentCustomer() {
        if (state.origin === "direct") {
          const c = clientPicker ? clientPicker.getSelected() : null;
          if (c) return {name: c.name, legal_name: c.legal_name, doc_type: c.doc_type, doc_number: c.doc_number,
            email: c.email, phone: c.phone, address: c.address || ""};
          return existing ? (existing.customer_snapshot || {}) : {};
        }
        if (existing && existing.customer_snapshot && Object.keys(existing.customer_snapshot).length) return existing.customer_snapshot;
        const src = state.sourceItem;
        return src ? {name: src.contact_name || "Cliente"} : {};
      }
      function buildPreviewRep() {
        const rawLines = state.origin === "direct" ? readDirectPreviewLines() : readSourceLines(false).lines;
        let globalCents = 0;
        try { globalCents = centsFromInput((globalInput.value || "").trim() || "0", "Descuento global", {allowZero: true}); } catch (e) { globalCents = 0; }
        const calc = calcEditorLines(rawLines, globalCents);
        const fd = new FormData(form);
        const repLines = calc.lines.map((l) => ({
          id: "", description: l.description || "Producto", sku: l.sku || "",
          quantity: l.quantity, unit: "", unit_price_cents: l.unit_price_cents,
          discount_amount_cents: l.discount_amount_cents, base_discount_amount_cents: l.base_discount_cents,
          tax_rate: l.tax_rate, tax_amount_cents: l.tax_amount_cents, line_total_cents: l.line_total_cents
        }));
        const tpl = (templateSel && templateSel.value) || settings.template || "classic";
        const rep = {
          schema: "erp.invoice.representation.v1", generated_at: new Date().toISOString(),
          immutable: false, document_status: "draft", template: tpl,
          branding: {color: settings.color || "#0f766e", show_logo: settings.show_logo !== false,
            footer: settings.footer || "", contact: settings.contact || "",
            logo_data_url: settings.logo_data_url || ""},
          issuer: settings.issuer || {legal_name: "Empresa"},
          customer: currentCustomer(),
          invoice: {id: existing ? existing.id : "", number: existing ? existing.number : "(borrador)",
            issue_date: String(fd.get("issue_date") || today), due_date: String(fd.get("due_date") || ""),
            currency: (existing && existing.currency) || "DOP",
            fiscal_document_type: "", fiscal_document_number: "", commercial_reference: String(fd.get("commercial_reference") || ""),
            payment_terms: String(fd.get("payment_terms") || ""), notes: String(fd.get("notes") || ""),
            sales_order_id: state.sourceItem && state.origin === "order" ? state.sourceItem.source_id : "",
            sales_dispatch_id: state.sourceItem && state.origin === "delivery" ? state.sourceItem.source_id : ""},
          lines: repLines, totals: calc.totals,
          fiscal: {document_type: "", document_number: "", sequence_id: "", status: "not_applicable"},
          payment: {financial_status: "not_applicable", paid_total_cents: 0, credited_total_cents: 0,
            balance_due_cents: calc.totals.grand_total_cents, due_date: String(fd.get("due_date") || "")}
        };
        return {rep, calc};
      }
      function updatePreview() {
        if (destroyed) return;
        const built = buildPreviewRep();
        state.lastRep = built.rep; state.lastTotals = built.calc.totals;
        if (previewBody) previewBody.innerHTML = S.repHtml(built.rep);
        if (totalsBox) {
          const t = built.calc.totals;
          totalsBox.innerHTML = '<div><span>Subtotal</span><strong>' + esc(money(t.subtotal_cents)) + "</strong></div>"
            + '<div><span>Descuentos</span><strong>' + esc(money(t.discount_total_cents)) + "</strong></div>"
            + '<div><span>Base imponible</span><strong>' + esc(money(t.taxable_base_cents)) + "</strong></div>"
            + '<div><span>Impuestos</span><strong>' + esc(money(t.tax_total_cents)) + "</strong></div>"
            + '<div class="fac-grand"><span>Total</span><strong>' + esc(money(t.grand_total_cents)) + "</strong></div>";
        }
        linesBox.querySelectorAll(".fac-source-line").forEach((el) => {
          const raw = readSourceLines(false).lines.find((x) => x._el === el);
          const out = el.querySelector("[data-source-total]");
          if (out && raw) {
            const c = calcEditorLines([raw], 0);
            out.textContent = money(c.lines.length ? c.lines[0].line_total_cents : 0);
          }
        });
      }
      async function switchOrigin(next, preserve) {
        if (existing) return;
        origin = next; state.origin = next;
        orderField.classList.toggle("hidden", next !== "order");
        deliveryField.classList.toggle("hidden", next !== "delivery");
        clientBox.classList.toggle("hidden", next !== "direct");
        sourceClientBox.classList.toggle("hidden", next === "direct");
        sourceInfo.classList.toggle("hidden", next === "direct");
        addBtn.classList.toggle("hidden", next !== "direct");
        const note = panel.querySelector("#facOriginNote");
        if (note) note.textContent = next === "direct"
          ? "Factura directa: elige el cliente, agrega líneas y guarda el borrador."
          : next === "order" ? "Factura desde pedido: se facturan las cantidades pendientes del pedido seleccionado."
          : "Factura desde entrega: se facturan las cantidades pendientes de la entrega seleccionada.";
        linesBox.innerHTML = "";
        state.sourceItem = null;
        sourceClientBox.innerHTML = "";
        if (next === "direct") {
          if (!linesBox.querySelector("[data-ven-line]")) addDirectLine(null, false);
          if (clientPicker) contactIdInput.value = clientPicker.getSelected() ? clientPicker.getSelected().id : "";
          updatePreview();
          return;
        }
        try {
          const list = await fetchPendingSource(next, true);
          const sel = next === "order" ? orderSel : deliverySel;
          sel.innerHTML = sourceSelectOptions(next, list, "");
          if (!list.length) {
            linesBox.innerHTML = emptyHtml(next === "order" ? "No hay pedidos con cantidades pendientes." : "No hay entregas con cantidades pendientes.", "");
          } else if (preserve) {
            const chosen = list.find((x) => x.source_id === preserve) || list[0];
            sel.value = chosen.source_id;
            setSourceItem(chosen);
          }
          updatePreview();
        } catch (e) { safeErr(e); updatePreview(); }
      }
      async function onSourceSelected(kind) {
        const sel = kind === "order" ? orderSel : deliverySel;
        const list = pendingCache[kind] || [];
        const item = list.find((x) => x.source_id === sel.value) || null;
        setSourceItem(item);
      }
      if (originSel) originSel.addEventListener("change", () => switchOrigin(originSel.value));
      if (orderSel) orderSel.addEventListener("change", () => onSourceSelected("order"));
      if (deliverySel) deliverySel.addEventListener("change", () => onSourceSelected("delivery"));
      addBtn.addEventListener("click", () => addDirectLine(null, true));
      globalInput.addEventListener("input", updatePreview);
      templateSel.addEventListener("change", updatePreview);
      form.querySelectorAll('input[name="issue_date"],input[name="due_date"],input[name="payment_terms"],input[name="commercial_reference"],textarea[name="notes"]').forEach((inp) => {
        inp.addEventListener("input", updatePreview);
        inp.addEventListener("change", updatePreview);
      });
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      const mobilePrev = panel.querySelector("#facPreviewMobileBtn");
      if (mobilePrev) mobilePrev.addEventListener("click", () => {
        const built = state.lastRep ? {rep: state.lastRep} : buildPreviewRep();
        const rep = built.rep;
        const body = '<div class="fac-preview-modal"><div id="facPrintArea">' + S.repHtml(rep) + "</div>"
          + '<div class="sheet-actions"><span class="spacer"></span><button type="button" class="btn-ghost btn-sm" data-mprev-close>Cerrar</button></div></div>';
        ERP.modal({title: "Vista previa de la factura", bodyHTML: body, size: "lg", onMount: (m, c) => {
          m.querySelector("[data-mprev-close]").addEventListener("click", () => c(null));
        }});
      });
      // Acciones de la vista previa (escritorio y móvil)
      async function previewAction(act) {
        const built = state.lastRep ? {rep: state.lastRep} : buildPreviewRep();
        const rep = built.rep;
        if (act === "pdf") {
          if (!existing || !existing.id) { toast("Guarda el borrador para generar el PDF.", true); return; }
          downloadInvoicePdf(existing.id, existing.number);
        } else if (act === "print") {
          openPrintView(rep);
        } else if (act === "email" || act === "whatsapp") {
          openPrepareMessage(act, existing ? {id: existing.id, balance_due_cents: built.calc.totals.grand_total_cents} : {}, rep);
        }
      }
      panel.querySelectorAll("[data-prev-action]").forEach((b) => b.addEventListener("click", () => previewAction(b.getAttribute("data-prev-action"))));

      // Inicialización del contenido
      if (origin === "direct") {
        if (existing && existing.lines && existing.lines.length) {
          existing.lines.forEach((l) => addDirectLine({variant: variantFromInvoiceLine(l), quantity: l.quantity,
            unit_price_cents: l.unit_price_cents, base_discount_cents: l.base_discount_amount_cents != null ? l.base_discount_amount_cents : l.discount_amount_cents,
            tax_rate: l.tax_rate}));
        } else {
          addDirectLine(null, false);
        }
      } else {
        const src = sourceItem || (existing ? {
          source_type: origin, source_id: existing.sales_order_id || existing.sales_dispatch_id, number: existing.order_number || existing.dispatch_number || "",
          order_number: existing.order_number || "", contact_name: existing.contact_name || "",
          branch_id: existing.branch_id || "", notes: existing.notes || "", lines: []
        } : null);
        if (src) {
          if (src.contact_name) {
            sourceClientBox.innerHTML = '<strong>' + esc(src.contact_name) + "</strong>"
              + " · " + (origin === "delivery" ? "Entrega " + esc(src.number || existing.dispatch_number || "") + " (pedido " + esc(src.order_number || existing.order_number || "") + ")" : "Pedido " + esc(src.number || existing.order_number || ""));
          }
          if (existing && existing.lines) {
            renderSourceLines(src, existing);
          } else if (src.lines && src.lines.length) {
            setSourceItem(src);
          } else {
            linesBox.innerHTML = "";
          }
        }
        updatePreview();
      }
      // Validación y envío
      function validateGlobal() {
        let globalCents = 0;
        const raw = (globalInput.value || "").trim();
        try { globalCents = centsFromInput(raw || "0", "Descuento global", {allowZero: true}); }
        catch (e) { return {error: e.message}; }
        if (globalCents > 0 && !hasPerm("sales.invoices.discount.special")) {
          return {error: "No tienes permiso para autorizar descuentos globales especiales."};
        }
        return {cents: globalCents};
      }
      function collectSubmit() {
        const fd = new FormData(form);
        const issueDate = String(fd.get("issue_date") || "").trim();
        const dueDate = String(fd.get("due_date") || "").trim();
        if (!issueDate) return {error: "La fecha de emisión es obligatoria."};
        if (dueDate && dueDate < issueDate) return {error: "El vencimiento no puede ser anterior a la fecha de emisión."};
        const g = validateGlobal();
        if (g.error) return {error: g.error};
        const body = {
          issue_date: issueDate, due_date: dueDate, notes: String(fd.get("notes") || ""),
          payment_terms: String(fd.get("payment_terms") || ""),
          commercial_reference: String(fd.get("commercial_reference") || ""),
          template_key: String(fd.get("template_key") || "classic"),
          global_discount_cents: g.cents, branch_id: String(fd.get("branch_id") || "")
        };
        if (state.origin === "direct") {
          const client = clientPicker ? clientPicker.getSelected() : null;
          if (!client) {
            if (clientError) { clientError.textContent = "Selecciona un cliente para la factura."; clientError.classList.remove("hidden"); }
            if (clientPicker) clientPicker.focusInput();
            return {error: "Selecciona un cliente para la factura."};
          }
          const res = collectQuoteLines(linesBox);
          if (!linesBox.querySelectorAll("[data-ven-line]").length) return {error: "Agrega al menos una línea a la factura."};
          if (res.errors.length || !res.lines.length) {
            if (res.firstInvalid && res.firstInvalid.pickerInput) res.firstInvalid.pickerInput.focusInput();
            else if (res.firstInvalid && res.firstInvalid.field) { try { res.firstInvalid.field.focus(); } catch (e) {} }
            return {error: "Revisa los campos marcados en las líneas."};
          }
          body.contact_id = client.id;
          body.lines = res.lines.map((l) => ({product_id: l.product_id, variant_id: l.variant_id,
            quantity: l.quantity, unit_price: l.unit_price, discount_amount: l.discount_amount, tax_rate: l.tax_rate}));
          return {body: body};
        }
        const isNewSource = !existing;
        if (isNewSource) {
          if (!state.sourceItem) return {error: "Selecciona un " + (state.origin === "delivery" ? "entrega" : "pedido") + " pendiente."};
          const read = readSourceLines(true);
          if (read.error) return {error: read.error};
          const valid = read.lines.filter((l) => !l._bad && Number(l.quantity) > 0);
          if (!valid.length) return {error: "Indica al menos una cantidad mayor que cero."};
          if (state.origin === "order") {
            body.sales_order_id = state.sourceItem.source_id;
            body.lines = valid.map((l) => ({order_line_id: l.key, quantity: l.quantity}));
          } else {
            body.sales_dispatch_id = state.sourceItem.source_id;
            body.sales_order_id = state.sourceItem.order_id || "";
            body.lines = valid.map((l) => ({dispatch_line_id: l.key, quantity: l.quantity}));
          }
        }
        return {body: body};
      }
      panel.querySelectorAll("[data-form-save-issue]").forEach((b) => b.addEventListener("click", () => { issueAfter = true; }));
      panel.querySelectorAll("[data-form-save]").forEach((b) => b.addEventListener("click", () => { issueAfter = false; }));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (submitting || destroyed) return;
        formErr(panel, null); clearClientError();
        const collected = collectSubmit();
        if (collected.error) { formErr(panel, collected.error); return; }
        const body = collected.body;
        const submitter = e.submitter || null;
        const shouldIssue = !!(submitter && submitter.matches("[data-form-save-issue]")) || issueAfter;
        submitting = true;
        submitBtns.forEach((b) => { b.disabled = true; });
        const mainBtn = panel.querySelector("[data-form-save-issue]") || panel.querySelector("[data-form-save]");
        if (mainBtn) ERP.setBtnLoading(mainBtn, true, "Guardando…");
        try {
          let r;
          if (existing && existing.id) {
            r = await api("/erp/api/sales/invoices/" + existing.id, {method: "PATCH", body: body});
          } else {
            r = await api("/erp/api/sales/invoices", {method: "POST", body: body});
          }
          const inv = r.invoice || existing || {};
          pendingCache = {order: [], delivery: []};
          if (shouldIssue && inv.id) {
            submitting = false; submitBtns.forEach((b) => { b.disabled = false; });
            if (mainBtn) ERP.setBtnLoading(mainBtn, false);
            close(true); toast("Borrador guardado. Confirma la emisión.");
            refreshCurrentTab();
            setTimeout(() => openIssueModal(inv), 80);
            return;
          }
          close(true); toast(existing && existing.id ? "Borrador actualizado." : "Borrador creado.");
          refreshCurrentTab();
        } catch (err) {
          submitting = false; submitBtns.forEach((b) => { b.disabled = false; });
          if (mainBtn) ERP.setBtnLoading(mainBtn, false);
          formErr(panel, err && err.message ? err.message : String(err));
          const fe = panel.querySelector("[data-form-err]");
          if (fe) { try { fe.scrollIntoView({block: "nearest"}); } catch (e2) {} }
        }
      });
      // Enfocar el primer campo útil
      setTimeout(() => {
        try {
          if (origin === "direct" && clientPicker) clientPicker.focusInput();
          else if (origin === "order" && orderSel) orderSel.focus();
          else if (origin === "delivery" && deliverySel) deliverySel.focus();
        } catch (e) {}
      }, 80);
    }, onClose: () => { /* Los pickers se limpian al eliminar el DOM */ }});
  }

  /* ================= NOTAS DE CRÉDITO ================= */
  async function loadCreditNotes() {
    showBanner("creditBanner", null);
    const box = qs("#creditList");
    if (!box) return;
    if (!box._loaded) box.innerHTML = skeletonHtml(3);
    const params = new URLSearchParams({limit: String(PAGE), offset: String((pages.notas - 1) * PAGE)});
    const q = (qs("#creditSearch").value || "").trim();
    if (q) params.set("q", q);
    let r;
    try { r = await api("/erp/api/sales/credit-notes?" + params.toString(), {quiet: true}); }
    catch (e) { box._loaded = true; box.innerHTML = ""; showBanner("creditBanner", e, retryBanner("creditBanner", loadCreditNotes)); return; }
    box._loaded = true;
    const list = r.credit_notes || [];
    box._creditMap = {};
    list.forEach((x) => { box._creditMap[x.id] = x; });
    if (!list.length) {
      box.innerHTML = emptyHtml(q ? "Sin notas de crédito con ese criterio." : "Aún no hay notas de crédito.",
        "Crea una nota desde una factura emitida o desde el botón Nueva nota de crédito.");
    } else {
      box.innerHTML = list.map((x) => '<div class="fac-item" data-fac-credit="' + esc(x.id) + '">'
        + '<button type="button" class="fac-item-main" data-fac-credit-open="' + esc(x.id) + '" aria-label="Ver nota de crédito ' + esc(x.number) + '">'
        + '<span class="fac-avatar" aria-hidden="true">' + esc(venInitials(x.contact_name || x.number)) + "</span>"
        + '<span class="fac-item-body"><span class="fac-item-title">' + esc(x.number) + " · " + esc(x.contact_name || "Cliente") + "</span>"
        + '<span class="fac-item-meta"><span>Factura ' + esc(x.invoice_number || x.invoice_id) + "</span><span aria-hidden=\"true\">·</span><span>" + esc(dmyDate(x.issue_date)) + "</span></span>"
        + '<span class="fac-item-sub">' + esc(x.reason || "") + "</span></span></button>"
        + '<span class="fac-item-side"><span class="fac-amount">' + esc(money(x.grand_total_cents)) + "</span>"
        + '<span class="fac-badges"><span class="badge ' + statusClass(x.status) + '">' + esc(statusLabel(x.status)) + "</span>"
        + '<span class="badge ' + statusClass(x.fiscal_status || "not_applicable") + '">Fiscal: ' + esc(statusLabel(x.fiscal_status || "not_applicable")) + "</span></span></span>"
        + '<button type="button" class="fac-menu-btn" data-fac-credit-menu="' + esc(x.id) + '" aria-label="Acciones de nota ' + esc(x.number) + '">' + icon("moreVertical") + "</button></div>").join("");
      box.querySelectorAll("[data-fac-credit-open]").forEach((b) => b.addEventListener("click", () => openCreditDetail(b.getAttribute("data-fac-credit-open"))));
      box.querySelectorAll("[data-fac-credit-menu]").forEach((b) => b.addEventListener("click", (e) => {
        e.stopPropagation();
        const x = box._creditMap[b.getAttribute("data-fac-credit-menu")];
        if (!x) return;
        const items = [{label: "Ver detalle", onClick: () => openCreditDetail(x.id)}];
        if (x.status === "draft" && hasPerm("sales.credit_notes.issue")) items.push({label: "Emitir / autorizar", onClick: () => openIssueCreditModal(x)});
        if (x.status === "draft" && hasPerm("sales.credit_notes.void")) items.push({label: "Anular borrador", onClick: () => openVoidCreditModal(x)});
        ERP.menu(b, items);
      }));
    }
    if (pagers.notas) pagers.notas.set(pages.notas, (r.pagination || {}).total || 0, PAGE);
  }
  async function openNewCreditModal(prefillInvoiceId) {
    if (!requirePerm("sales.credit_notes.manage")) return;
    let invs = [];
    try {
      const r = await api("/erp/api/sales/invoices?document_status=issued&limit=200", {quiet: true});
      invs = r.invoices || [];
    } catch (e) { safeErr(e); return; }
    if (!invs.length) { toast("No hay facturas emitidas disponibles para acreditar.", true); return; }
    const selectedId = prefillInvoiceId || invs[0].id;
    const bodyHTML = '<form id="facCreditForm" novalidate>'
      + '<p class="hint">La nota de crédito se crea como borrador. Requiere permiso para crear y permiso independiente para emitir/autorizar.</p>'
      + '<div class="fac-form-grid">'
      + '<label class="fac-form-wide">Factura emitida<select name="invoice_id" id="facCreditInvoice">'
      + invs.map((x) => '<option value="' + esc(x.id) + '"' + (x.id === selectedId ? " selected" : "") + ">" + esc(x.number) + " · " + esc(x.contact_name || "Cliente") + " · saldo " + esc(money(x.balance_due_cents || 0)) + "</option>").join("")
      + "</select></label>"
      + '<label>Fecha de emisión<input type="date" name="issue_date" value="' + esc(new Date().toISOString().slice(0, 10)) + '"></label>'
      + '<label class="fac-form-wide">Motivo <span style="color:var(--error)">*</span><input name="reason" maxlength="400" placeholder="Motivo de la nota de crédito" required></label>'
      + "</div>"
      + '<div class="fac-section-box" style="margin-top:10px"><strong>Líneas y cantidades a acreditar</strong><div id="facCreditLines"><p class="hint">Cargando líneas de la factura…</p></div></div>'
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="submit" class="btn-primary btn-sm" data-form-save>Crear nota de crédito</button></div></form>';
    ERP.modal({title: "Nueva nota de crédito", bodyHTML: bodyHTML, size: "md", onMount: (panel, close) => {
      const form = panel.querySelector("#facCreditForm"), invSel = panel.querySelector("#facCreditInvoice");
      const linesBox = panel.querySelector("#facCreditLines"), btn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      async function loadInvoiceLines() {
        linesBox.innerHTML = '<p class="hint">Cargando líneas…</p>';
        try {
          const r = await api("/erp/api/sales/invoices/" + invSel.value, {quiet: true});
          const inv = r.invoice;
          const lines = (inv.lines || []).map((l) => {
            const qty = Number(l.quantity || 0), ret = Number(l.returned_quantity || 0), cred = Number(l.credited_quantity || 0);
            const avail = Math.max(0, qty - ret - cred);
            if (avail <= 0) return "";
            return '<div class="fac-line fac-credit-line" data-credit-line="' + esc(l.id) + '">'
              + '<div class="fac-line-product"><label>Descripción</label><strong>' + esc(l.description_snapshot || "Línea") + "</strong>"
              + '<span class="fac-item-sub">' + esc(money(l.unit_price_cents)) + " · disponible " + esc(String(avail)) + "</span></div>"
              + '<label>Cantidad a acreditar<input class="fac-credit-qty" inputmode="decimal" value="' + esc(String(avail)) + '" max="' + esc(String(avail)) + '"></label>'
              + '<div class="fac-line-total">Máx. ' + esc(String(avail)) + "</div></div>";
          }).filter(Boolean).join("");
          linesBox.innerHTML = lines || emptyHtml("La factura no tiene cantidades acreditables.", "");
        } catch (e) { linesBox.innerHTML = ""; formErr(panel, e && e.message ? e.message : String(e)); }
      }
      invSel.addEventListener("change", loadInvoiceLines);
      loadInvoiceLines();
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); formErr(panel, null);
        const fd = new FormData(form);
        const reason = String(fd.get("reason") || "").trim();
        if (!invSel.value) { formErr(panel, "Selecciona una factura."); return; }
        if (!reason) { formErr(panel, "El motivo es obligatorio."); return; }
        const lines = [];
        let bad = "";
        linesBox.querySelectorAll("[data-credit-line]").forEach((el) => {
          const qty = el.querySelector(".fac-credit-qty").value.trim();
          if (!qty || Number(qty) === 0) return;
          if (!/^\d+(\.\d{1,4})?$/.test(qty) || Number(qty) < 0) { bad = "Cantidad inválida en una línea."; return; }
          lines.push({invoice_line_id: el.getAttribute("data-credit-line"), quantity: qty});
        });
        if (bad) { formErr(panel, bad); return; }
        if (!lines.length) { formErr(panel, "Indica al menos una cantidad mayor que cero."); return; }
        ERP.setBtnLoading(btn, true, "Creando…");
        try {
          const r = await api("/erp/api/sales/credit-notes", {method: "POST", body: {
            invoice_id: invSel.value, reason: reason, issue_date: String(fd.get("issue_date") || ""), lines: lines}});
          ERP.setBtnLoading(btn, false); close(true); toast("Nota de crédito creada como borrador.");
          if (currentTab === "notas-credito" || currentTab === "facturas" || currentTab === "resumen") refreshCurrentTab();
          if (r.credit_note) setTimeout(() => openCreditDetail(r.credit_note.id, r.credit_note), 100);
        } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
      });
    }});
  }
  function renderCreditDetail(cn) {
    const lines = (cn.lines || []).map((l) => '<div class="fac-item-sub" style="display:flex;justify-content:space-between;gap:8px;padding:4px 0;border-bottom:1px solid var(--line)"><span>'
      + esc(l.description_snapshot || l.description || "Línea") + " × " + esc(String(l.quantity)) + "</span><strong>" + esc(money(l.line_total_cents)) + "</strong></div>").join("");
    const actions = [];
    if (cn.status === "draft") {
      if (hasPerm("sales.credit_notes.issue")) actions.push('<button type="button" class="btn-primary btn-sm" data-cn-action="issue">Emitir / autorizar</button>');
      if (hasPerm("sales.credit_notes.void")) actions.push('<button type="button" class="btn-danger btn-sm" data-cn-action="void">Anular borrador</button>');
      if (hasPerm("sales.credit_notes.manage")) actions.push('<button type="button" class="btn-ghost btn-sm" data-cn-action="delete">Eliminar borrador</button>');
    }
    return '<div class="fac-detail"><div class="fac-detail-head"><div><strong>' + esc(cn.number) + "</strong> · " + esc(cn.contact_name || "Cliente")
      + '<div class="fac-item-sub">Factura ' + esc(cn.invoice_number || cn.invoice_id) + " · " + esc(dmyDate(cn.issue_date)) + "</div></div>"
      + '<div class="fac-detail-actions">' + actions.join("") + "</div></div>"
      + '<div class="fac-status-grid">' + detailStatusBox("Documental", cn.status)
      + detailStatusBox("Fiscal", cn.fiscal_status || "not_applicable", cn.fiscal_document_number ? "Comprobante " + cn.fiscal_document_number : "Sin comprobante fiscal")
      + detailStatusBox("Financiero", cn.status === "issued" ? "issued" : "not_applicable", "Acreditado en factura") + "</div>"
      + '<dl class="fac-kv"><div><dt>Motivo</dt><dd>' + esc(cn.reason || "—") + "</dd></div>"
      + "<div><dt>Total</dt><dd>" + esc(money(cn.grand_total_cents)) + "</dd></div>"
      + "<div><dt>Subtotal</dt><dd>" + esc(money(cn.subtotal_cents)) + "</dd></div>"
      + "<div><dt>Impuestos</dt><dd>" + esc(money(cn.tax_total_cents)) + "</dd></div></dl>"
      + '<div class="fac-section-box"><strong>Líneas acreditadas</strong>' + (lines || '<p class="hint">Sin líneas.</p>') + "</div>"
      + (cn.void_reason ? '<div class="fac-note">Anulada: ' + esc(cn.void_reason) + "</div>" : "") + "</div>";
  }
  async function openCreditDetail(id, cached) {
    let cn = cached || null;
    if (!cn || !cn.lines) {
      try { const r = await api("/erp/api/sales/credit-notes/" + encodeURIComponent(id), {quiet: true}); cn = r.credit_note; }
      catch (e) { safeErr(e); return; }
    }
    ERP.modal({title: "Nota de crédito " + cn.number, bodyHTML: renderCreditDetail(cn), size: "md", onMount: (panel, close) => {
      panel.querySelectorAll("[data-cn-action]").forEach((b) => b.addEventListener("click", async () => {
        const act = b.getAttribute("data-cn-action");
        if (act === "issue") { close(null); setTimeout(() => openIssueCreditModal(cn), 20); }
        else if (act === "void") { close(null); setTimeout(() => openVoidCreditModal(cn), 20); }
        else if (act === "delete") {
          ERP.setBtnLoading(b, true, "Eliminando…");
          try { await api("/erp/api/sales/credit-notes/" + cn.id, {method: "DELETE"}); close(true); toast("Nota de crédito eliminada."); refreshCurrentTab(); }
          catch (e) { ERP.setBtnLoading(b, false); toast(e && e.message ? e.message : String(e), true); }
        }
      }));
    }});
  }
  async function openIssueCreditModal(cn) {
    if (!requirePerm("sales.credit_notes.issue")) return;
    const seqs = await loadIssueSequences();
    const bodyHTML = '<form id="facCreditIssueForm" novalidate>'
      + '<p class="hint">Emitir/autorizar la nota de crédito <strong>' + esc(cn.number) + "</strong> la vuelve inmutable y acredita el saldo de la factura. Estado fiscal preparado para integración.</p>"
      + '<div class="fac-form-grid"><label>Fecha de emisión<input type="date" name="issue_date" value="' + esc(cn.issue_date || new Date().toISOString().slice(0, 10)) + '"></label>'
      + '<label>Secuencia fiscal (opcional)<select name="fiscal_sequence_id"><option value="">Sin comprobante fiscal</option>'
      + seqs.map((s) => '<option value="' + esc(s.id) + '">' + esc(s.document_type) + " · " + esc(s.prefix) + " · próximo " + esc(String(s.next_number)) + "</option>").join("")
      + "</select></label></div>"
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="submit" class="btn-primary btn-sm" data-form-save>Emitir / autorizar</button></div></form>';
    ERP.modal({title: "Emitir nota de crédito " + cn.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
      const form = panel.querySelector("#facCreditIssueForm"), btn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); formErr(panel, null);
        const fd = new FormData(form);
        const body = {issue_date: String(fd.get("issue_date") || ""), idempotency_key: idemKey("cnissue")};
        if (fd.get("fiscal_sequence_id")) body.fiscal_sequence_id = String(fd.get("fiscal_sequence_id"));
        ERP.setBtnLoading(btn, true, "Emitiendo…");
        try {
          const r = await api("/erp/api/sales/credit-notes/" + cn.id + "/issue", {method: "POST", body: body});
          ERP.setBtnLoading(btn, false); close(true); toast("Nota de crédito emitida.");
          refreshCurrentTab();
          if (r.credit_note) setTimeout(() => openCreditDetail(r.credit_note.id, r.credit_note), 80);
        } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
      });
    }});
  }
  function openVoidCreditModal(cn) {
    if (!requirePerm("sales.credit_notes.void")) return;
    const bodyHTML = '<form id="facCreditVoidForm" novalidate><p class="hint">Anular el borrador de nota de crédito <strong>' + esc(cn.number) + "</strong>.</p>"
      + '<label>Motivo<input name="reason" maxlength="300" placeholder="Motivo de anulación (opcional)"></label>'
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="submit" class="btn-danger btn-sm" data-form-save>Anular borrador</button></div></form>';
    ERP.modal({title: "Anular nota de crédito", bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
      const form = panel.querySelector("#facCreditVoidForm"), btn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); formErr(panel, null);
        ERP.setBtnLoading(btn, true, "Anulando…");
        try {
          await api("/erp/api/sales/credit-notes/" + cn.id + "/void", {method: "POST", body: {reason: String(new FormData(form).get("reason") || "")}});
          ERP.setBtnLoading(btn, false); close(true); toast("Nota de crédito anulada."); refreshCurrentTab();
        } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
      });
    }});
  }

  /* ================= DOCUMENTOS FISCALES ================= */
  function seqItemHtml(x) {
    const meta = ["Tipo " + x.document_type, "Prefijo " + (x.prefix || "—"),
      "Rango " + x.range_start + "–" + x.range_end, "Próximo " + x.next_number];
    const vig = [x.valid_from ? "Desde " + dmyDate(x.valid_from) : "", x.valid_until ? "Hasta " + dmyDate(x.valid_until) : ""].filter(Boolean).join(" · ");
    return '<div class="fac-item" data-fac-seq="' + esc(x.id) + '">'
      + '<div class="fac-item-main" style="cursor:default"><span class="fac-avatar" aria-hidden="true">' + esc(venInitials(x.document_type || "NCF")) + "</span>"
      + '<span class="fac-item-body"><span class="fac-item-title">' + esc(x.document_type) + " · " + esc(x.prefix || "Sin prefijo") + "</span>"
      + '<span class="fac-item-meta">' + meta.map((m) => "<span>" + esc(m) + "</span>").join('<span aria-hidden="true">·</span>') + "</span>"
      + (vig ? '<span class="fac-item-sub">Vigencia: ' + esc(vig) + "</span>" : "") + "</span></div>"
      + '<span class="fac-item-side"><span class="badge ' + statusClass(x.status) + '">' + esc(statusLabel(x.status)) + "</span></span>"
      + (hasPerm("sales.fiscal_sequences.manage") ? '<button type="button" class="fac-menu-btn" data-fac-seq-menu="' + esc(x.id) + '" aria-label="Acciones de secuencia ' + esc(x.document_type) + '">' + icon("moreVertical") + "</button>" : "")
      + "</div>";
  }
  async function loadSequences() {
    const box = qs("#seqList");
    if (!box) return;
    box.innerHTML = skeletonHtml(2);
    let r;
    try { r = await api("/erp/api/sales/fiscal-sequences?limit=200", {quiet: true}); }
    catch (e) { box.innerHTML = ""; showBanner("fiscalBanner", e, retryBanner("fiscalBanner", loadSequences)); return; }
    cache.sequences = r.sequences || [];
    if (!cache.sequences.length) {
      box.innerHTML = emptyHtml("No hay secuencias fiscales configuradas.", hasPerm("sales.fiscal_sequences.manage") ? "Crea una secuencia para preparar la numeración fiscal." : "Un administrador puede configurar secuencias.");
    } else {
      box.innerHTML = cache.sequences.map(seqItemHtml).join("");
      box.querySelectorAll("[data-fac-seq-menu]").forEach((b) => b.addEventListener("click", (e) => {
        e.stopPropagation();
        const seq = cache.sequences.find((x) => x.id === b.getAttribute("data-fac-seq-menu"));
        if (!seq) return;
        const items = [
          {label: seq.status === "active" ? "Desactivar secuencia" : "Activar secuencia", onClick: async () => {
            try {
              await api("/erp/api/sales/fiscal-sequences/" + seq.id, {method: "PATCH", body: {status: seq.status === "active" ? "inactive" : "active"}});
              toast("Secuencia actualizada."); await loadSequences();
            } catch (err) { safeErr(err); }
          }},
          {label: "Eliminar secuencia", onClick: async () => {
            try { await api("/erp/api/sales/fiscal-sequences/" + seq.id, {method: "DELETE"}); toast("Secuencia eliminada."); await loadSequences(); }
            catch (err) { safeErr(err); }
          }}
        ];
        ERP.menu(b, items);
      }));
    }
  }
  function openNewSequenceModal() {
    if (!requirePerm("sales.fiscal_sequences.manage")) return;
    const bodyHTML = '<form id="facSeqForm" novalidate>'
      + '<div class="fac-note">Preparación de numeración fiscal. No se simula aceptación DGII.</div>'
      + '<div class="fac-form-grid">'
      + '<label>Tipo de documento *<input name="document_type" maxlength="20" placeholder="Ej.: B01" required></label>'
      + '<label>Prefijo<input name="prefix" maxlength="20" placeholder="Ej.: B"></label>'
      + '<label>Inicio de rango *<input name="range_start" type="number" min="1" value="1" required></label>'
      + '<label>Fin de rango *<input name="range_end" type="number" min="1" value="1000" required></label>'
      + '<label>Próximo número<input name="next_number" type="number" min="1" placeholder="Igual al inicio"></label>'
      + '<label>Estado<select name="status"><option value="active">Activa</option><option value="inactive">Inactiva</option></select></label>'
      + '<label>Válida desde<input name="valid_from" type="date"></label>'
      + '<label>Válida hasta<input name="valid_until" type="date"></label>'
      + "</div>"
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="submit" class="btn-primary btn-sm" data-form-save>Crear secuencia</button></div></form>';
    ERP.modal({title: "Nueva secuencia fiscal", bodyHTML: bodyHTML, size: "md", onMount: (panel, close) => {
      const form = panel.querySelector("#facSeqForm"), btn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); formErr(panel, null);
        const fd = new FormData(form);
        const body = {document_type: String(fd.get("document_type") || "").trim(), prefix: String(fd.get("prefix") || "").trim(),
          range_start: Number(fd.get("range_start")), range_end: Number(fd.get("range_end")),
          status: String(fd.get("status") || "active")};
        if (fd.get("next_number")) body.next_number = Number(fd.get("next_number"));
        if (fd.get("valid_from")) body.valid_from = String(fd.get("valid_from"));
        if (fd.get("valid_until")) body.valid_until = String(fd.get("valid_until"));
        ERP.setBtnLoading(btn, true, "Creando…");
        try {
          await api("/erp/api/sales/fiscal-sequences", {method: "POST", body: body});
          ERP.setBtnLoading(btn, false); close(true); toast("Secuencia fiscal creada."); await loadSequences();
        } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
      });
    }});
  }
  async function loadFiscalDocs() {
    showBanner("fiscalBanner", null);
    const box = qs("#fiscalDocsList");
    if (!box) return;
    if (!box._loaded) box.innerHTML = skeletonHtml(3);
    const params = new URLSearchParams({document_status: "issued", limit: String(PAGE), offset: String((pages.fiscales - 1) * PAGE)});
    let r;
    try { r = await api("/erp/api/sales/invoices?" + params.toString(), {quiet: true}); }
    catch (e) { box._loaded = true; box.innerHTML = ""; showBanner("fiscalBanner", e, retryBanner("fiscalBanner", loadFiscalDocs)); return; }
    box._loaded = true;
    const list = r.invoices || [];
    box._fiscalMap = {};
    list.forEach((x) => { box._fiscalMap[x.id] = x; });
    if (!list.length) box.innerHTML = emptyHtml("Aún no hay documentos fiscales emitidos.", "Las facturas emitidas aparecerán aquí para seguimiento fiscal preparado.");
    else {
      box.innerHTML = list.map((x) => '<div class="fac-item">'
        + '<button type="button" class="fac-item-main" data-fac-fdoc-open="' + esc(x.id) + '" aria-label="Ver factura ' + esc(x.number) + '">'
        + '<span class="fac-avatar" aria-hidden="true">' + esc(venInitials(x.fiscal_document_type || "NCF")) + "</span>"
        + '<span class="fac-item-body"><span class="fac-item-title">' + esc(x.fiscal_document_number || "Sin comprobante") + " · " + esc(x.number) + "</span>"
        + '<span class="fac-item-meta"><span>' + esc(x.contact_name || "Cliente") + "</span><span aria-hidden=\"true\">·</span><span>" + esc(dmyDate(x.issue_date)) + "</span></span>"
        + '<span class="fac-item-sub">Tipo ' + esc(x.fiscal_document_type || "—") + " · Total " + esc(money(x.grand_total_cents)) + "</span></span></button>"
        + '<span class="fac-item-side"><span class="badge ' + statusClass(x.fiscal_status || "not_applicable") + '">' + esc(statusLabel(x.fiscal_status || "not_applicable")) + "</span></span>"
        + (hasPerm("sales.invoices.fiscal_status") ? '<button type="button" class="fac-menu-btn" data-fac-fdoc-menu="' + esc(x.id) + '" aria-label="Acciones fiscales de ' + esc(x.number) + '">' + icon("moreVertical") + "</button>" : "")
        + "</div>").join("");
      box.querySelectorAll("[data-fac-fdoc-open]").forEach((b) => b.addEventListener("click", () => openInvoiceDetail(b.getAttribute("data-fac-fdoc-open"))));
      box.querySelectorAll("[data-fac-fdoc-menu]").forEach((b) => b.addEventListener("click", (e) => {
        e.stopPropagation();
        const x = box._fiscalMap[b.getAttribute("data-fac-fdoc-menu")];
        if (!x) return;
        ERP.menu(b, [
          {label: "Ver factura", onClick: () => openInvoiceDetail(x.id)},
          {label: "Actualizar estado fiscal", onClick: () => openFiscalStatusModal(x)}
        ]);
      }));
    }
    if (pagers.fiscales) pagers.fiscales.set(pages.fiscales, (r.pagination || {}).total || 0, PAGE);
  }
  async function openPickPendingModal(kind) {
    if (!requirePerm("sales.invoices.manage")) return;
    let list;
    try { list = await fetchPendingSource(kind, true); } catch (e) { safeErr(e); return; }
    if (!list.length) { toast(kind === "order" ? "No hay pedidos con cantidades pendientes." : "No hay entregas pendientes.", true); return; }
    const bodyHTML = '<form id="facPickSourceForm"><label>' + (kind === "delivery" ? "Entrega pendiente" : "Pedido pendiente")
      + '<select name="source_id">' + list.map((x) => '<option value="' + esc(x.source_id) + '">'
        + esc((kind === "delivery" ? "Entrega " + x.number + " · Pedido " + (x.order_number || "") : "Pedido " + x.number) + " · " + (x.contact_name || "Cliente") + " · " + money(x.estimated_total_cents || 0)) + "</option>").join("")
      + "</select></label><p class=\"form-err hidden\" data-form-err role=\"alert\"></p>"
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="submit" class="btn-primary btn-sm" data-form-save>Facturar</button></div></form>';
    ERP.modal({title: "Facturar desde " + (kind === "delivery" ? "entrega" : "pedido"), bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
      const form = panel.querySelector("#facPickSourceForm"), btn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        const id = String(new FormData(form).get("source_id") || "");
        const src = list.find((x) => x.source_id === id);
        close(true);
        setTimeout(() => openInvoiceEditor({order_id: kind === "order" ? id : "", dispatch_id: kind === "delivery" ? id : "", sourceItem: src}), 40);
      });
    }});
  }

  /* ================= TABS / INIT ================= */
  const SECONDARY = [
    {id: "notas-credito", label: "Notas de crédito", icon: "undo", desc: "Notas de crédito sobre facturas emitidas"},
    {id: "documentos-fiscales", label: "Documentos fiscales", icon: "file", desc: "Secuencias, comprobantes y estado fiscal preparado"}
  ];
  function secondaryIds() { return SECONDARY.map((x) => x.id); }
  function loadTab(id) {
    if (id === "facturas") return loadInvoices();
    if (id === "por-facturar") return loadPending();
    if (id === "notas-credito") return loadCreditNotes();
    if (id === "documentos-fiscales") return Promise.all([loadSequences(), loadFiscalDocs()]);
    return loadSummary();
  }
  function refreshCurrentTab() { return loadTab(currentTab || "resumen").catch(() => {}); }
  function syncMoreButton(sectionId) {
    const b = qs("#btnMoreSections");
    if (!b) return;
    const active = secondaryIds().includes(sectionId);
    b.classList.toggle("active", active);
    b.setAttribute("aria-selected", active ? "true" : "false");
  }
  function setMorePanelExpanded(open) {
    const root = (window.ERP && window.ERP.activeViewEl) || document;
    const top = root.querySelector("#btnMoreSections");
    if (top) top.setAttribute("aria-expanded", open ? "true" : "false");
    if (window.ERP && ERP.setModuleTabExpanded) ERP.setModuleTabExpanded("mas", open);
  }
  function openMorePanel(origin) {
    const viewRoot = (window.ERP && window.ERP.activeViewEl) || document;
    const trigger = origin === "bottom" ? viewRoot.querySelector('#moduleTabbar [data-mtab="mas"]') : viewRoot.querySelector("#btnMoreSections");
    const activeId = currentTab;
    const bodyHTML = '<div id="facMoreSectionsPanel" class="fac-more-list" role="menu" aria-label="Más secciones de Facturación">'
      + SECONDARY.map((x) => {
        const active = activeId === x.id;
        return '<button type="button" role="menuitem" class="fac-more-item' + (active ? " active" : "") + '" data-more-section="' + esc(x.id) + '"' + (active ? ' aria-current="page"' : "") + ">"
          + '<span class="fac-more-item-ico" aria-hidden="true">' + icon(x.icon) + "</span>"
          + '<span class="fac-more-item-main"><strong>' + esc(x.label) + "</strong><span class=\"fac-more-item-desc\">" + esc(x.desc) + "</span></span>"
          + (active ? '<span class="badge info">Actual</span>' : "") + "</button>";
      }).join("") + "</div>";
    setMorePanelExpanded(true);
    ERP.modal({title: "Más secciones de Facturación", bodyHTML: bodyHTML, size: "sm", onClose: () => {
      setMorePanelExpanded(false);
      if (trigger && trigger.isConnected) setTimeout(() => { try { trigger.focus({preventScroll: true}); } catch (e) {} }, 30);
    }, onMount: (panel, close) => {
      const items = Array.from(panel.querySelectorAll("[data-more-section]"));
      items.forEach((btn) => btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-more-section");
        close(null);
        setTimeout(() => { if (ERP.setActiveTab) ERP.setActiveTab(id); }, 0);
      }));
      panel.addEventListener("keydown", (e) => {
        const idx = items.indexOf(document.activeElement);
        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          e.preventDefault(); if (!items.length) return;
          const n = e.key === "ArrowDown" ? (idx + 1) % items.length : (idx <= 0 ? items.length - 1 : idx - 1);
          items[n].focus();
        } else if (e.key === "Home") { e.preventDefault(); if (items[0]) items[0].focus(); }
        else if (e.key === "End") { e.preventDefault(); if (items.length) items[items.length - 1].focus(); }
      });
      if (items.length) setTimeout(() => { try { items[0].focus(); } catch (e) {} }, 60);
    }});
  }

  function bindSearch(id, key, loader) {
    const el = qs("#" + id); if (!el) return;
    el.addEventListener("input", debounce(() => {
      if (pages[key] !== undefined) pages[key] = 1;
      loader().catch(safeErr);
    }, 300));
  }
  function bindSelect(id, key, loader) {
    const el = qs("#" + id); if (!el) return;
    el.addEventListener("change", () => { if (pages[key] !== undefined) pages[key] = 1; loader().catch(safeErr); });
  }
  bindSearch("invoicesSearch", "facturas", loadInvoices);
  bindSelect("invoicesStatusFilter", "facturas", loadInvoices);
  bindSelect("invoicesFiscalFilter", "facturas", loadInvoices);
  bindSelect("invoicesFinancialFilter", "facturas", loadInvoices);
  bindSearch("pendingSearch", "pendientes", loadPending);
  bindSelect("pendingSourceFilter", "pendientes", loadPending);
  bindSearch("creditSearch", "notas", loadCreditNotes);

  qsa("[data-fac-view]").forEach((b) => b.addEventListener("click", () => setViewMode(b.getAttribute("data-fac-view"))));
  const fab = qs("#fab"); if (fab) fab.addEventListener("click", () => openInvoiceEditor({}));
  ["#btnNewInvoice", "#btnQuickInvoice"].forEach((sel) => { const b = qs(sel); if (b) b.addEventListener("click", () => openInvoiceEditor({})); });
  const btnQuickPending = qs("#btnQuickPending");
  if (btnQuickPending) btnQuickPending.addEventListener("click", () => { if (ERP.setActiveTab) ERP.setActiveTab("por-facturar"); else { currentTab = "por-facturar"; loadPending().catch(safeErr); } });
  const btnQuickSettings = qs("#btnQuickSettings"); if (btnQuickSettings) btnQuickSettings.addEventListener("click", openSettingsModal);
  const btnPendingOrder = qs("#btnPendingOrder"); if (btnPendingOrder) btnPendingOrder.addEventListener("click", () => openPickPendingModal("order"));
  const btnNewCredit = qs("#btnNewCredit"); if (btnNewCredit) btnNewCredit.addEventListener("click", () => openNewCreditModal());
  const btnNewSeq = qs("#btnNewSequence"); if (btnNewSeq) btnNewSeq.addEventListener("click", openNewSequenceModal);
  const btnMore = qs("#btnMoreSections"); if (btnMore) btnMore.addEventListener("click", () => openMorePanel("top"));

  (async function initFacturacion() {
    const usp = new URLSearchParams(location.search);
    let vista = (usp.get("vista") || "").toLowerCase();
    if (vista === "secuencias") vista = "documentos-fiscales";
    const accion = (usp.get("accion") || "").toLowerCase();
    const validTabs = ["resumen", "facturas", "por-facturar", "notas-credito", "documentos-fiscales"];
    if (vista && !validTabs.includes(vista)) vista = "resumen";
    try {
      const r = await api("/erp/api/me");
      me = r.user;
    } catch (e) { location.href = "/erp/"; return; }
    await Promise.allSettled([loadPermissions(), loadSettings(), loadPrefs(), loadLookups()]);
    applyPermissionUI();
    // Si el usuario no puede gestionar, ocultar acciones de alta directa.
    if (ERP.paginator) {
      const cfg = [
        ["facturas", "#invoicesPager", loadInvoices],
        ["pendientes", "#pendingPager", loadPending],
        ["notas", "#creditPager", loadCreditNotes],
        ["fiscales", "#fiscalDocsPager", loadFiscalDocs]
      ];
      cfg.forEach(([key, sel, loader]) => {
        if (qs(sel)) pagers[key] = ERP.paginator(qs(sel), {page: 1, total: 0, pageSize: PAGE,
          onChange: (p) => { pages[key] = p; loader().catch(safeErr); }});
      });
    }
    const qInit = (usp.get("q") || "").trim();
    if (qInit) {
      const target = vista === "facturas" ? "#invoicesSearch" : vista === "por-facturar" ? "#pendingSearch" : vista === "notas-credito" ? "#creditSearch" : "#invoicesSearch";
      const inp = qs(target); if (inp) inp.value = qInit;
    }
    ERP.initModuleTabs({
      tabs: [
        {id: "resumen", label: "Resumen", icon: "landmark"},
        {id: "facturas", label: "Facturas", icon: "receipt"},
        {id: "por-facturar", label: "Por facturar", icon: "list"},
        {id: "mas", label: "Más", icon: "moreVertical", ariaHaspopup: "dialog", go: () => openMorePanel("bottom")},
        {id: "notas-credito", label: "Notas de crédito", icon: "undo", hidden: true, parent: "mas"},
        {id: "documentos-fiscales", label: "Documentos fiscales", icon: "file", hidden: true, parent: "mas"}
      ],
      onTab: (id) => {
        syncMoreButton(id);
        if (!tabReady || currentTab !== id) {
          tabReady = true; currentTab = id;
          loadTab(id).catch(safeErr);
        }
      }
    });
    if (vista && vista !== "resumen") setTimeout(() => { if (ERP.setActiveTab) ERP.setActiveTab(vista); }, 120);
    if (accion === "factura") {
      setTimeout(() => {
        openInvoiceEditor({order_id: usp.get("order_id") || "", dispatch_id: usp.get("dispatch_id") || ""}).catch(safeErr);
      }, 380);
    }
  })();
  window.__erpMount = () => { refreshCurrentTab(); };
})();
