/* Finanzas: cobros, aplicaciones, anticipos, cartera, caja/bancos,
   movimientos y reversiones auditadas sobre /api/sales/*. */
(function () {
  "use strict";
  const S = window.SalesShared;
  if (!S) { console.error("SalesShared no cargado"); return; }
  const qs = S.qs, qsa = S.qsa;
  const { money, dmyDate, dmyTime, venInitials, statusLabel, statusClass,
    formErr, idemKey, skeletonHtml, centsFromInput, createRemotePicker, contactItem,
    openQuickClientModal, emptyHtml } = S;
  const PAGE = 20;
  let me = null, isAdmin = false, can = {};
  let currentTab = "resumen", tabReady = false;
  let pages = {cobros: 1, cartera: 1, anticipos: 1, movimientos: 1};
  const pagers = {};
  let lookups = {methods: [], accounts: [], loaded: false};
  const listMaps = {};

  function hasPerm(p) { return !!(isAdmin || can[p]); }
  function showBanner(id, e, retry) {
    const b = qs("#" + id); if (!b) return;
    if (!e) { b.classList.add("hidden"); b.innerHTML = ""; return; }
    b.innerHTML = "<span>" + esc(e && e.message ? e.message : String(e)) + "</span>"
      + (retry ? ' <button type="button" class="btn-mini" data-retry>Reintentar</button>' : "");
    b.classList.remove("hidden");
    const rb = b.querySelector("[data-retry]"); if (rb && retry) rb.addEventListener("click", retry);
  }
  function retryBanner(id, loader) { return () => loader().catch(() => {}); }
  function debounce(fn, ms) {
    let t = null;
    return function () { const args = arguments, ctx = this; clearTimeout(t); t = setTimeout(() => fn.apply(ctx, args), ms == null ? 250 : ms); };
  }
  function go(url) { location.href = url; }
  function safeErr(e) { if (e) toast(e && e.message ? e.message : String(e), true); }
  function requirePerm(p) { if (hasPerm(p)) return true; toast("No tienes permiso para esta acción.", true); return false; }
  function permissionNote() { return "No tienes permiso para esta acción."; }
  function applyPermissionUI() {
    const fab = qs("#fab"); if (fab) fab.classList.toggle("hidden", !hasPerm("sales.payments.manage"));
    ["#btnNewPayment", "#btnQuickPayment"].forEach((s) => { const b = qs(s); if (b) b.classList.toggle("hidden", !hasPerm("sales.payments.manage")); });
    const bAlloc = qs("#btnNewAllocation"); if (bAlloc) bAlloc.classList.toggle("hidden", !hasPerm("sales.payments.post"));
    const bAcc = qs("#btnNewAccount"); if (bAcc) bAcc.classList.toggle("hidden", !hasPerm("sales.finance.accounts.manage"));
    const bRec = qs("#btnQuickReceivables"); if (bRec) bRec.classList.toggle("hidden", !hasPerm("sales.finance.view"));
  }

  async function loadPermissions() {
    try {
      const r = await api("/erp/api/sales/me/permissions", {quiet: true});
      can = r.can || {}; isAdmin = !!r.is_admin;
    } catch (e) { can = {}; isAdmin = false; }
    applyPermissionUI();
  }
  async function loadLookups(force) {
    if (lookups.loaded && !force) return lookups;
    const res = await Promise.allSettled([
      api("/erp/api/sales/payment-methods", {quiet: true}),
      api("/erp/api/sales/finance/accounts", {quiet: true})
    ]);
    lookups.methods = res[0].status === "fulfilled" ? ((res[0].value.payment_methods || []).filter((m) => m.active !== false)) : [];
    lookups.accounts = res[1].status === "fulfilled" ? (res[1].value.accounts || []) : [];
    lookups.loaded = true;
    return lookups;
  }
  function methodOptions(selected) {
    return '<option value="">Selecciona método…</option>' + lookups.methods.map((m) =>
      '<option value="' + esc(m.id) + '"' + (m.id === selected ? " selected" : "") + ">" + esc(m.name) + (m.code ? " (" + esc(m.code) + ")" : "") + "</option>").join("");
  }
  function accountOptions(selected) {
    return '<option value="">Cuenta por defecto del método</option>' + lookups.accounts.filter((a) => a.active !== false).map((a) =>
      '<option value="' + esc(a.id) + '"' + (a.id === selected ? " selected" : "") + ">" + esc(a.name) + " · " + (a.type === "cash" ? "Caja" : "Banco") + " · " + esc(money(a.balance_cents || 0)) + "</option>").join("");
  }

  /* ================= RESUMEN ================= */
  function card(label, value, sub, id) {
    return '<div class="fin-card"><span class="fin-card-label">' + esc(label) + "</span>"
      + '<span class="fin-card-value"' + (id ? ' id="' + esc(id) + '"' : "") + ">" + esc(value) + "</span>"
      + (sub ? '<span class="fin-card-sub">' + esc(sub) + "</span>" : "") + "</div>";
  }
  async function loadSummary() {
    showBanner("finOverviewBanner", null);
    const box = qs("#finSummary"), recent = qs("#finRecentList");
    if (!box) return;
    box.innerHTML = skeletonHtml(3); if (recent) recent.innerHTML = skeletonHtml(2);
    const res = await Promise.allSettled([
      api("/erp/api/sales/finance/summary", {quiet: true}),
      api("/erp/api/sales/payments?limit=6", {quiet: true})
    ]);
    if (res[0].status === "rejected") {
      box.innerHTML = "";
      showBanner("finOverviewBanner", res[0].reason, retryBanner("finOverviewBanner", loadSummary));
    } else {
      const s = res[0].value || {};
      const cashTotal = (s.accounts || []).reduce((a, x) => a + (x.balance_cents || 0), 0);
      box.innerHTML = card("Cuentas por cobrar", money(s.receivables_total_cents || 0),
          (s.open_invoices != null ? s.open_invoices : 0) + " factura(s) con saldo", "finCardReceivables")
        + card("Vencido", money(s.overdue_total_cents || 0), (s.overdue_invoices != null ? s.overdue_invoices : 0) + " factura(s) vencida(s)", "finCardOverdue")
        + card("Cobros del mes", money(s.posted_payments_month_cents || 0), "Total contabilizado " + money(s.posted_payments_total_cents || 0), "finCardMonth")
        + card("Anticipos disponibles", money(s.advances_available_total_cents || 0), "Cobros sin aplicar", "finCardAdvances")
        + card("Caja y bancos", money(cashTotal), (s.accounts || []).length + " cuenta(s)", "finCardCash")
        + card("Cuentas por pagar", money(s.payables_total_cents || 0), "Integración con Compras pendiente", "finCardPayables");
    }
    if (recent) {
      if (res[1].status === "fulfilled") {
        const list = res[1].value.payments || [];
        listMaps.payments = {};
        list.forEach((x) => { listMaps.payments[x.id] = x; });
        recent.innerHTML = list.length ? list.map(paymentItemHtml).join("")
          : emptyHtml("Aún no hay cobros.", "Registra un cobro directo o desde una factura emitida.");
        bindPaymentRows(recent, listMaps.payments);
      } else {
        recent.innerHTML = emptyHtml("No se pudieron cargar los cobros recientes.", res[1].reason && res[1].reason.message ? res[1].reason.message : "");
      }
    }
  }

  /* ================= COBROS ================= */
  function paymentStatusBadge(p) {
    return '<span class="badge ' + statusClass(p.status) + '">' + esc(statusLabel(p.status)) + "</span>";
  }
  function paymentItemHtml(p) {
    const meta = [dmyDate(p.payment_date), p.payment_method_name || "", p.account_name || "", p.reference || ""].filter(Boolean);
    const sub = p.status === "posted" && p.unapplied_cents != null
      ? "Aplicado " + money(p.allocated_cents || 0) + " · Sin aplicar " + money(p.unapplied_cents || 0)
      : (p.status === "voided" ? "Anulado" + (p.void_reason ? ": " + p.void_reason : "") : "Borrador");
    return '<div class="fin-item" data-pay-id="' + esc(p.id) + '">'
      + '<button type="button" class="fin-item-main" data-pay-open="' + esc(p.id) + '" aria-label="Ver cobro ' + esc(p.number) + '">'
      + '<span class="fin-avatar" aria-hidden="true">' + esc(venInitials(p.contact_name || p.number)) + "</span>"
      + '<span class="fin-item-body"><span class="fin-item-title">' + esc(p.number) + " · " + esc(p.contact_name || "Cliente") + "</span>"
      + '<span class="fin-item-meta">' + meta.map((m) => "<span>" + esc(m) + "</span>").join('<span aria-hidden="true">·</span>') + "</span>"
      + '<span class="fin-item-sub">' + esc(sub) + "</span></span></button>"
      + '<span class="fin-item-side"><span class="fin-amount in">' + esc(money(p.amount_cents)) + "</span>" + paymentStatusBadge(p)
      + (p.unapplied_cents > 0 && p.status === "posted" ? '<span class="badge info">Anticipo</span>' : "") + "</span>"
      + '<button type="button" class="fin-menu-btn" data-pay-menu="' + esc(p.id) + '" aria-label="Acciones de cobro ' + esc(p.number) + '" title="Acciones">' + icon("moreVertical") + "</button>"
      + "</div>";
  }
  function paymentMenu(p, anchor) {
    const items = [{label: "Ver detalle", onClick: () => openPaymentDetail(p.id)}];
    if (p.status === "draft") {
      if (hasPerm("sales.payments.manage")) items.push({label: "Editar borrador", onClick: () => openEditPaymentModal(p)});
      if (hasPerm("sales.payments.post")) items.push({label: "Contabilizar cobro", onClick: () => openPostPaymentModal(p)});
      if (hasPerm("sales.payments.manage")) items.push({label: "Eliminar borrador", onClick: () => confirmDeletePayment(p)});
    }
    if (p.status === "posted") {
      if (hasPerm("sales.payments.post") && (p.unapplied_cents || 0) > 0) items.push({label: "Aplicar a factura", onClick: () => openApplyModal(p.id)});
      if (hasPerm("sales.payments.void")) items.push({label: "Anular cobro", onClick: () => openVoidPaymentModal(p)});
    }
    ERP.menu(anchor, items);
  }
  function bindPaymentRows(box, map) {
    box.querySelectorAll("[data-pay-open]").forEach((b) => b.addEventListener("click", () => openPaymentDetail(b.getAttribute("data-pay-open"))));
    box.querySelectorAll("[data-pay-menu]").forEach((b) => b.addEventListener("click", (e) => {
      e.stopPropagation();
      const id = b.getAttribute("data-pay-menu");
      let p = null;
      if (map) p = map[id];
      if (!p) p = ((listMaps.payments || {})[id]) || null;
      if (p) paymentMenu(p, b);
    }));
  }
  async function loadPayments() {
    showBanner("paymentsBanner", null);
    const box = qs("#paymentsList"); if (!box) return;
    if (!box._loaded) box.innerHTML = skeletonHtml(3);
    const params = new URLSearchParams({limit: String(PAGE), offset: String((pages.cobros - 1) * PAGE)});
    const q = (qs("#paymentsSearch").value || "").trim();
    const st = qs("#paymentsStatusFilter").value || "";
    if (q) params.set("q", q); if (st) params.set("status", st);
    let r;
    try { r = await api("/erp/api/sales/payments?" + params.toString(), {quiet: true}); }
    catch (e) { box._loaded = true; box.innerHTML = ""; showBanner("paymentsBanner", e, retryBanner("paymentsBanner", loadPayments)); return; }
    box._loaded = true;
    const list = r.payments || [];
    listMaps.payments = {};
    list.forEach((x) => { listMaps.payments[x.id] = x; });
    if (!list.length) box.innerHTML = emptyHtml(q || st ? "Sin cobros con esos filtros." : "Aún no hay cobros registrados.", "Puedes registrar un cobro directo o precargado desde una factura.");
    else { box.innerHTML = list.map(paymentItemHtml).join(""); bindPaymentRows(box, listMaps.payments); }
    if (pagers.cobros) pagers.cobros.set(pages.cobros, (r.pagination || {}).total || 0, PAGE);
  }
  async function confirmDeletePayment(p) {
    if (!requirePerm("sales.payments.manage")) return;
    const bodyHTML = '<div class="fin-note">Se eliminará el borrador de cobro <strong>' + esc(p.number) + "</strong>.</div>"
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="button" class="btn-danger btn-sm" id="finConfirmDelete">Eliminar borrador</button></div>';
    ERP.modal({title: "Eliminar borrador de cobro", bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      const btn = panel.querySelector("#finConfirmDelete");
      btn.addEventListener("click", async () => {
        ERP.setBtnLoading(btn, true, "Eliminando…");
        try {
          await api("/erp/api/sales/payments/" + p.id, {method: "DELETE"});
          ERP.setBtnLoading(btn, false); close(true); toast("Borrador de cobro eliminado."); refreshCurrentTab();
        } catch (e) { ERP.setBtnLoading(btn, false); formErr(panel, e && e.message ? e.message : String(e)); }
      });
    }});
  }

  /* ================= NUEVO / EDITAR COBRO ================= */
  async function openPaymentModal(opts) {
    opts = opts || {};
    if (!requirePerm("sales.payments.manage")) return;
    let invoiceCtx = null;
    let prefillContact = null;
    if (opts.invoiceId) {
      try {
        const r = await api("/erp/api/sales/invoices/" + encodeURIComponent(opts.invoiceId), {quiet: true});
        const inv = r.invoice;
        if (!inv) throw new Error("Factura no encontrada.");
        if (inv.document_status !== "issued" || inv.status === "voided") throw new Error("La factura no está emitida o fue anulada.");
        const bal = Number(inv.balance_due_cents || 0);
        if (bal <= 0) throw new Error("La factura no tiene saldo pendiente por cobrar.");
        invoiceCtx = {id: inv.id, number: inv.number, contact_id: inv.contact_id, contact_name: inv.contact_name || "",
          balance_cents: bal, currency: inv.currency || "DOP", due_date: inv.due_date || "", issue_date: inv.issue_date || ""};
        prefillContact = contactItem({id: inv.contact_id, name: inv.contact_name || "Cliente", legal_name: "",
          type: "company", doc_type: "", doc_number: "", email: "", phone: ""});
      } catch (e) { safeErr(e); return; }
    } else if (opts.contactId) {
      try {
        const r = await api("/erp/api/contacts/" + encodeURIComponent(opts.contactId), {quiet: true});
        if (r && r.contact) prefillContact = contactItem(r.contact);
      } catch (e) { /* el usuario puede buscar el cliente */ }
    }
    await loadLookups();
    const today = new Date().toISOString().slice(0, 10);
    let prefillAmount = invoiceCtx ? invoiceCtx.balance_cents : null;
    if (opts.amountCents != null && Number.isFinite(Number(opts.amountCents)) && Number(opts.amountCents) > 0) {
      prefillAmount = invoiceCtx ? Math.min(invoiceCtx.balance_cents, Math.round(Number(opts.amountCents))) : Math.round(Number(opts.amountCents));
    }
    const amountVal = prefillAmount != null && isFinite(prefillAmount) ? (prefillAmount / 100).toFixed(2) : "";
    const canPost = hasPerm("sales.payments.post");
    const bodyHTML = '<form id="finPaymentForm" class="fin-form" novalidate>'
      + (invoiceCtx ? '<div class="fin-client-context" id="finInvoiceCtx"><strong>Cobro precargado desde factura ' + esc(invoiceCtx.number) + "</strong>"
        + '<div class="fin-item-sub">Cliente: ' + esc(invoiceCtx.contact_name) + " · Saldo pendiente: " + esc(money(invoiceCtx.balance_cents))
        + (invoiceCtx.due_date ? " · Vencimiento: " + esc(dmyDate(invoiceCtx.due_date)) : "") + "</div>"
        + '<div class="fin-item-sub">El cobro se aplicará a esta factura al contabilizarlo. No se permite sobrepago.</div></div>' : "")
      + '<div class="fin-form-grid">'
      + '<div class="fin-form-wide" id="finPaymentClientBox"' + (invoiceCtx ? ' hidden' : "") + '><label>Cliente <span class="fin-req">*</span><div id="finPayClientPicker"></div><input type="hidden" name="contact_id" id="finPayContactId" value="' + esc(invoiceCtx ? invoiceCtx.contact_id : (prefillContact ? prefillContact.id : "")) + '"></label>'
      + '<p class="field-error hidden" id="finPayClientError" role="alert" style="color:var(--error);font-size:.8rem"></p></div>'
      + '<label>Fecha del cobro<input type="date" name="payment_date" value="' + today + '" required></label>'
      + '<label>Método de pago <span class="fin-req">*</span><select name="payment_method_id" required>' + methodOptions("") + "</select></label>"
      + '<label>Cuenta de caja/banco<select name="account_id">' + accountOptions("") + "</select></label>"
      + '<label>Monto <span class="fin-req">*</span><input name="amount" id="finPayAmount" inputmode="decimal" value="' + esc(amountVal) + '" placeholder="0.00" required></label>'
      + '<label>Referencia<input name="reference" maxlength="120" placeholder="Transferencia, cheque, recibo…"></label>'
      + '<label class="fin-form-wide">Notas<textarea name="notes" rows="2" maxlength="500" placeholder="Observaciones del cobro"></textarea></label>'
      + "</div>"
      + (invoiceCtx ? '<p class="hint" id="finPayBalanceHint">Monto máximo permitido: ' + esc(money(invoiceCtx.balance_cents)) + "</p>" : '<p class="hint">Si se contabiliza sin aplicar a una factura, el cobro queda como anticipo disponible del cliente.</p>')
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="submit" class="btn-ghost btn-sm" data-form-save>Guardar borrador</button>'
      + (canPost ? '<button type="submit" class="btn-primary btn-sm" data-form-save-post>Guardar y contabilizar</button>' : "")
      + "</div></form>";
    ERP.modal({title: invoiceCtx ? "Nuevo cobro · factura " + invoiceCtx.number : "Nuevo cobro", bodyHTML: bodyHTML, size: "md", onMount: (panel, close) => {
      const form = panel.querySelector("#finPaymentForm"), contactIdInput = panel.querySelector("#finPayContactId");
      const clientError = panel.querySelector("#finPayClientError");
      const btns = panel.querySelectorAll("[data-form-save],[data-form-save-post]");
      let submitting = false, postAfter = false, destroyed = false;
      let clientPicker = null;
      if (!invoiceCtx) {
        clientPicker = createRemotePicker(panel.querySelector("#finPayClientPicker"), {
          kind: "contact", ariaLabel: "Buscar cliente", placeholder: "Buscar por nombre, RNC, cédula o correo…", createLabel: "Crear cliente",
          initial: prefillContact,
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
            clientPicker.setSelected(ci); contactIdInput.value = ci.id;
            if (clientError) clientError.classList.add("hidden");
          }}),
          onChange: (val) => { contactIdInput.value = val ? val.id : ""; if (val && clientError) clientError.classList.add("hidden"); }
        });
        if (prefillContact) contactIdInput.value = prefillContact.id;
      }
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      panel.querySelectorAll("[data-form-save]").forEach((b) => b.addEventListener("click", () => { postAfter = false; }));
      panel.querySelectorAll("[data-form-save-post]").forEach((b) => b.addEventListener("click", () => { postAfter = true; }));
      const amountInput = panel.querySelector("#finPayAmount");
      if (amountInput) amountInput.addEventListener("input", () => {
        const hint = panel.querySelector("#finPayBalanceHint");
        if (!hint || !invoiceCtx) return;
        try {
          const cents = centsFromInput(amountInput.value.trim() || "0", "Monto");
          const rem = invoiceCtx.balance_cents - cents;
          hint.textContent = "Monto máximo permitido: " + money(invoiceCtx.balance_cents) + ". Restaría por cobrar: " + money(Math.max(0, rem)) + ".";
          hint.style.color = rem < 0 ? "var(--error)" : "";
        } catch (e) { hint.textContent = "Monto máximo permitido: " + money(invoiceCtx.balance_cents); }
      });
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); if (submitting || destroyed) return;
        formErr(panel, null); if (clientError) { clientError.textContent = ""; clientError.classList.add("hidden"); }
        const fd = new FormData(form);
        const contactId = invoiceCtx ? invoiceCtx.contact_id : String(fd.get("contact_id") || "").trim();
        if (!contactId) {
          if (clientError) { clientError.textContent = "Selecciona un cliente."; clientError.classList.remove("hidden"); }
          if (clientPicker) clientPicker.focusInput();
          formErr(panel, "Selecciona un cliente."); return;
        }
        let cents;
        try { cents = centsFromInput(String(fd.get("amount") || "").trim(), "Monto"); }
        catch (err) { formErr(panel, err.message); return; }
        if (invoiceCtx && cents > invoiceCtx.balance_cents) {
          formErr(panel, "El monto no puede superar el saldo pendiente de la factura (" + money(invoiceCtx.balance_cents) + "). No se permite sobrepago.");
          return;
        }
        const pmId = String(fd.get("payment_method_id") || "").trim();
        if (!pmId) { formErr(panel, "Selecciona un método de pago."); return; }
        const pdate = String(fd.get("payment_date") || "").trim();
        if (!pdate) { formErr(panel, "La fecha del cobro es obligatoria."); return; }
        const shouldPost = !!(e.submitter && e.submitter.matches("[data-form-save-post]")) || postAfter;
        const body = {contact_id: contactId, payment_method_id: pmId, payment_date: pdate, amount_cents: cents,
          reference: String(fd.get("reference") || ""), notes: String(fd.get("notes") || ""),
          idempotency_key: idemKey("pay"), post: shouldPost};
        const acc = String(fd.get("account_id") || "").trim(); if (acc) body.account_id = acc;
        if (invoiceCtx && shouldPost) body.allocations = [{invoice_id: invoiceCtx.id, amount_cents: cents}];
        submitting = true; btns.forEach((b) => { b.disabled = true; });
        const main = panel.querySelector("[data-form-save-post]") || panel.querySelector("[data-form-save]");
        if (main) ERP.setBtnLoading(main, true, "Guardando…");
        try {
          const r = await api("/erp/api/sales/payments", {method: "POST", body: body});
          close(true);
          toast(shouldPost ? "Cobro contabilizado." : "Cobro guardado como borrador.");
          refreshCurrentTab();
          if (r.payment) setTimeout(() => openPaymentDetail(r.payment.id, r.payment), 100);
        } catch (err) {
          submitting = false; btns.forEach((b) => { b.disabled = false; });
          if (main) ERP.setBtnLoading(main, false);
          formErr(panel, err && err.message ? err.message : String(err));
        }
      });
      setTimeout(() => { try { if (clientPicker) clientPicker.focusInput(); else amountInput.focus(); } catch (e) {} }, 80);
    }});
  }
  async function openEditPaymentModal(p) {
    if (!requirePerm("sales.payments.manage")) return;
    await loadLookups();
    const bodyHTML = '<form id="finEditPaymentForm" class="fin-form" novalidate>'
      + '<p class="hint">Editar borrador <strong>' + esc(p.number) + "</strong> · " + esc(p.contact_name || "Cliente") + "</p>"
      + '<div class="fin-form-grid">'
      + '<label>Fecha<input type="date" name="payment_date" value="' + esc(p.payment_date || "") + '" required></label>'
      + '<label>Método de pago<select name="payment_method_id" required>' + methodOptions(p.payment_method_id || "") + "</select></label>"
      + '<label>Cuenta<select name="account_id">' + accountOptions(p.account_id || "") + "</select></label>"
      + '<label>Monto<input name="amount" inputmode="decimal" value="' + esc((p.amount_cents / 100).toFixed(2)) + '" required></label>'
      + '<label>Referencia<input name="reference" maxlength="120" value="' + esc(p.reference || "") + '"></label>'
      + '<label class="fin-form-wide">Notas<textarea name="notes" rows="2" maxlength="500">' + esc(p.notes || "") + "</textarea></label>"
      + '</div><p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="submit" class="btn-primary btn-sm" data-form-save>Guardar cambios</button></div></form>';
    ERP.modal({title: "Editar cobro " + p.number, bodyHTML: bodyHTML, size: "md", onMount: (panel, close) => {
      const form = panel.querySelector("#finEditPaymentForm"), btn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); formErr(panel, null);
        const fd = new FormData(form);
        let cents;
        try { cents = centsFromInput(String(fd.get("amount") || "").trim(), "Monto"); }
        catch (err) { formErr(panel, err.message); return; }
        const body = {payment_date: String(fd.get("payment_date") || ""), payment_method_id: String(fd.get("payment_method_id") || ""),
          account_id: String(fd.get("account_id") || ""), amount_cents: cents, reference: String(fd.get("reference") || ""),
          notes: String(fd.get("notes") || "")};
        ERP.setBtnLoading(btn, true, "Guardando…");
        try {
          await api("/erp/api/sales/payments/" + p.id, {method: "PATCH", body: body});
          ERP.setBtnLoading(btn, false); close(true); toast("Borrador actualizado."); refreshCurrentTab();
        } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
      });
    }});
  }
  async function openPostPaymentModal(p) {
    if (!requirePerm("sales.payments.post")) return;
    let receivables = [];
    if (hasPerm("sales.finance.view")) {
      try {
        const r = await api("/erp/api/sales/finance/receivables?contact_id=" + encodeURIComponent(p.contact_id) + "&status=open&limit=200", {quiet: true});
        receivables = r.receivables || [];
      } catch (e) { receivables = []; }
    }
    const bodyHTML = '<form id="finPostForm" class="fin-form" novalidate>'
      + '<p class="hint">Contabilizar <strong>' + esc(p.number) + "</strong> por " + esc(money(p.amount_cents)) + " de " + esc(p.contact_name || "Cliente") + ".</p>"
      + (receivables.length ? '<div class="fin-form-grid"><label class="fin-form-wide">Aplicar a factura (opcional)<select name="invoice_id" id="finPostInvoice"><option value="">Sin aplicar: queda como anticipo</option>'
        + receivables.map((inv) => '<option value="' + esc(inv.id) + '" data-balance="' + esc(String(inv.balance_due_cents || 0)) + '">' + esc(inv.number) + " · saldo " + esc(money(inv.balance_due_cents || 0)) + " · vence " + esc(dmyDate(inv.due_date)) + "</option>").join("")
        + '</select></label><label id="finPostAmountField">Importe a aplicar<input name="apply_amount" inputmode="decimal" value="' + esc((Math.min(p.amount_cents, receivables[0].balance_due_cents || 0) / 100).toFixed(2)) + '"></label></div>'
        + '<p class="hint" id="finPostHint">Puede aplicar una parte ahora y el resto quedará como anticipo. No se permite sobrepago.</p>'
        : '<p class="hint">No hay facturas pendientes de este cliente o no tienes acceso a cartera. El cobro quedará como anticipo disponible.</p>')
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="submit" class="btn-primary btn-sm" data-form-save>Contabilizar cobro</button></div></form>';
    ERP.modal({title: "Contabilizar cobro " + p.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
      const form = panel.querySelector("#finPostForm"), btn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      const invSel = panel.querySelector("#finPostInvoice");
      const amtField = panel.querySelector("#finPostAmountField");
      const amtInput = amtField ? amtField.querySelector("input") : null;
      function syncAmount() {
        if (!invSel || !amtInput) return;
        const opt = invSel.selectedOptions[0];
        if (!invSel.value || !opt) { amtField.classList.add("hidden"); return; }
        amtField.classList.remove("hidden");
        const bal = Number(opt.getAttribute("data-balance") || 0);
        amtInput.value = (Math.min(p.amount_cents, bal) / 100).toFixed(2);
        const hint = panel.querySelector("#finPostHint");
        if (hint) hint.textContent = "Saldo de la factura: " + money(bal) + ". Importe disponible del cobro: " + money(p.amount_cents) + ".";
      }
      if (invSel) { invSel.addEventListener("change", syncAmount); syncAmount(); }
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); formErr(panel, null);
        const invId = invSel ? invSel.value : "";
        const allocations = [];
        if (invId) {
          let cents;
          try { cents = centsFromInput(String(amtInput.value || "").trim(), "Importe a aplicar"); }
          catch (err) { formErr(panel, err.message); return; }
          const opt = invSel.selectedOptions[0];
          const bal = Number(opt ? opt.getAttribute("data-balance") : 0);
          if (cents > p.amount_cents) { formErr(panel, "El importe a aplicar excede el valor del cobro."); return; }
          if (cents > bal) { formErr(panel, "El importe a aplicar excede el saldo de la factura. No se permite sobrepago."); return; }
          allocations.push({invoice_id: invId, amount_cents: cents});
        }
        ERP.setBtnLoading(btn, true, "Contabilizando…");
        try {
          const r = await api("/erp/api/sales/payments/" + p.id + "/post", {method: "POST", body: {
            idempotency_key: idemKey("post"), allocations: allocations}});
          ERP.setBtnLoading(btn, false); close(true); toast("Cobro contabilizado.");
          refreshCurrentTab();
          if (r.payment) setTimeout(() => openPaymentDetail(r.payment.id, r.payment), 80);
        } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
      });
    }});
  }
  function openVoidPaymentModal(p) {
    if (!requirePerm("sales.payments.void")) return;
    const bodyHTML = '<form id="finVoidPayForm" class="fin-form" novalidate>'
      + '<p class="hint">Anular el cobro contabilizado <strong>' + esc(p.number) + "</strong> por " + esc(money(p.amount_cents)) + ". Se revertirán sus aplicaciones y su movimiento de caja/banco, conservando auditoría.</p>"
      + '<label>Motivo de anulación <span class="fin-req">*</span><textarea name="reason" rows="3" maxlength="300" required></textarea></label>'
      + '<p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="submit" class="btn-danger btn-sm" data-form-save>Anular cobro</button></div></form>';
    ERP.modal({title: "Anular cobro " + p.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
      const form = panel.querySelector("#finVoidPayForm"), btn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); formErr(panel, null);
        const reason = String(new FormData(form).get("reason") || "").trim();
        if (!reason) { formErr(panel, "El motivo de anulación es obligatorio."); return; }
        ERP.setBtnLoading(btn, true, "Anulando…");
        try {
          await api("/erp/api/sales/payments/" + p.id + "/void", {method: "POST", body: {reason: reason}});
          ERP.setBtnLoading(btn, false); close(true); toast("Cobro anulado y revertido."); refreshCurrentTab();
        } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
      });
    }});
  }
  function renderPaymentDetail(p) {
    const actions = [];
    if (p.status === "draft") {
      if (hasPerm("sales.payments.manage")) actions.push('<button type="button" class="btn-primary btn-sm" data-pay-action="edit">Editar borrador</button>');
      if (hasPerm("sales.payments.post")) actions.push('<button type="button" class="btn-primary btn-sm" data-pay-action="post">Contabilizar cobro</button>');
      if (hasPerm("sales.payments.manage")) actions.push('<button type="button" class="btn-danger btn-sm" data-pay-action="delete">Eliminar borrador</button>');
    }
    if (p.status === "posted") {
      if (hasPerm("sales.payments.post") && (p.unapplied_cents || 0) > 0) actions.push('<button type="button" class="btn-primary btn-sm" data-pay-action="apply">Aplicar a factura</button>');
      if (hasPerm("sales.payments.void")) actions.push('<button type="button" class="btn-danger btn-sm" data-pay-action="void">Anular cobro</button>');
    }
    const allocRows = (p.allocations || []).map((a) => '<div class="fin-alloc-line"><span>Factura <strong>' + esc(a.invoice_number || a.invoice_id)
      + "</strong> · " + esc(dmyDate(a.created_at)) + (a.voided_at ? " · Anulada " + esc(dmyDate(a.voided_at)) : "")
      + "</span><strong>" + esc(money(a.amount_cents)) + "</strong></div>").join("");
    const fx = p.financial_transaction ? '<div class="fin-section-box"><strong>Movimiento financiero</strong><div class="fin-item-sub">'
      + esc(p.financial_transaction.direction === "in" ? "Ingreso" : "Egreso") + " · " + esc(money(p.financial_transaction.amount_cents))
      + " · " + esc(p.financial_transaction.account_name || "Cuenta") + " · " + esc(statusLabel(p.financial_transaction.status))
      + (p.financial_transaction.voided_at ? " · Reversado " + esc(dmyDate(p.financial_transaction.voided_at)) : "") + "</div></div>" : "";
    return '<div class="fin-detail"><div class="fin-detail-head"><div><strong>' + esc(p.number) + "</strong> · " + esc(p.contact_name || "Cliente")
      + '<div class="fin-item-sub">' + esc(dmyDate(p.payment_date)) + " · " + esc(p.payment_method_name || "Método") + (p.account_name ? " · " + esc(p.account_name) : "") + "</div></div>"
      + '<div class="fin-detail-actions">' + actions.join("") + "</div></div>"
      + '<div class="fin-status-grid"><div class="fin-status-box" data-fin-status="cobro"><strong>Estado del cobro</strong>' + paymentStatusBadge(p) + "</div>"
      + '<div class="fin-status-box" data-fin-status="aplicaciones"><strong>Aplicaciones</strong><span class="badge info">' + esc(money(p.allocated_cents || 0)) + " aplicado</span></div>"
      + '<div class="fin-status-box" data-fin-status="anticipo"><strong>Sin aplicar / anticipo</strong><span class="badge ' + ((p.unapplied_cents || 0) > 0 ? "info" : "") + '">' + esc(money(p.unapplied_cents || 0)) + "</span></div></div>"
      + '<dl class="fin-kv"><div><dt>Importe</dt><dd>' + esc(money(p.amount_cents)) + "</dd></div>"
      + "<div><dt>Referencia</dt><dd>" + esc(p.reference || "—") + "</dd></div>"
      + "<div><dt>Notas</dt><dd>" + esc(p.notes || "—") + "</dd></div>"
      + "<div><dt>Registrado</dt><dd>" + esc(dmyDate(p.created_at)) + "</dd></div></dl>"
      + (p.status === "voided" ? '<div class="fin-note">Anulado ' + esc(dmyDate(p.voided_at)) + (p.void_reason ? " · Motivo: " + esc(p.void_reason) : "") + "</div>" : "")
      + '<div class="fin-section-box"><strong>Aplicaciones a facturas</strong>' + (allocRows || '<p class="hint">Sin aplicaciones registradas.</p>') + "</div>"
      + fx + "</div>";
  }
  async function openPaymentDetail(id, cached) {
    let p = cached && cached.allocations ? cached : null;
    if (!p) {
      try { const r = await api("/erp/api/sales/payments/" + encodeURIComponent(id), {quiet: true}); p = r.payment; }
      catch (e) { safeErr(e); return; }
    }
    if (!p) { toast("Cobro no encontrado.", true); return; }
    ERP.modal({title: "Cobro " + p.number, bodyHTML: renderPaymentDetail(p), size: "md", onMount: (panel, close) => {
      panel.querySelectorAll("[data-pay-action]").forEach((b) => b.addEventListener("click", () => {
        const act = b.getAttribute("data-pay-action");
        if (act === "edit") { close(null); setTimeout(() => openEditPaymentModal(p), 20); }
        else if (act === "post") { close(null); setTimeout(() => openPostPaymentModal(p), 20); }
        else if (act === "delete") { close(null); setTimeout(() => confirmDeletePayment(p), 20); }
        else if (act === "apply") { close(null); setTimeout(() => openApplyModal(p.id), 20); }
        else if (act === "void") { close(null); setTimeout(() => openVoidPaymentModal(p), 20); }
      }));
    }});
  }

  /* ================= APLICACIONES / ANTICIPOS ================= */
  async function openApplyModal(paymentId) {
    if (!requirePerm("sales.payments.post")) return;
    let payment = null;
    if (paymentId) {
      try { const r = await api("/erp/api/sales/payments/" + encodeURIComponent(paymentId), {quiet: true}); payment = r.payment; }
      catch (e) { safeErr(e); return; }
    }
    let advances = [];
    if (!payment) {
      try {
        const r = await api("/erp/api/sales/finance/advances?limit=100", {quiet: true});
        advances = r.advances || [];
      } catch (e) { safeErr(e); return; }
      if (!advances.length) { toast("No hay cobros contabilizados con saldo disponible para aplicar.", true); return; }
      payment = advances[0];
    }
    async function openForm(pay) {
      let receivables = [];
      try {
        const r = await api("/erp/api/sales/finance/receivables?contact_id=" + encodeURIComponent(pay.contact_id) + "&status=open&limit=200", {quiet: true});
        receivables = r.receivables || [];
      } catch (e) { safeErr(e); return; }
      const available = pay.unapplied_cents != null ? pay.unapplied_cents : Math.max(0, pay.amount_cents - (pay.allocated_cents || 0));
      const bodyHTML = '<form id="finApplyForm" class="fin-form" novalidate>'
        + (advances.length ? '<div class="fin-form-grid"><label class="fin-form-wide">Cobro contabilizado<select name="payment_id" id="finApplyPayment">'
          + advances.map((a) => '<option value="' + esc(a.id) + '"' + (a.id === pay.id ? " selected" : "") + ">" + esc(a.number) + " · " + esc(a.contact_name || "Cliente") + " · disponible " + esc(money(a.unapplied_cents || 0)) + "</option>").join("")
          + "</select></label></div>" : '<div class="fin-client-context"><strong>' + esc(pay.number) + " · " + esc(pay.contact_name || "Cliente") + "</strong><div class=\"fin-item-sub\">Disponible sin aplicar: " + esc(money(available)) + "</div></div>")
        + (receivables.length
          ? '<div class="fin-form-grid"><label class="fin-form-wide">Factura por cobrar<select name="invoice_id" id="finApplyInvoice">'
            + receivables.map((inv) => '<option value="' + esc(inv.id) + '" data-balance="' + esc(String(inv.balance_due_cents || 0)) + '">' + esc(inv.number) + " · " + esc(inv.contact_name || "Cliente") + " · saldo " + esc(money(inv.balance_due_cents || 0)) + (inv.financial_status === "overdue" ? " · VENCIDA" : "") + "</option>").join("")
            + '</select></label><label>Importe a aplicar<input name="amount" id="finApplyAmount" inputmode="decimal" value="' + esc((Math.min(available, receivables[0].balance_due_cents || 0) / 100).toFixed(2)) + '"></label></div>'
            + '<p class="hint" id="finApplyHint"></p>'
          : '<p class="fin-note">Este cliente no tiene facturas emitidas con saldo pendiente.</p>')
        + '<p class="form-err hidden" data-form-err role="alert"></p>'
        + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
        + '<button type="submit" class="btn-primary btn-sm" data-form-save' + (receivables.length ? "" : " disabled") + '>Aplicar cobro</button></div></form>';
      ERP.modal({title: "Aplicar cobro a factura", bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
        const form = panel.querySelector("#finApplyForm"), btn = panel.querySelector("[data-form-save]");
        panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
        const paySel = panel.querySelector("#finApplyPayment"), invSel = panel.querySelector("#finApplyInvoice");
        const amtInput = panel.querySelector("#finApplyAmount"), hint = panel.querySelector("#finApplyHint");
        function refreshHint() {
          if (!invSel || !amtInput || !hint) return;
          const bal = Number(invSel.selectedOptions[0] ? invSel.selectedOptions[0].getAttribute("data-balance") : 0);
          hint.textContent = "Disponible del cobro: " + money(available) + ". Saldo de la factura: " + money(bal) + ". No se permite sobrepago.";
        }
        if (invSel) {
          invSel.addEventListener("change", () => {
            const bal = Number(invSel.selectedOptions[0] ? invSel.selectedOptions[0].getAttribute("data-balance") : 0);
            if (amtInput) amtInput.value = (Math.min(available, bal) / 100).toFixed(2);
            refreshHint();
          });
          refreshHint();
        }
        if (paySel) paySel.addEventListener("change", () => {
          const p2 = advances.find((x) => x.id === paySel.value);
          close(null);
          if (p2) setTimeout(() => openForm(p2), 20);
        });
        if (!btn) return;
        form.addEventListener("submit", async (e) => {
          e.preventDefault(); formErr(panel, null);
          if (!invSel || !invSel.value) { formErr(panel, "Selecciona una factura."); return; }
          let cents;
          try { cents = centsFromInput(String(amtInput.value || "").trim(), "Importe a aplicar"); }
          catch (err) { formErr(panel, err.message); return; }
          const bal = Number(invSel.selectedOptions[0].getAttribute("data-balance") || 0);
          if (cents > available) { formErr(panel, "El importe excede el saldo disponible del cobro."); return; }
          if (cents > bal) { formErr(panel, "El importe excede el saldo pendiente de la factura. No se permite sobrepago."); return; }
          ERP.setBtnLoading(btn, true, "Aplicando…");
          try {
            await api("/erp/api/sales/payment-allocations", {method: "POST", body: {
              payment_id: pay.id, invoice_id: invSel.value, amount_cents: cents}});
            ERP.setBtnLoading(btn, false); close(true); toast("Cobro aplicado a la factura.");
            refreshCurrentTab();
          } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
        });
      }});
    }
    await openForm(payment);
  }
  async function loadAdvances() {
    showBanner("advancesBanner", null);
    const box = qs("#advancesList"); if (!box) return;
    if (!box._loaded) box.innerHTML = skeletonHtml(2);
    const params = new URLSearchParams({limit: String(PAGE), offset: String((pages.anticipos - 1) * PAGE)});
    const q = (qs("#advancesSearch").value || "").trim(); if (q) params.set("q", q);
    let r;
    try { r = await api("/erp/api/sales/finance/advances?" + params.toString(), {quiet: true}); }
    catch (e) { box._loaded = true; box.innerHTML = ""; showBanner("advancesBanner", e, retryBanner("advancesBanner", loadAdvances)); return; }
    box._loaded = true;
    const totalBox = qs("#advancesTotal");
    if (totalBox) totalBox.innerHTML = "<span>Anticipos disponibles</span><span>" + esc(money(r.total_available_cents || 0)) + "</span>";
    const list = r.advances || [];
    listMaps.payments = listMaps.payments || {};
    list.forEach((x) => { listMaps.payments[x.id] = x; });
    if (!list.length) box.innerHTML = emptyHtml("No hay anticipos disponibles.", "Los cobros contabilizados sin aplicar a facturas aparecerán aquí.");
    else {
      box.innerHTML = list.map((p) => '<div class="fin-item"><button type="button" class="fin-item-main" data-adv-open="' + esc(p.id) + '" aria-label="Ver anticipo ' + esc(p.number) + '">'
        + '<span class="fin-avatar" aria-hidden="true">' + esc(venInitials(p.contact_name || p.number)) + "</span>"
        + '<span class="fin-item-body"><span class="fin-item-title">' + esc(p.number) + " · " + esc(p.contact_name || "Cliente") + "</span>"
        + '<span class="fin-item-meta"><span>' + esc(dmyDate(p.payment_date)) + "</span><span aria-hidden=\"true\">·</span><span>" + esc(p.payment_method_name || "") + "</span></span>"
        + '<span class="fin-item-sub">Cobro original ' + esc(money(p.amount_cents)) + " · Aplicado " + esc(money(p.allocated_cents || 0)) + "</span></span></button>"
        + '<span class="fin-item-side"><span class="fin-amount in">' + esc(money(p.unapplied_cents || 0)) + '</span><span class="badge info">Disponible</span></span>'
        + (hasPerm("sales.payments.post") ? '<button type="button" class="fin-menu-btn" data-adv-apply="' + esc(p.id) + '" aria-label="Aplicar anticipo ' + esc(p.number) + '" title="Aplicar">' + icon("check") + "</button>" : "")
        + "</div>").join("");
      box.querySelectorAll("[data-adv-open]").forEach((b) => b.addEventListener("click", () => openPaymentDetail(b.getAttribute("data-adv-open"))));
      box.querySelectorAll("[data-adv-apply]").forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); openApplyModal(b.getAttribute("data-adv-apply")); }));
    }
    if (pagers.anticipos) pagers.anticipos.set(pages.anticipos, (r.pagination || {}).total || 0, PAGE);
  }
  async function loadAllocations() {
    showBanner("allocationsBanner", null);
    const box = qs("#allocationsList"); if (!box) return;
    box.innerHTML = skeletonHtml(3);
    let r;
    try { r = await api("/erp/api/sales/payment-allocations", {quiet: true}); }
    catch (e) { box.innerHTML = ""; showBanner("allocationsBanner", e, retryBanner("allocationsBanner", loadAllocations)); return; }
    const list = r.allocations || [];
    if (!list.length) box.innerHTML = emptyHtml("Aún no hay aplicaciones de cobros.", "Aplica un cobro contabilizado a una factura emitida del mismo cliente.");
    else {
      box.innerHTML = list.map((a) => '<div class="fin-item"><button type="button" class="fin-item-main" data-alloc-pay="' + esc(a.payment_id) + '" aria-label="Ver cobro ' + esc(a.payment_number) + '">'
        + '<span class="fin-avatar" aria-hidden="true">' + esc(venInitials(a.payment_number)) + "</span>"
        + '<span class="fin-item-body"><span class="fin-item-title">Cobro ' + esc(a.payment_number) + " → Factura " + esc(a.invoice_number) + "</span>"
        + '<span class="fin-item-meta"><span>Aplicado ' + esc(dmyDate(a.created_at)) + "</span>"
        + (a.voided_at ? '<span aria-hidden="true">·</span><span>Revertido ' + esc(dmyDate(a.voided_at)) + "</span>" : "") + "</span></span></button>"
        + '<span class="fin-item-side"><span class="fin-amount ' + (a.voided_at ? "" : "in") + '">' + esc(money(a.amount_cents)) + '</span><span class="badge ' + (a.voided_at ? "" : "ok") + '">' + (a.voided_at ? "Revertido" : "Aplicado") + "</span></span></div>").join("");
      box.querySelectorAll("[data-alloc-pay]").forEach((b) => b.addEventListener("click", () => openPaymentDetail(b.getAttribute("data-alloc-pay"))));
    }
  }

  /* ================= CARTERA ================= */
  function receivableItemHtml(x) {
    const meta = [dmyDate(x.issue_date), x.due_date ? "Vence " + dmyDate(x.due_date) : "Sin vencimiento", x.fiscal_document_number ? (x.fiscal_document_type || "Comprobante") + " " + x.fiscal_document_number : ""].filter(Boolean);
    return '<div class="fin-item" data-rec-id="' + esc(x.id) + '"><button type="button" class="fin-item-main" data-rec-open="' + esc(x.id) + '" aria-label="Ver factura ' + esc(x.number) + '">'
      + '<span class="fin-avatar" aria-hidden="true">' + esc(venInitials(x.contact_name || x.number)) + "</span>"
      + '<span class="fin-item-body"><span class="fin-item-title">' + esc(x.number) + " · " + esc(x.contact_name || "Cliente") + "</span>"
      + '<span class="fin-item-meta">' + meta.map((m) => "<span>" + esc(m) + "</span>").join('<span aria-hidden="true">·</span>') + "</span>"
      + '<span class="fin-item-sub">Total ' + esc(money(x.grand_total_cents)) + " · Pagado " + esc(money(x.paid_total_cents || 0)) + (x.credited_total_cents ? " · Acreditado " + esc(money(x.credited_total_cents)) : "") + "</span></span></button>"
      + '<span class="fin-item-side"><span class="fin-amount ' + (x.financial_status === "overdue" ? "out" : "") + '">' + esc(money(x.balance_due_cents || 0)) + "</span>"
      + '<span class="badge ' + statusClass(x.financial_status) + '">' + esc(statusLabel(x.financial_status)) + "</span></span>"
      + (hasPerm("sales.payments.manage") && (x.balance_due_cents || 0) > 0 ? '<button type="button" class="fin-menu-btn" data-rec-pay="' + esc(x.id) + '" aria-label="Cobrar factura ' + esc(x.number) + '" title="Registrar cobro">' + icon("banknote") + "</button>" : "")
      + "</div>";
  }
  async function loadReceivables() {
    showBanner("receivablesBanner", null);
    const box = qs("#receivablesList"); if (!box) return;
    if (!box._loaded) box.innerHTML = skeletonHtml(3);
    const params = new URLSearchParams({limit: String(PAGE), offset: String((pages.cartera - 1) * PAGE)});
    const q = (qs("#receivablesSearch").value || "").trim();
    const st = qs("#receivablesStatusFilter").value;
    if (q) params.set("q", q); if (st) params.set("status", st);
    let r;
    try { r = await api("/erp/api/sales/finance/receivables?" + params.toString(), {quiet: true}); }
    catch (e) { box._loaded = true; box.innerHTML = ""; showBanner("receivablesBanner", e, retryBanner("receivablesBanner", loadReceivables)); return; }
    box._loaded = true;
    const totalBox = qs("#receivablesTotal");
    if (totalBox) totalBox.innerHTML = "<span>Total por cobrar (filtro actual)</span><span>" + esc(money(r.total_balance_cents || 0)) + " " + esc(r.currency || "") + "</span>";
    const list = r.receivables || [];
    listMaps.receivables = {};
    list.forEach((x) => { listMaps.receivables[x.id] = x; });
    if (!list.length) box.innerHTML = emptyHtml(q || st ? "Sin facturas con esos filtros." : "No hay cuentas por cobrar registradas.", "Las facturas emitidas con saldo pendiente aparecen aquí.");
    else {
      box.innerHTML = list.map(receivableItemHtml).join("");
      box.querySelectorAll("[data-rec-open]").forEach((b) => b.addEventListener("click", () => openReceivableDetail(listMaps.receivables[b.getAttribute("data-rec-open")])));
      box.querySelectorAll("[data-rec-pay]").forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); openPaymentModal({invoiceId: b.getAttribute("data-rec-pay")}); }));
    }
    if (pagers.cartera) pagers.cartera.set(pages.cartera, (r.pagination || {}).total || 0, PAGE);
  }
  function openReceivableDetail(inv) {
    if (!inv) return;
    const bodyHTML = '<div class="fin-detail"><div class="fin-detail-head"><div><strong>Factura ' + esc(inv.number) + "</strong> · " + esc(inv.contact_name || "Cliente")
      + '<div class="fin-item-sub">Emitida ' + esc(dmyDate(inv.issue_date)) + (inv.due_date ? " · Vence " + esc(dmyDate(inv.due_date)) : "") + "</div></div>"
      + '<div class="fin-detail-actions">'
      + (hasPerm("sales.payments.manage") && (inv.balance_due_cents || 0) > 0 ? '<button type="button" class="btn-primary btn-sm" data-rec-action="pay">Registrar cobro</button>' : "")
      + '<button type="button" class="btn-ghost btn-sm" data-rec-action="facturacion">Ver en Facturación</button></div></div>'
      + '<div class="fin-status-grid"><div class="fin-status-box"><strong>Estado financiero</strong><span class="badge ' + statusClass(inv.financial_status) + '">' + esc(statusLabel(inv.financial_status)) + "</span></div>"
      + '<div class="fin-status-box"><strong>Total factura</strong>' + esc(money(inv.grand_total_cents)) + "</div>"
      + '<div class="fin-status-box"><strong>Saldo pendiente</strong>' + esc(money(inv.balance_due_cents || 0)) + "</div></div>"
      + '<div class="fin-note">El estado financiero se consulta desde Finanzas con base en aplicaciones de cobros y notas de crédito emitidas; no se calcula con campos editables de Facturación.</div></div>';
    ERP.modal({title: "Cartera · " + inv.number, bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
      panel.querySelectorAll("[data-rec-action]").forEach((b) => b.addEventListener("click", () => {
        const act = b.getAttribute("data-rec-action");
        if (act === "pay") { close(null); setTimeout(() => openPaymentModal({invoiceId: inv.id}), 20); }
        else if (act === "facturacion") { go("/erp/modules/facturacion/?vista=facturas&q=" + encodeURIComponent(inv.number || "")); }
      }));
    }});
  }

  /* ================= CAJA Y BANCOS ================= */
  async function loadAccounts() {
    showBanner("accountsBanner", null);
    const box = qs("#accountsList"); if (!box) return;
    box.innerHTML = skeletonHtml(2);
    let r;
    try { r = await api("/erp/api/sales/finance/accounts", {quiet: true}); }
    catch (e) { box.innerHTML = ""; showBanner("accountsBanner", e, retryBanner("accountsBanner", loadAccounts)); return; }
    const list = r.accounts || [];
    lookups.accounts = list;
    if (!list.length) box.innerHTML = emptyHtml("No hay cuentas de caja o banco configuradas.", "");
    else {
      const total = list.reduce((a, x) => a + (x.balance_cents || 0), 0);
      box.innerHTML = '<div class="fin-accounts-total">Saldo total: ' + esc(money(total)) + " · " + esc(r.currency || "") + "</div>"
        + list.map((a) => '<div class="fin-account-card" data-account-id="' + esc(a.id) + '"><div><strong>' + esc(a.name) + "</strong>"
          + '<div class="fin-item-sub">' + (a.type === "cash" ? "Caja" : "Banco") + " · " + esc(a.currency || r.currency || "") + " · " + esc(a.id) + "</div></div>"
          + '<div style="text-align:right"><div class="fin-amount">' + esc(money(a.balance_cents || 0)) + "</div>"
          + '<div class="fin-item-sub">Ingresos ' + esc(money(a.balance_in_cents || 0)) + " · Egresos " + esc(money(a.balance_out_cents || 0)) + "</div>"
          + '<span class="badge ' + (a.active === false ? "" : "ok") + '">' + (a.active === false ? "Inactiva" : "Activa") + "</span></div></div>").join("");
    }
  }
  function openNewAccountModal() {
    if (!requirePerm("sales.finance.accounts.manage")) return;
    const bodyHTML = '<form id="finAccountForm" class="fin-form" novalidate><div class="fin-form-grid">'
      + '<label class="fin-form-wide">Nombre de la cuenta <span class="fin-req">*</span><input name="name" maxlength="120" placeholder="Ej.: Caja sucursal, Banco principal" required></label>'
      + '<label>Tipo<select name="type"><option value="cash">Caja</option><option value="bank">Banco</option></select></label>'
      + '</div><p class="form-err hidden" data-form-err role="alert"></p>'
      + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
      + '<button type="submit" class="btn-primary btn-sm" data-form-save>Crear cuenta</button></div></form>';
    ERP.modal({title: "Nueva cuenta de caja o banco", bodyHTML: bodyHTML, size: "sm", onMount: (panel, close) => {
      const form = panel.querySelector("#finAccountForm"), btn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault(); formErr(panel, null);
        const fd = new FormData(form);
        const name = String(fd.get("name") || "").trim();
        if (!name) { formErr(panel, "El nombre es obligatorio."); return; }
        ERP.setBtnLoading(btn, true, "Creando…");
        try {
          await api("/erp/api/sales/finance/accounts", {method: "POST", body: {name: name, type: String(fd.get("type") || "cash")}});
          ERP.setBtnLoading(btn, false); close(true); toast("Cuenta financiera creada."); lookups.loaded = false; loadAccounts();
        } catch (err) { ERP.setBtnLoading(btn, false); formErr(panel, err && err.message ? err.message : String(err)); }
      });
    }});
  }

  /* ================= MOVIMIENTOS / REVERSIONES ================= */
  async function loadMovements() {
    showBanner("movementsBanner", null);
    const box = qs("#movementsList"); if (!box) return;
    if (!box._loaded) box.innerHTML = skeletonHtml(3);
    const params = new URLSearchParams({limit: String(PAGE), offset: String((pages.movimientos - 1) * PAGE)});
    const q = (qs("#movementsSearch").value || "").trim();
    const st = qs("#movementsStatusFilter").value || "";
    if (q) params.set("q", q); if (st) params.set("status", st);
    let r;
    try { r = await api("/erp/api/sales/finance/transactions?" + params.toString(), {quiet: true}); }
    catch (e) { box._loaded = true; box.innerHTML = ""; showBanner("movementsBanner", e, retryBanner("movementsBanner", loadMovements)); return; }
    box._loaded = true;
    const list = r.transactions || [];
    if (!list.length) box.innerHTML = emptyHtml(q || st ? "Sin movimientos con esos filtros." : "Aún no hay movimientos financieros.", "Los cobros contabilizados generan movimientos en caja y bancos.");
    else box.innerHTML = list.map((t) => '<div class="fin-item"><div class="fin-item-main static">'
      + '<span class="fin-avatar" aria-hidden="true">' + (t.direction === "in" ? "↓" : "↑") + "</span>"
      + '<div class="fin-item-body"><div class="fin-item-title">' + (t.direction === "in" ? "Ingreso" : "Egreso") + " · " + esc(t.reference || t.source_id) + "</div>"
      + '<div class="fin-item-meta"><span>' + esc(dmyDate(t.transaction_date)) + '</span><span aria-hidden="true">·</span><span>' + esc(t.account_name || "Cuenta") + '</span><span aria-hidden="true">·</span><span>' + esc(t.payment_method_name || "") + "</span>"
      + (t.contact_name ? '<span aria-hidden="true">·</span><span>' + esc(t.contact_name) + "</span>" : "") + "</div>"
      + '<div class="fin-item-sub">' + esc(t.source_type === "sales_payment" ? "Cobro " + t.source_id : t.source_type) + " · " + esc(statusLabel(t.status)) + "</div></div>"
      + '<div class="fin-item-side"><div class="fin-amount ' + (t.direction === "in" ? "in" : "out") + '">' + (t.direction === "in" ? "+" : "−") + esc(money(t.amount_cents)) + "</div>"
      + '<span class="badge ' + statusClass(t.status) + '">' + esc(statusLabel(t.status)) + "</span></div></div></div>").join("");
    if (pagers.movimientos) pagers.movimientos.set(pages.movimientos, (r.pagination || {}).total || 0, PAGE);
  }
  async function loadReversals() {
    showBanner("reversalsBanner", null);
    const revBox = qs("#reversalsList"), payBox = qs("#reversibleList");
    if (!revBox || !payBox) return;
    revBox.innerHTML = skeletonHtml(2); payBox.innerHTML = skeletonHtml(2);
    let r;
    try { r = await api("/erp/api/sales/finance/reversals", {quiet: true}); }
    catch (e) { revBox.innerHTML = ""; payBox.innerHTML = ""; showBanner("reversalsBanner", e, retryBanner("reversalsBanner", loadReversals)); return; }
    const revs = r.reversals || [], pays = r.reversible_payments || [];
    if (!pays.length) payBox.innerHTML = emptyHtml("No hay cobros contabilizados disponibles para anular.", "");
    else {
      payBox.innerHTML = pays.map((p) => '<div class="fin-item"><button type="button" class="fin-item-main" data-rev-pay-open="' + esc(p.id) + '">'
        + '<span class="fin-avatar" aria-hidden="true">' + esc(venInitials(p.contact_name || p.number)) + "</span>"
        + '<span class="fin-item-body"><span class="fin-item-title">' + esc(p.number) + " · " + esc(p.contact_name || "Cliente") + "</span>"
        + '<span class="fin-item-meta"><span>' + esc(dmyDate(p.payment_date)) + '</span><span aria-hidden="true">·</span><span>' + esc(p.payment_method_name || "") + "</span></span></span></button>"
        + '<span class="fin-item-side"><span class="fin-amount in">' + esc(money(p.amount_cents)) + "</span>"
        + (hasPerm("sales.payments.void") ? '<button type="button" class="btn-danger btn-sm" data-rev-void="' + esc(p.id) + '">Anular</button>' : "") + "</span></div>").join("");
      payBox.querySelectorAll("[data-rev-pay-open]").forEach((b) => b.addEventListener("click", () => openPaymentDetail(b.getAttribute("data-rev-pay-open"))));
      payBox.querySelectorAll("[data-rev-void]").forEach((b) => b.addEventListener("click", (e) => {
        e.stopPropagation();
        const p = pays.find((x) => x.id === b.getAttribute("data-rev-void"));
        if (p) openVoidPaymentModal(p);
      }));
    }
    if (!revs.length) revBox.innerHTML = emptyHtml("Aún no hay reversiones registradas.", "Las anulaciones de cobros contabilizados quedan auditadas aquí.");
    else {
      revBox.innerHTML = revs.map((x) => '<div class="fin-item"><div class="fin-item-main static">'
        + '<span class="fin-avatar" aria-hidden="true">' + esc(venInitials(x.payment_number || x.source_id)) + "</span>"
        + '<div class="fin-item-body"><div class="fin-item-title">Reversión · ' + esc(x.payment_number || x.source_id) + " · " + esc(x.contact_name || "") + "</div>"
        + '<div class="fin-item-meta"><span>' + esc(dmyDate(x.voided_at)) + "</span>" + (x.void_reason ? '<span aria-hidden="true">·</span><span>Motivo: ' + esc(x.void_reason) + "</span>" : "") + "</div>"
        + '<div class="fin-item-sub">Cuenta ' + esc(x.account_name || "—") + " · Movimiento original " + esc(dmyDate(x.transaction_date)) + "</div></div>"
        + '<div class="fin-item-side"><div class="fin-amount out">−' + esc(money(x.amount_cents)) + '</div><span class="badge">Reversado</span></div></div></div>').join("");
    }
  }

  /* ================= CUENTAS POR PAGAR ================= */
  async function loadPayables() {
    showBanner("payablesBanner", null);
    const box = qs("#payablesList"), sum = qs("#payablesSummary");
    if (!box) return;
    box.innerHTML = skeletonHtml(1);
    let r;
    try { r = await api("/erp/api/sales/finance/payables", {quiet: true}); }
    catch (e) { box.innerHTML = ""; if (sum) sum.innerHTML = ""; showBanner("payablesBanner", e, retryBanner("payablesBanner", loadPayables)); return; }
    if (sum) sum.innerHTML = "<span>Total por pagar</span><span>" + esc(money(r.total_balance_cents || 0)) + " " + esc(r.currency || "") + "</span>";
    const list = r.payables || [];
    if (!list.length) box.innerHTML = emptyHtml("Cuentas por pagar: integración preparada.", r.message || "El módulo de Compras aún no existe; este espacio queda listo para conectar obligaciones por pagar sin duplicar operaciones.");
    else box.innerHTML = list.map((x) => '<div class="fin-item"><div class="fin-item-main static"><span class="fin-item-body"><span class="fin-item-title">' + esc(x.number || x.id) + "</span></span></div></div>").join("");
  }

  /* ================= TABS / INIT ================= */
  const SECONDARY = [
    {id: "movimientos", label: "Movimientos", icon: "list", desc: "Movimientos de caja y bancos"},
    {id: "reversiones", label: "Reversiones", icon: "undo", desc: "Anulaciones y reversiones auditadas"},
    {id: "aplicaciones", label: "Aplicaciones", icon: "checklist", desc: "Aplicaciones de cobros a facturas"},
    {id: "cuentas-por-pagar", label: "Cuentas por pagar", icon: "file", desc: "Punto de integración con Compras"},
    {id: "caja-bancos", label: "Caja y bancos", icon: "landmark", desc: "Cuentas, saldos y movimientos"},
    {id: "anticipos", label: "Anticipos", icon: "banknote", desc: "Cobros contabilizados sin aplicar"}
  ];
  function secondaryIds() { return SECONDARY.map((x) => x.id); }
  function loadTab(id) {
    if (id === "cobros") return loadPayments();
    if (id === "cartera") return loadReceivables();
    if (id === "anticipos") return loadAdvances();
    if (id === "caja-bancos") return loadAccounts();
    if (id === "movimientos") return loadMovements();
    if (id === "reversiones") return loadReversals();
    if (id === "aplicaciones") return loadAllocations();
    if (id === "cuentas-por-pagar") return loadPayables();
    return loadSummary();
  }
  function refreshCurrentTab() { return loadTab(currentTab || "resumen").catch(() => {}); }
  function syncMoreButton(sectionId) {
    const b = qs("#btnMoreSections"); if (!b) return;
    const active = SECONDARY.some((x) => x.id === sectionId && !["anticipos", "caja-bancos"].includes(x.id));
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
    const bodyHTML = '<div id="finMoreSectionsPanel" class="fin-more-list" role="menu" aria-label="Más secciones de Finanzas">'
      + SECONDARY.map((x) => {
        const active = currentTab === x.id;
        return '<button type="button" role="menuitem" class="fin-more-item' + (active ? " active" : "") + '" data-more-section="' + esc(x.id) + '"' + (active ? ' aria-current="page"' : "") + ">"
          + '<span class="fin-more-item-ico" aria-hidden="true">' + icon(x.icon) + "</span>"
          + '<span class="fin-more-item-main"><strong>' + esc(x.label) + '</strong><span class="fin-more-item-desc">' + esc(x.desc) + "</span></span>"
          + (active ? '<span class="badge info">Actual</span>' : "") + "</button>";
      }).join("") + "</div>";
    setMorePanelExpanded(true);
    ERP.modal({title: "Más secciones de Finanzas", bodyHTML: bodyHTML, size: "sm", onClose: () => {
      setMorePanelExpanded(false);
      if (trigger && trigger.isConnected) setTimeout(() => { try { trigger.focus({preventScroll: true}); } catch (e) {} }, 30);
    }, onMount: (panel, close) => {
      const items = Array.from(panel.querySelectorAll("[data-more-section]"));
      items.forEach((btn) => btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-more-section"); close(null);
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
    el.addEventListener("input", debounce(() => { if (pages[key] !== undefined) pages[key] = 1; loader().catch(safeErr); }, 300));
  }
  function bindSelect(id, key, loader) {
    const el = qs("#" + id); if (!el) return;
    el.addEventListener("change", () => { if (pages[key] !== undefined) pages[key] = 1; loader().catch(safeErr); });
  }
  bindSearch("paymentsSearch", "cobros", loadPayments);
  bindSelect("paymentsStatusFilter", "cobros", loadPayments);
  bindSearch("receivablesSearch", "cartera", loadReceivables);
  bindSelect("receivablesStatusFilter", "cartera", loadReceivables);
  bindSearch("advancesSearch", "anticipos", loadAdvances);
  bindSearch("movementsSearch", "movimientos", loadMovements);
  bindSelect("movementsStatusFilter", "movimientos", loadMovements);

  const fab = qs("#fab"); if (fab) fab.addEventListener("click", () => openPaymentModal({}));
  ["#btnNewPayment", "#btnQuickPayment"].forEach((s) => { const b = qs(s); if (b) b.addEventListener("click", () => openPaymentModal({})); });
  const quickRec = qs("#btnQuickReceivables"); if (quickRec) quickRec.addEventListener("click", () => { if (ERP.setActiveTab) ERP.setActiveTab("cartera"); });
  const quickMov = qs("#btnQuickMovements"); if (quickMov) quickMov.addEventListener("click", () => { if (ERP.setActiveTab) ERP.setActiveTab("movimientos"); });
  const btnAlloc = qs("#btnNewAllocation"); if (btnAlloc) btnAlloc.addEventListener("click", () => openApplyModal());
  const btnAcc = qs("#btnNewAccount"); if (btnAcc) btnAcc.addEventListener("click", openNewAccountModal);
  const btnMore = qs("#btnMoreSections"); if (btnMore) btnMore.addEventListener("click", () => openMorePanel("top"));

  (async function initFinanzas() {
    const usp = new URLSearchParams(location.search);
    let vista = (usp.get("vista") || "").toLowerCase();
    const accion = (usp.get("accion") || "").toLowerCase();
    const validTabs = ["resumen", "cobros", "cartera", "anticipos", "caja-bancos", "movimientos", "reversiones", "aplicaciones", "cuentas-por-pagar"];
    if (vista && !validTabs.includes(vista)) vista = "resumen";
    try { const r = await api("/erp/api/me"); me = r.user; } catch (e) { location.href = "/erp/"; return; }
    await Promise.allSettled([loadPermissions(), loadLookups()]);
    applyPermissionUI();
    if (ERP.paginator) {
      const cfg = [
        ["cobros", "#paymentsPager", loadPayments],
        ["cartera", "#receivablesPager", loadReceivables],
        ["anticipos", "#advancesPager", loadAdvances],
        ["movimientos", "#movementsPager", loadMovements]
      ];
      cfg.forEach(([key, sel, loader]) => {
        if (qs(sel)) pagers[key] = ERP.paginator(qs(sel), {page: 1, total: 0, pageSize: PAGE, onChange: (p) => { pages[key] = p; loader().catch(safeErr); }});
      });
    }
    const qInit = (usp.get("q") || "").trim();
    if (qInit) {
      const target = vista === "cobros" ? "#paymentsSearch" : vista === "cartera" ? "#receivablesSearch" : vista === "anticipos" ? "#advancesSearch" : vista === "movimientos" ? "#movementsSearch" : "";
      const inp = qs(target); if (inp) inp.value = qInit;
    }
    ERP.initModuleTabs({
      tabs: [
        {id: "resumen", label: "Resumen", icon: "landmark"},
        {id: "cobros", label: "Cobros", icon: "banknote"},
        {id: "cartera", label: "Cartera", icon: "list"},
        {id: "mas", label: "Más", icon: "moreVertical", ariaHaspopup: "dialog", go: () => openMorePanel("bottom")},
        {id: "anticipos", label: "Anticipos", icon: "banknote", hidden: true, parent: "mas"},
        {id: "caja-bancos", label: "Caja y bancos", icon: "landmark", hidden: true, parent: "mas"},
        {id: "movimientos", label: "Movimientos", icon: "list", hidden: true, parent: "mas"},
        {id: "reversiones", label: "Reversiones", icon: "undo", hidden: true, parent: "mas"},
        {id: "aplicaciones", label: "Aplicaciones", icon: "checklist", hidden: true, parent: "mas"},
        {id: "cuentas-por-pagar", label: "Cuentas por pagar", icon: "file", hidden: true, parent: "mas"}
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
    if (accion === "cobro") {
      setTimeout(() => {
        let amountCents = null;
        const rawAmount = usp.get("amount");
        if (rawAmount) { try { amountCents = centsFromInput(rawAmount, "Monto"); } catch (e) { amountCents = null; } }
        openPaymentModal({invoiceId: usp.get("invoice_id") || "", contactId: usp.get("contact_id") || "", amountCents: amountCents}).catch(safeErr);
      }, 320);
    }
  })();
})();
