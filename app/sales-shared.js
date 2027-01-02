/* Shared UI helpers for Ventas / Facturacion / Finanzas (Design System ERP).
   Exposes window.SalesShared; loaded before each module's script.js. */
(function () {
  "use strict";
  const SS = window.SalesShared = window.SalesShared || {};
  let _venPickerSeq = 0;
  const cache = SS.cache = {clients: [], branches: [], warehouses: [], locations: [], variants: [], methods: [], sequences: [], units: null, categories: null};
  const GRID_BASE = window.location.pathname.indexOf("/erp/") === 0 ? "/erp" : "";
  const qs = (s, r) => { const root = r || document; const el = root.querySelector(s); return el || (r ? null : document.querySelector(s)); };
  const qsa = (s, r) => Array.from((r || document).querySelectorAll(s));

const VEN_STATUS = {
  draft: "Borrador", sent: "Enviada", accepted: "Aceptada", rejected: "Rechazada",
  expired: "Vencida", converted: "Convertida", cancelled: "Cancelada",
  confirmed: "Confirmado", partially_fulfilled: "Parcialmente despachado",
  fulfilled: "Despachado", partially_invoiced: "Parcialmente facturado", invoiced: "Facturado",
  issued: "Emitida", partially_paid: "Parcialmente pagada", paid: "Pagada", voided: "Anulada",
  approved: "Aprobada", received: "Recibida", posted: "Contabilizado",
  active: "Activa", inactive: "Inactiva", exhausted: "Agotada",
  not_applicable: "No aplica", pending: "Pendiente", in_process: "En proceso",
  accepted: "Aceptada", rejected: "Rechazada", attention: "Requiere atención",
  unpaid: "Por cobrar", partially_paid: "Parcialmente cobrada", credit_balance: "Saldo a favor",
  overdue: "Vencida", partially_invoiced_quote: "Parcialmente facturada", delivery: "Entrega",
  order: "Pedido", direct: "Directo", classic: "Clásica", modern: "Moderna", minimal: "Minimal",
  cash: "Caja", bank: "Banco", in: "Entrada", out: "Salida"
};

function venErr(e) { if (e) toast(e && e.message ? e.message : String(e), true); }
function venShowBanner(id, e, onRetry) {
  const b = qs("#" + id);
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
function emptyHtml(text, hint) {
  return '<div class="empty"><p>' + esc(text) + "</p>" + (hint ? '<p class="hint">' + esc(hint) + "</p>" : "") + "</div>";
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
  if (["accepted", "converted", "fulfilled", "invoiced", "paid", "received", "posted", "active", "issued"].includes(s)) return "success";
  if (["sent", "confirmed", "partially_fulfilled", "partially_invoiced", "partially_paid", "approved", "pending", "in_process", "unpaid", "partially_paid_fin"].includes(s)) return "info";
  if (["draft", "expired", "exhausted", "attention", "overdue"].includes(s)) return "warning";
  if (["rejected", "cancelled", "voided", "inactive", "not_applicable", "cancelled"].includes(s)) return "badge-neutral";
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
    + '<div class="ven-picker-footer"><button type="button" class="ven-picker-create btn-ghost btn-sm" data-picker-create>+ ' + esc(cfg.createLabel || "Crear nuevo") + "</button></div></div>"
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


  /* ---------- Representation renderer (canonical invoice representation v1) ---------- */
  const REP_TEMPLATE_LABELS = {classic: "Clásica", modern: "Moderna", minimal: "Minimal"};
  function repHtml(rep, opts) {
    opts = opts || {};
    rep = rep || {};
    const tpl = ["classic", "modern", "minimal"].includes(rep.template) ? rep.template : "classic";
    const brand = rep.branding || {};
    const color = /^#[0-9a-fA-F]{6}$/.test(brand.color || "") ? brand.color : "#0f766e";
    const issuer = rep.issuer || {};
    const customer = rep.customer || {};
    const inv = rep.invoice || {};
    const totals = rep.totals || {};
    const fiscal = rep.fiscal || {};
    const pay = rep.payment || {};
    const lines = rep.lines || [];
    const logo = brand.show_logo !== false && (brand.logo_data_url || issuer.logo_data_url)
      ? '<img class="rep-logo" src="' + esc(brand.logo_data_url || issuer.logo_data_url) + '" alt="Logo de la empresa">' : "";
    const docTitle = rep.document_status === "draft" ? "FACTURA (BORRADOR)" : "FACTURA";
    const lineRows = lines.map((l, i) => {
      const qty = l.quantity != null ? l.quantity : "";
      const unit = l.unit ? ' <span class="rep-unit">' + esc(l.unit) + "</span>" : "";
      return '<tr><td class="rep-num rep-index-cell">' + esc(String(i + 1)) + "</td>"
        + '<td class="rep-desc-cell"><div class="rep-desc">' + esc(l.description || "—") + '</div>'
        + (l.sku ? '<div class="rep-sub">SKU ' + esc(l.sku) + "</div>" : "") + "</td>"
        + '<td class="rep-right rep-qty-cell">' + esc(String(qty)) + unit + "</td>"
        + '<td class="rep-right rep-price-cell">' + esc(money(l.unit_price_cents)) + "</td>"
        + '<td class="rep-right rep-discount-cell">' + esc(money(l.discount_amount_cents)) + "</td>"
        + '<td class="rep-right rep-tax-cell">' + esc(money(l.tax_amount_cents)) + "</td>"
        + '<td class="rep-right rep-total-cell"><strong>' + esc(money(l.line_total_cents)) + "</strong></td></tr>";
    }).join("");
    const totalsRows = [
      ["Subtotal", money(totals.subtotal_cents)],
      ["Descuentos", money(totals.discount_total_cents)],
      ...(Number(totals.global_discount_cents || 0) > 0 ? [["Descuento global", money(totals.global_discount_cents)]] : []),
      ["Base imponible", money(totals.taxable_base_cents != null ? totals.taxable_base_cents : (Number(totals.subtotal_cents || 0) - Number(totals.discount_total_cents || 0)))],
      ["Impuestos", money(totals.tax_total_cents)],
      ["TOTAL", money(totals.grand_total_cents)]
    ];
    const payRows = [];
    if (Number(pay.paid_total_cents || 0) > 0) payRows.push(["Pagado", money(pay.paid_total_cents)]);
    if (Number(pay.credited_total_cents || 0) > 0) payRows.push(["Acreditado", money(pay.credited_total_cents)]);
    if (rep.document_status === "issued") payRows.push(["Saldo pendiente", money(pay.balance_due_cents)]);
    const copy = opts.copy || {};
    return '<article class="invoice-rep rep-' + tpl + '" data-rep-schema="' + esc(rep.schema || "erp.invoice.representation.v1") + '" style="--rep-color:' + esc(color) + '" aria-label="Vista previa de factura ' + esc(inv.number || "") + '">'
      + '<header class="rep-head">'
      + '<div class="rep-issuer">' + logo + '<div><div class="rep-issuer-name">' + esc(issuer.legal_name || issuer.trade_name || "Empresa") + "</div>"
      + (issuer.trade_name && issuer.trade_name !== issuer.legal_name ? '<div class="rep-sub">' + esc(issuer.trade_name) + "</div>" : "")
      + (issuer.rnc ? '<div class="rep-sub">RNC ' + esc(issuer.rnc) + "</div>" : "")
      + (issuer.address ? '<div class="rep-sub">' + esc(issuer.address) + "</div>" : "")
      + (issuer.phone || issuer.email ? '<div class="rep-sub">' + esc([issuer.phone, issuer.email].filter(Boolean).join(" · ")) + "</div>" : "")
      + "</div></div>"
      + '<div class="rep-doc"><div class="rep-doc-title">' + docTitle + '</div>'
      + '<div class="rep-doc-number">' + esc(inv.number || "") + "</div>"
      + (fiscal.document_number ? '<div class="rep-fiscal">' + esc((fiscal.document_type || "NCF") + " " + fiscal.document_number) + "</div>" : "")
      + '<div class="rep-sub">Emisión: ' + esc(dmyDate(inv.issue_date)) + "</div>"
      + (inv.due_date ? '<div class="rep-sub">Vencimiento: ' + esc(dmyDate(inv.due_date)) + "</div>" : "")
      + (inv.commercial_reference ? '<div class="rep-sub">Ref.: ' + esc(inv.commercial_reference) + "</div>" : "")
      + '<div class="rep-status-row">' + badgeHtml(rep.document_status || "draft")
      + (rep.document_status === "issued" && fiscal.status ? badgeHtml(fiscal.status) : "") + "</div></div></header>"
      + '<section class="rep-customer"><div class="rep-label">Facturar a</div><div class="rep-customer-name">' + esc(customer.name || customer.legal_name || "Cliente") + "</div>"
      + (customer.legal_name && customer.legal_name !== customer.name ? '<div class="rep-sub">' + esc(customer.legal_name) + "</div>" : "")
      + (customer.doc_number || customer.rnc_cedula ? '<div class="rep-sub">' + esc(customer.doc_type || "Doc.") + " " + esc(customer.doc_number || customer.rnc_cedula) + "</div>" : "")
      + (customer.email || customer.phone ? '<div class="rep-sub">' + esc([customer.email, customer.phone].filter(Boolean).join(" · ")) + "</div>" : "")
      + (customer.address ? '<div class="rep-sub">' + esc(customer.address) + "</div>" : "") + "</section>"
      + '<div class="rep-table-wrap"><table class="rep-table"><colgroup><col class="rep-col-index"><col class="rep-col-desc"><col class="rep-col-qty"><col class="rep-col-price"><col class="rep-col-discount"><col class="rep-col-tax"><col class="rep-col-total"></colgroup>'
      + '<thead><tr><th class="rep-num-col">#</th><th class="rep-desc-col">Descripción</th><th class="rep-right rep-qty-col">Cant.</th><th class="rep-right rep-price-col">Precio</th><th class="rep-right rep-discount-col">Desc.</th><th class="rep-right rep-tax-col">Imp.</th><th class="rep-right rep-total-col">Total</th></tr></thead>'
      + "<tbody>" + (lineRows || '<tr><td colspan="7" class="rep-empty">Sin líneas todavía</td></tr>') + "</tbody></table></div>"
      + '<section class="rep-bottom"><div class="rep-notes">'
      + (inv.payment_terms ? '<div><strong>Condiciones:</strong> ' + esc(inv.payment_terms) + "</div>" : "")
      + (inv.notes ? '<div><strong>Notas:</strong> ' + esc(inv.notes) + "</div>" : "")
      + (brand.contact ? '<div><strong>Contacto:</strong> ' + esc(brand.contact) + "</div>" : "")
      + "</div>"
      + '<div class="rep-totals"><dl>'
      + totalsRows.map((r) => '<dt' + (r[0] === "TOTAL" ? ' class="rep-grand"' : "") + ">" + esc(r[0]) + "</dt><dd" + (r[0] === "TOTAL" ? ' class="rep-grand"' : "") + ">" + esc(r[1]) + "</dd>").join("")
      + "</dl>"
      + (payRows.length ? '<dl class="rep-payments">' + payRows.map((r) => "<dt>" + esc(r[0]) + "</dt><dd>" + esc(r[1]) + "</dd>").join("") + "</dl>" : "")
      + "</div></section>"
      + '<footer class="rep-footer">' + esc(brand.footer || "") + "</footer>"
      + (rep.immutable ? '<div class="rep-immutable-note">Representación histórica congelada al emitir.</div>' : "")
      + "</article>";
  }
  SS.repHtml = repHtml;
  SS.REP_TEMPLATE_LABELS = REP_TEMPLATE_LABELS;

  SS.qs = qs; SS.qsa = qsa; SS.GRID_BASE = GRID_BASE;
  Object.assign(SS, {
    VEN_STATUS, venErr, venShowBanner, venBannerRetry, skeletonHtml, emptyHtml, venInitials,
    dmyDate, dmyTime, money, centsFromInput, fmtDecimalCents, statusLabel, statusClass,
    badgeHtml, formErr, idemKey, optionsList, clientOptions, branchOptions,
    warehouseOptions, locationOptions, methodOptions, variantOptions, sequenceOptions,
    branchName, contactItem, variantItem, variantFromProduct, contactTypeLabel,
    productTypeLabel, contactMeta, variantMeta, variantSelectedMeta, pickerOptionHtml,
    createRemotePicker, openQuickClientModal, loadQuickProductLookups, openQuickProductModal,
    parseDecScaled, quoteLinePreview, quoteLineRecalc, quoteLineError, quoteLineClearError,
    collectQuoteLines
  });
  // ensure loadQuickProductLookups uses shared cache
  loadQuickProductLookups = async function () {
    const [ur, cr] = await Promise.all([
      api("/erp/api/products/units", {quiet: true}),
      api("/erp/api/products/categories", {quiet: true})
    ]);
    cache.units = (ur.units || []).filter((u) => u.active !== false);
    cache.categories = (cr.categories || []).filter((c) => c.active !== false);
  };
})();
