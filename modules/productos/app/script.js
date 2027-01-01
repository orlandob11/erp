/* Productos (Etapa 4): modulo principal del ERP sobre el Design System.
   Las tablas y la API viven en el nucleo (/api/products/*): este modulo solo
   presenta el catalogo. Lectura para cualquier miembro; las mutaciones son
   solo administradores (backend manda; la UI oculta controles). */
let me = null;
let currency = "RD$";
let isAdmin = false;
let prodPage = 1;
let prodTotal = 0;
const PD_LIMIT = 50;
let prodPager = null;
let prodRows = {};
let categoriesCache = [];
let unitsCache = [];
let priceListsCache = [];
let lookupsLoaded = false;
let currentTab = "productos";
let tabReady = false;
let prodOpenOnce = false;
let editingProduct = null;
let formImages = [];
let formImageOriginalIds = new Set();
let formImageOriginalPrimaryId = null;
let formImageKeySeq = 0;
const PRODUCT_IMAGE_MAX_COUNT = 10;
const PRODUCT_IMAGE_MAX_BYTES = 4 * 1024 * 1024;
const PRODUCT_IMAGE_TYPES = ["image/jpeg", "image/png", "image/webp"];

function fmtMoney(cents) {
  return currency + " " + (Number(cents || 0) / 100).toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2});
}
function parseMoneyCents(raw) {
  const s = String(raw == null ? "" : raw).replace(/,/g, "").trim();
  if (!/^\d+(\.\d{1,2})?$/.test(s)) return null;
  const parts = s.split(".");
  const cents = parseInt(parts[0], 10) * 100 + parseInt(((parts[1] || "") + "00").slice(0, 2), 10);
  return Number.isSafeInteger(cents) ? cents : null;
}
function centsToInput(cents) {
  return (Number(cents || 0) / 100).toFixed(2);
}
function prShowBanner(id, e, onRetry) {
  const b = $("#" + id);
  if (!b) return;
  if (!e) { b.classList.add("hidden"); b.innerHTML = ""; return; }
  const msg = e && e.message ? e.message : String(e || "");
  b.innerHTML = "<span>" + esc(msg) + '</span> <button type="button" class="btn-mini" data-retry>Reintentar</button>';
  b.classList.remove("hidden");
  const rb = b.querySelector("[data-retry]");
  if (rb && onRetry) rb.addEventListener("click", onRetry);
}
function prErr(e) { if (e) toast(e.message || String(e), true); }

async function fetchCategories() {
  const r = await api("/erp/api/products/categories", {quiet: true});
  categoriesCache = r.categories || [];
  fillCategoryFilter();
  return categoriesCache;
}
async function fetchUnits() {
  const r = await api("/erp/api/products/units", {quiet: true});
  unitsCache = r.units || [];
  fillConverterSelects();
  return unitsCache;
}
async function fetchPriceLists() {
  const r = await api("/erp/api/products/price-lists", {quiet: true});
  priceListsCache = r.price_lists || [];
  return priceListsCache;
}
async function ensureLookups(force) {
  if (lookupsLoaded && !force) return;
  await Promise.all([fetchCategories(), fetchUnits(), fetchPriceLists()]);
  lookupsLoaded = true;
}
function fillCategoryFilter() {
  const sel = $("#prodCategoryFilter");
  if (!sel) return;
  const cur = sel.value;
  sel.innerHTML = '<option value="">Todas las categorías</option>' +
    categoriesCache.map((c) => '<option value="' + esc(c.id) + '"' + (c.id === cur ? " selected" : "") + ">" + esc(c.name) + (c.active ? "" : " (inactiva)") + "</option>").join("");
  if (categoriesCache.some((c) => c.id === cur)) sel.value = cur;
}
function fillConverterSelects() {
  const opts = unitsCache.map((u) => '<option value="' + esc(u.id) + '">' + esc(u.name) + " (" + esc(u.code) + " · " + esc(u.dimension) + ")</option>").join("");
  const f = $("#convFrom"), t = $("#convTo");
  if (f) { const v = f.value; f.innerHTML = opts; if (v && unitsCache.some((u) => u.id === v)) f.value = v; }
  if (t) { const v = t.value; t.innerHTML = opts; if (v && unitsCache.some((u) => u.id === v)) t.value = v; }
}

/* ================= IMAGENES DE PRODUCTO ================= */
function productInitials(name) {
  const words = String(name || "").trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "?";
  return words.slice(0, 2).map((w) => Array.from(w)[0] || "").join("").toUpperCase();
}
function productAvatarHtml(p) {
  if (p.primary_image && p.primary_image.url) {
    return '<span class="avatar pr-avatar" aria-hidden="true"><img class="pr-thumb" src="' + esc(p.primary_image.url) + '" alt="" loading="lazy"></span>';
  }
  return '<span class="avatar pr-avatar" aria-hidden="true">' + esc(productInitials(p.name)) + "</span>";
}
function fileToDataUrl(file) {
  return new Promise((resolve, reject) => {
    const fr = new FileReader();
    fr.onload = () => resolve(String(fr.result || ""));
    fr.onerror = () => reject(new Error("No se pudo leer la imagen."));
    fr.readAsDataURL(file);
  });
}
async function readProductImageFiles(fileList, existingCount) {
  const files = Array.from(fileList || []);
  if (!files.length) return [];
  if (existingCount >= PRODUCT_IMAGE_MAX_COUNT) {
    throw new Error("Máximo " + PRODUCT_IMAGE_MAX_COUNT + " imágenes por producto.");
  }
  const out = [];
  for (const file of files) {
    if (!PRODUCT_IMAGE_TYPES.includes(file.type)) {
      throw new Error("Formato no soportado: " + (file.name || "archivo") + ". Usa JPG, PNG o WebP.");
    }
    if (file.size > PRODUCT_IMAGE_MAX_BYTES) {
      throw new Error("La imagen " + (file.name || "") + " supera el máximo de 4 MB.");
    }
    if (existingCount + out.length >= PRODUCT_IMAGE_MAX_COUNT) {
      throw new Error("Máximo " + PRODUCT_IMAGE_MAX_COUNT + " imágenes por producto.");
    }
    const dataUrl = await fileToDataUrl(file);
    out.push({
      key: "new_" + (++formImageKeySeq), data_url: dataUrl, url: dataUrl,
      original_name: file.name || "imagen", is_primary: false,
    });
  }
  return out;
}
function formImageKey(img) { return img.id || img.key || ""; }
function setFormImageErr(msg) {
  const el = $("#prProdImageErr");
  if (!el) return;
  if (!msg) { el.classList.add("hidden"); el.textContent = ""; }
  else { el.textContent = msg; el.classList.remove("hidden"); }
}
function renderFormImages() {
  const grid = $("#prProdImagePreviews");
  const hint = $("#prProdImageHint");
  if (!grid) return;
  if (hint) hint.textContent = formImages.length ? (formImages.length + " de " + PRODUCT_IMAGE_MAX_COUNT + " imágenes") : "Sin imágenes";
  grid.innerHTML = formImages.map((img) => {
    const k = formImageKey(img);
    return '<div class="pr-image-preview' + (img.is_primary ? " is-primary" : "") + '" data-form-image="' + esc(k) + '">'
      + '<img src="' + esc(img.url || img.data_url || "") + '" alt="' + esc(img.original_name || "Imagen del producto") + '">'
      + (img.is_primary ? '<span class="badge success pr-image-badge">Principal</span>' : "")
      + '<div class="pr-image-preview-actions">'
      + (!img.is_primary ? '<button type="button" class="btn-mini" data-form-img-primary="' + esc(k) + '">Principal</button>' : "")
      + '<button type="button" class="btn-mini danger" data-form-img-remove="' + esc(k) + '">Quitar</button>'
      + "</div></div>";
  }).join("");
  grid.querySelectorAll("[data-form-img-primary]").forEach((b) => b.addEventListener("click", () => {
    const k = b.dataset.formImgPrimary;
    formImages.forEach((img) => { img.is_primary = (formImageKey(img) === k); });
    renderFormImages();
  }));
  grid.querySelectorAll("[data-form-img-remove]").forEach((b) => b.addEventListener("click", () => {
    const k = b.dataset.formImgRemove;
    const idx = formImages.findIndex((img) => formImageKey(img) === k);
    if (idx < 0) return;
    const wasPrimary = !!formImages[idx].is_primary;
    formImages.splice(idx, 1);
    if (wasPrimary && formImages.length) formImages[0].is_primary = true;
    renderFormImages();
  }));
}
function loadFormImagesFrom(p) {
  formImages = ((p && p.images) || []).map((img) => ({
    id: img.id, url: img.url, original_name: img.original_name || "", is_primary: !!img.is_primary,
  }));
  formImageOriginalIds = new Set(formImages.map((img) => img.id));
  formImageOriginalPrimaryId = ((formImages.find((img) => img.is_primary)) || {}).id || null;
  setFormImageErr(null);
  const inp = $("#prProdImageInput");
  if (inp) inp.value = "";
  renderFormImages();
}
function ensureFormPrimary() {
  if (!formImages.length) return;
  if (!formImages.some((img) => img.is_primary)) formImages[0].is_primary = true;
}
async function syncFormImages(pid) {
  const keptIds = new Set(formImages.filter((img) => img.id).map((img) => img.id));
  const removedIds = Array.from(formImageOriginalIds).filter((id) => !keptIds.has(id));
  const newImgs = formImages.filter((img) => !img.id);
  const desiredPrimary = formImages.find((img) => img.is_primary) || null;
  for (const iid of removedIds) {
    await api("/erp/api/products/" + pid + "/images/" + iid, {method: "DELETE"});
  }
  for (const img of newImgs) {
    const res = await api("/erp/api/products/" + pid + "/images", {
      method: "POST", body: {data: img.data_url, filename: img.original_name || "imagen"},
    });
    const created = res.image || {};
    img.id = created.id || "";
    img.url = created.url || img.url;
    img.is_primary = !!created.is_primary;
  }
  const desiredChanged = desiredPrimary && desiredPrimary.id && desiredPrimary.id !== formImageOriginalPrimaryId;
  if (desiredPrimary && desiredPrimary.id && (removedIds.length || newImgs.length || desiredChanged)) {
    const cur = (await api("/erp/api/products/" + pid)).product || {};
    if (!cur.primary_image || cur.primary_image.id !== desiredPrimary.id) {
      await api("/erp/api/products/" + pid + "/images/" + desiredPrimary.id,
                {method: "PATCH", body: {is_primary: true}});
    }
  }
}

/* ================= PRODUCTOS ================= */
function prodRowHtml(p) {
  const meta = [];
  if (p.code) meta.push("<span>Código " + esc(p.code) + "</span>");
  meta.push("<span>" + (p.type === "service" ? "Servicio" : "Producto") + "</span>");
  if (p.category_name) meta.push("<span>" + esc(p.category_name) + "</span>");
  if (p.unit_code) meta.push("<span>Unidad " + esc(p.unit_code) + "</span>");
  if (typeof p.variants_count === "number") meta.push("<span>" + p.variants_count + " variante(s)</span>");
  return '<div class="item compact pr-item pr-prod-item" data-prod-row="' + esc(p.id) + '">'
    + '<button type="button" class="pr-prod-open" data-prod-detail="' + esc(p.id) + '" aria-label="Ver detalle de ' + esc(p.name) + '">'
    + productAvatarHtml(p)
    + '<span class="item-main pr-item-text"><span class="item-title">' + esc(p.name) + "</span>"
    + '<span class="item-meta">' + meta.join('<span aria-hidden="true">·</span>') + "</span></span></button>"
    + '<div class="item-side"><span class="badge ' + (p.active ? "success" : "badge-neutral") + '">' + (p.active ? "Activo" : "Inactivo") + "</span>"
    + (isAdmin ? '<button type="button" class="icon-btn pr-more" data-prod-menu="' + esc(p.id) + '" aria-label="Acciones de ' + esc(p.name) + '" title="Acciones" aria-haspopup="menu">' + icon("moreVertical") + "</button>" : "")
    + "</div></div>";
}
function prodSkeleton() {
  let h = "";
  for (let i = 0; i < 3; i++) h += '<div class="skel skel-card" aria-hidden="true" style="margin-bottom:10px"></div>';
  return h;
}
async function loadProducts() {
  prShowBanner("prodBanner", null);
  const box = $("#prodList");
  if (!box) return;
  if (!box._loaded) box.innerHTML = prodSkeleton();
  const q = ($("#prodSearch").value || "").trim();
  const type = $("#prodTypeFilter").value || "";
  const category = $("#prodCategoryFilter").value || "";
  const active = $("#prodActiveFilter").value || "";
  const params = new URLSearchParams({limit: String(PD_LIMIT), offset: String((prodPage - 1) * PD_LIMIT)});
  if (q) params.set("q", q);
  if (type) params.set("type", type);
  if (category) params.set("category_id", category);
  if (active) params.set("active", active);
  let r;
  try {
    await ensureLookups(false);
    r = await api("/erp/api/products?" + params.toString(), {quiet: true});
  } catch (e) {
    box.innerHTML = "";
    box._loaded = true;
    prShowBanner("prodBanner", e, () => loadProducts());
    return;
  }
  box._loaded = true;
  const rows = r.products || [];
  prodTotal = (r.pagination || {}).total || 0;
  prodRows = {};
  rows.forEach((p) => { prodRows[p.id] = p; });
  if (!rows.length) {
    const filtered = q || type || category || active;
    box.innerHTML = '<div class="empty"><p>' + (filtered ? "Sin resultados con estos filtros." : "Aún no hay productos en el catálogo.") + "</p>"
      + (filtered ? '<p class="hint">Prueba con otro término o limpia los filtros.</p>' : "") + "</div>";
  } else {
    box.innerHTML = rows.map(prodRowHtml).join("");
  }
  bindProductRows(box);
  if (prodPager) prodPager.set(prodPage, prodTotal, PD_LIMIT);
  const wanted = new URLSearchParams(location.search).get("producto");
  if (wanted && !prodOpenOnce) {
    prodOpenOnce = true;
    openProductDetail(wanted).catch(() => {});
  }
}
function bindProductRows(box) {
  box.querySelectorAll("[data-prod-detail]").forEach((b) => b.addEventListener("click", () => {
    openProductDetail(b.dataset.prodDetail).catch(prErr);
  }));
  box.querySelectorAll("[data-prod-menu]").forEach((b) => b.addEventListener("click", () => {
    const p = prodRows[b.dataset.prodMenu];
    if (p) productMenu(b, p);
  }));
}
function productMenu(anchor, p) {
  ERP.menu(anchor, [
    {label: "Editar", onClick: () => openProductModal(p).catch(prErr)},
    {label: "Ver detalle", onClick: () => openProductDetail(p.id).catch(prErr)},
    {label: p.active ? "Desactivar" : "Activar", danger: p.active, onClick: () => toggleProductActive(p)},
  ]);
}
async function toggleProductActive(p) {
  try {
    if (p.active && !await confirmDialog({title: "Desactivar producto", message: "El producto quedará inactivo; su historial se conserva.", confirmText: "Desactivar", danger: true})) return;
    await api("/erp/api/products/" + p.id, {method: "PATCH", body: {active: !p.active, base_updated_at: p.updated_at}});
    toast(p.active ? "Producto desactivado." : "Producto activado.");
    await loadProducts();
    if (!$("#prodDetailSheet").classList.contains("hidden")) await openProductDetail(p.id);
  } catch (e) { prErr(e); await loadProducts().catch(() => {}); }
}

async function openProductModal(p) {
  await ensureLookups(true);
  if (p && p.id && !Array.isArray(p.images)) {
    try {
      p = (await api("/erp/api/products/" + p.id)).product;
    } catch (e) { prErr(e); return; }
  }
  editingProduct = p || null;
  const isEdit = !!p;
  const catSel = $("#prProdCategory"), unitSel = $("#prProdUnit");
  if (!catSel || !unitSel) return;
  catSel.innerHTML = '<option value="">Sin categoría</option>' + categoriesCache
    .filter((c) => c.active || (p && p.category_id === c.id))
    .map((c) => '<option value="' + esc(c.id) + '">' + esc(c.name) + (c.active ? "" : " (inactiva)") + "</option>").join("");
  const unitOpts = unitsCache.filter((u) => u.active || (p && p.unit_id === u.id))
    .map((u) => '<option value="' + esc(u.id) + '">' + esc(u.name) + " (" + esc(u.code) + ")" + (u.active ? "" : " (inactiva)") + "</option>").join("");
  if (!unitOpts) { toast("No hay unidades de medida activas. Crea una en Unidades.", true); return; }
  unitSel.innerHTML = unitOpts;
  $("#prodFormTitle").textContent = isEdit ? "Editar producto" : "Nuevo producto";
  $("#prProdName").value = p ? (p.name || "") : "";
  $("#prProdDescription").value = p ? (p.description || "") : "";
  $("#prProdCode").value = p ? (p.code || "") : "";
  $("#prProdType").value = p && p.type === "service" ? "service" : "product";
  catSel.value = p && p.category_id ? p.category_id : "";
  unitSel.value = p && p.unit_id ? p.unit_id : ((unitsCache.find((u) => u.active) || {}).id || "");
  if (!unitSel.value) unitSel.selectedIndex = 0;
  $("#prProdActiveRow").classList.toggle("hidden", !isEdit);
  $("#prProdActive").checked = isEdit ? !!p.active : true;
  loadFormImagesFrom(p);
  const errP = $("#prProdFormErr");
  errP.classList.add("hidden"); errP.textContent = "";
  const saveBtn = $("#btnSaveProdSheet");
  ERP.setBtnLoading(saveBtn, false);
  saveBtn.textContent = isEdit ? "Guardar" : "Crear producto";
  openSheet("prodFormSheet");
}

async function openProductDetail(id) {
  const panel = $("#prodDetailBody");
  panel.innerHTML = '<p class="hint">Cargando…</p>';
  const sheet = $("#prodDetailSheet");
  if (sheet && sheet.classList.contains("hidden")) openSheet("prodDetailSheet");
  let d;
  try {
    await ensureLookups(true);
    d = (await api("/erp/api/products/" + id)).product;
  } catch (e) {
    panel.innerHTML = '<div class="banner error">' + esc(e.message || String(e)) + "</div>";
    return;
  }
  $("#prodDetailTitle").textContent = d.name;
  const catName = d.category ? d.category.name : "—";
  const unitTxt = d.unit ? (d.unit.name + " (" + d.unit.code + ")") : "—";
  const imgs = d.images || [];
  const primary = d.primary_image || imgs.find((x) => x.is_primary) || imgs[0] || null;
  const cover = primary
    ? '<figure class="pr-cover" data-pd-cover><img src="' + esc(primary.url) + '" alt="Imagen principal de ' + esc(d.name) + '" data-pd-main-image></figure>'
    : '<div class="pr-cover pr-cover-empty" data-pd-cover-empty>' + icon("image") + "<span>Sin imagen principal</span></div>";
  let gallery = '<div class="pr-gallery-head"><h5>Galería de imágenes</h5>'
    + (isAdmin ? '<input type="file" id="pdImageInput" accept="image/jpeg,image/png,image/webp" multiple class="hidden">'
      + '<button type="button" class="btn-mini" data-pd-addimg>＋ Agregar imágenes</button>' : "")
    + "</div>";
  if (!imgs.length) {
    gallery += '<div class="pr-gallery-empty">Este producto aún no tiene imágenes.</div>';
  } else {
    gallery += '<div class="pr-gallery">' + imgs.map((im) => {
      const iid = esc(im.id);
      return '<div class="pr-gallery-item' + (im.is_primary ? " is-primary" : "") + '" data-gallery-image="' + iid + '">'
        + '<img src="' + esc(im.url) + '" alt="' + esc(im.original_name || ("Imagen de " + d.name)) + '" loading="lazy">'
        + '<div class="pr-gallery-meta">'
        + (im.is_primary ? '<span class="badge success">Principal</span>' : '<span class="hint">Galería</span>')
        + (isAdmin ? '<div class="pr-gallery-actions">'
          + (im.is_primary ? "" : '<button type="button" class="btn-mini" data-pd-img-primary="' + iid + '">Hacer principal</button>')
          + '<button type="button" class="btn-mini danger" data-pd-img-del="' + iid + '">Eliminar</button>'
          + "</div>" : "")
        + "</div></div>";
    }).join("") + "</div>";
  }
  let h = '<div class="pr-detail-actions">'
    + (isAdmin ? '<button type="button" class="btn-mini" data-pd-edit>Editar</button>'
      + '<button type="button" class="btn-mini" data-pd-toggle>' + (d.active ? "Desactivar" : "Activar") + "</button>"
      + '<button type="button" class="btn-mini" data-pd-addvar>+ Variante</button>'
      + '<button type="button" class="btn-mini" data-pd-addprice>+ Precio</button>' : "")
    + "</div>"
    + '<p id="pdImageErr" class="form-err hidden" role="alert"></p>'
    + cover
    + '<div class="pr-line"><strong>Tipo:</strong> ' + (d.type === "service" ? "Servicio (sin inventario)" : "Producto") + "</div>"
    + '<div class="pr-line"><strong>Código:</strong> ' + esc(d.code || "—") + " · <strong>Categoría:</strong> " + esc(catName)
    + " · <strong>Unidad base:</strong> " + esc(unitTxt) + "</div>"
    + (d.description ? '<div class="pr-line">' + esc(d.description) + "</div>" : "")
    + (d.active ? "" : '<div class="pr-line"><span class="badge">inactivo</span></div>')
    + gallery;
  h += "<h5>Variantes</h5>";
  if (!(d.variants || []).length) h += '<p class="hint">Sin variantes.</p>';
  (d.variants || []).forEach((v) => {
    const attrs = Object.keys(v.attributes || {});
    h += '<div class="pr-variant" data-variant-id="' + esc(v.id) + '">'
      + '<div class="pr-variant-head"><strong>' + esc(v.name) + "</strong>"
      + (v.is_default ? ' <span class="badge">predeterminada</span>' : "")
      + (v.active ? "" : ' <span class="badge">inactiva</span>') + "</div>"
      + '<div class="pr-variant-meta">'
      + (v.sku ? "<span>SKU " + esc(v.sku) + "</span>" : "")
      + (v.barcode ? "<span>Barras " + esc(v.barcode) + "</span>" : "")
      + attrs.map((k) => '<span class="pr-attr">' + esc(k) + ": " + esc(v.attributes[k]) + "</span>").join("")
      + "</div>";
    if (isAdmin) {
      h += '<div class="pr-actions"><button type="button" class="btn-mini" data-var-edit="' + esc(v.id) + '">Editar variante</button>'
        + '<button type="button" class="btn-mini" data-var-addprice="' + esc(v.id) + '">+ Precio</button>'
        + (v.is_default ? "" : '<button type="button" class="btn-mini' + (v.active ? " danger" : "") + '" data-var-toggle="' + esc(v.id) + '">' + (v.active ? "Desactivar" : "Activar") + "</button>")
        + "</div>";
    }
    const prices = v.prices || [];
    if (prices.length) {
      prices.forEach((pr) => {
        const vig = (pr.valid_from || pr.valid_to)
          ? ("Vigencia: " + (pr.valid_from || "siempre") + " → " + (pr.valid_to || "abierta"))
          : "Vigencia abierta";
        h += '<div class="pr-price-row" data-price-id="' + esc(pr.id) + '">'
          + '<div class="pr-price-main"><span class="pr-price-amt">' + esc(fmtMoney(pr.price_cents)) + "</span>"
          + "<span>" + esc(pr.list_name || "") + (pr.list_is_default ? " (predeterminada)" : "") + "</span>"
          + "<span>" + esc(vig) + "</span>"
          + (pr.active ? "" : ' <span class="badge">inactivo</span>') + "</div>"
          + (isAdmin ? '<div class="pr-actions"><button type="button" class="btn-mini" data-price-edit="' + esc(pr.id) + '">Editar</button>'
            + '<button type="button" class="btn-mini' + (pr.active ? " danger" : "") + '" data-price-toggle="' + esc(pr.id) + '">' + (pr.active ? "Desactivar" : "Activar") + "</button></div>" : "")
          + "</div>";
      });
    } else {
      h += '<p class="hint" style="margin:6px 0 0">Sin precios asignados.</p>';
    }
    h += "</div>";
  });
  panel.innerHTML = h;
  const findVariant = (vid) => (d.variants || []).find((x) => x.id === vid);
  const findPrice = (pid) => {
    for (const v of (d.variants || [])) {
      const f = (v.prices || []).find((x) => x.id === pid);
      if (f) return {price: f, variant: v};
    }
    return null;
  };
  const ed = panel.querySelector("[data-pd-edit]");
  if (ed) ed.addEventListener("click", () => openProductModal(d).catch(prErr));
  const tg = panel.querySelector("[data-pd-toggle]");
  if (tg) tg.addEventListener("click", () => toggleProductActive(d));
  const av = panel.querySelector("[data-pd-addvar]");
  if (av) av.addEventListener("click", () => openVariantModal(d, null).catch(prErr));
  const ap = panel.querySelector("[data-pd-addprice]");
  if (ap) ap.addEventListener("click", () => openPriceModal(d, null, "").catch(prErr));
  panel.querySelectorAll("[data-var-edit]").forEach((b) => b.addEventListener("click", () => {
    const v = findVariant(b.dataset.varEdit);
    if (v) openVariantModal(d, v).catch(prErr);
  }));
  panel.querySelectorAll("[data-var-addprice]").forEach((b) => b.addEventListener("click", () => {
    openPriceModal(d, null, b.dataset.varAddprice).catch(prErr);
  }));
  panel.querySelectorAll("[data-var-toggle]").forEach((b) => b.addEventListener("click", () => {
    const v = findVariant(b.dataset.varToggle);
    if (v) toggleVariantActive(d, v);
  }));
  panel.querySelectorAll("[data-price-edit]").forEach((b) => b.addEventListener("click", () => {
    const found = findPrice(b.dataset.priceEdit);
    if (found) openPriceModal(d, found.price, found.variant.id).catch(prErr);
  }));
  panel.querySelectorAll("[data-price-toggle]").forEach((b) => b.addEventListener("click", () => {
    const found = findPrice(b.dataset.priceToggle);
    if (found) togglePriceActive(d, found.price);
  }));
  const pdAdd = panel.querySelector("[data-pd-addimg]");
  const pdInput = panel.querySelector("#pdImageInput");
  if (pdAdd && pdInput) {
    pdAdd.addEventListener("click", () => pdInput.click());
    pdInput.addEventListener("change", async () => {
      const errEl = panel.querySelector("#pdImageErr");
      if (errEl) { errEl.classList.add("hidden"); errEl.textContent = ""; }
      let ready = [];
      try {
        ready = await readProductImageFiles(pdInput.files, (d.images || []).length);
      } catch (e) {
        if (errEl) { errEl.textContent = e && e.message ? e.message : String(e); errEl.classList.remove("hidden"); }
        pdInput.value = "";
        return;
      }
      pdInput.value = "";
      if (!ready.length) return;
      pdAdd.disabled = true;
      ERP.setBtnLoading(pdAdd, true, "Subiendo…");
      let ok = 0, failure = null;
      for (const im of ready) {
        try {
          await api("/erp/api/products/" + d.id + "/images",
                    {method: "POST", body: {data: im.data_url, filename: im.original_name}});
          ok += 1;
        } catch (e) { failure = e; break; }
      }
      if (failure) {
        toast("Se guardaron " + ok + " de " + ready.length + " imágenes. " + (failure.message || failure), true);
      } else {
        toast(ready.length > 1 ? "Imágenes agregadas." : "Imagen agregada.");
      }
      await openProductDetail(d.id);
      await loadProducts().catch(() => {});
    });
  }
  panel.querySelectorAll("[data-pd-img-primary]").forEach((b) => b.addEventListener("click", async () => {
    try {
      await api("/erp/api/products/" + d.id + "/images/" + b.dataset.pdImgPrimary,
                {method: "PATCH", body: {is_primary: true}});
      toast("Imagen principal actualizada.");
      await openProductDetail(d.id);
      await loadProducts().catch(() => {});
    } catch (e) { prErr(e); }
  }));
  panel.querySelectorAll("[data-pd-img-del]").forEach((b) => b.addEventListener("click", async () => {
    try {
      if (!await confirmDialog({
        title: "Eliminar imagen",
        message: "La imagen se quitará de la galería del producto. Si era la principal, se elegirá otra automáticamente.",
        confirmText: "Eliminar", danger: true,
      })) return;
      await api("/erp/api/products/" + d.id + "/images/" + b.dataset.pdImgDel, {method: "DELETE"});
      toast("Imagen eliminada.");
      await openProductDetail(d.id);
      await loadProducts().catch(() => {});
    } catch (e) { prErr(e); }
  }));
}

async function toggleVariantActive(d, v) {
  try {
    if (v.active && !await confirmDialog({title: "Desactivar variante", message: "La variante quedará inactiva; su historial de precios se conserva.", confirmText: "Desactivar", danger: true})) return;
    await api("/erp/api/products/" + d.id + "/variants/" + v.id, {method: "PATCH", body: {active: !v.active, base_updated_at: v.updated_at}});
    toast(v.active ? "Variante desactivada." : "Variante activada.");
    await openProductDetail(d.id);
    await loadProducts().catch(() => {});
  } catch (e) { prErr(e); }
}
async function togglePriceActive(d, pr) {
  try {
    if (pr.active && !await confirmDialog({title: "Desactivar precio", message: "El precio quedará inactivo; el historial se conserva.", confirmText: "Desactivar", danger: true})) return;
    await api("/erp/api/products/prices/" + pr.id, {method: "PATCH", body: {active: !pr.active, base_updated_at: pr.updated_at}});
    toast(pr.active ? "Precio desactivado." : "Precio activado.");
    await openProductDetail(d.id);
  } catch (e) { prErr(e); }
}

async function openVariantModal(d, v) {
  const isEdit = !!v;
  const rowsHtml = isEdit ? Object.keys(v.attributes || {}).map((k) => attrRowHtml(k, v.attributes[k])).join("") : attrRowHtml("", "");
  const bodyHTML = '<form id="prVarForm">'
    + '<label>Nombre<input name="name" maxlength="160" placeholder="Ej.: Grande / Negro"' + (isEdit ? ' value="' + esc(v.name) + '"' : "") + " autofocus></label>"
    + '<div class="row-2"><label>SKU<input name="sku" maxlength="60" value="' + esc(isEdit ? v.sku : "") + '"></label>'
    + '<label>Código de barras<input name="barcode" maxlength="60" value="' + esc(isEdit ? v.barcode : "") + '"></label></div>'
    + '<label>Atributos (estructura clave → valor que identifica la variante)</label>'
    + '<div id="prAttrRows">' + rowsHtml + "</div>"
    + '<button type="button" class="btn-mini" id="prAttrAdd">+ Agregar atributo</button>'
    + (isEdit && !v.is_default ? '<label class="check-row" style="margin-top:10px"><input type="checkbox" name="active"' + (v.active ? " checked" : "") + '><span>Activa</span></label>' : "")
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>' + (isEdit ? "Guardar" : "Crear variante") + "</button></div></form>";
  ERP.modal({
    title: isEdit ? "Editar variante" : "Nueva variante",
    bodyHTML: bodyHTML,
    size: "sm",
    onMount: (panel, close) => {
      const form = panel.querySelector("#prVarForm");
      const rows = panel.querySelector("#prAttrRows");
      const errP = panel.querySelector("[data-form-err]");
      const saveBtn = panel.querySelector("[data-form-save]");
      panel.querySelector("#prAttrAdd").addEventListener("click", () => {
        rows.insertAdjacentHTML("beforeend", attrRowHtml("", ""));
      });
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        errP.classList.add("hidden");
        const fd = new FormData(form);
        const attrs = {};
        let bad = false;
        panel.querySelectorAll(".pr-attr-row").forEach((row) => {
          const k = row.querySelector(".pr-attr-k").value.trim();
          const val = row.querySelector(".pr-attr-v").value.trim();
          if (!k && !val) return;
          if (!k || !val) { bad = true; return; }
          attrs[k] = val;
        });
        if (bad) { errP.textContent = "Cada atributo necesita clave y valor."; errP.classList.remove("hidden"); return; }
        if (isEdit && v.is_default) {
          attrs = {};  // la variante predeterminada no lleva atributos
        } else if (!Object.keys(attrs).length) {
          errP.textContent = "Agrega al menos un atributo (clave y valor).";
          errP.classList.remove("hidden");
          return;
        }
        const body = {name: String(fd.get("name") || "").trim(), sku: String(fd.get("sku") || "").trim(),
                      barcode: String(fd.get("barcode") || "").trim(), attributes: attrs};
        if (isEdit) {
          body.base_updated_at = v.updated_at;
          if (!v.is_default) body.active = form.querySelector('[name="active"]').checked;
        }
        ERP.setBtnLoading(saveBtn, true, "Guardando…");
        try {
          await api(isEdit ? "/erp/api/products/" + d.id + "/variants/" + v.id : "/erp/api/products/" + d.id + "/variants",
                    {method: isEdit ? "PATCH" : "POST", body: body});
          ERP.setBtnLoading(saveBtn, false);
          close(true);
          toast(isEdit ? "Variante actualizada." : "Variante creada.");
          await openProductDetail(d.id);
          await loadProducts().catch(() => {});
        } catch (err) {
          ERP.setBtnLoading(saveBtn, false);
          errP.textContent = err && err.message ? err.message : String(err);
          errP.classList.remove("hidden");
        }
      });
    },
  });
}
function attrRowHtml(k, v) {
  return '<div class="pr-attr-row"><input class="pr-attr-k" placeholder="Atributo (ej.: talla)" maxlength="40" value="' + esc(k || "") + '">'
    + '<input class="pr-attr-v" placeholder="Valor (ej.: M)" maxlength="80" value="' + esc(v || "") + '"></div>';
}

async function openPriceModal(d, price, presetVariantId) {
  await ensureLookups(true);
  const isEdit = !!price;
  const variants = d.variants || [];
  if (!variants.length) { toast("El producto no tiene variantes.", true); return; }
  const lists = priceListsCache;
  if (!lists.length) { toast("No hay listas de precios.", true); return; }
  const varOpts = variants.map((v) => '<option value="' + esc(v.id) + '"' + ((isEdit ? price.variant_id : presetVariantId) === v.id ? " selected" : "") + ">" + esc(v.name) + (v.active ? "" : " (inactiva)") + "</option>").join("");
  const listOpts = lists.map((l) => '<option value="' + esc(l.id) + '"' + ((isEdit ? price.price_list_id : "") === l.id ? " selected" : "") + ">" + esc(l.name) + (l.is_default ? " (predeterminada)" : "") + (l.active ? "" : " (inactiva)") + "</option>").join("");
  const bodyHTML = '<form id="prPriceForm">'
    + '<div class="row-2"><label>Variante<select name="variant_id"' + (isEdit ? " disabled" : "") + ">" + varOpts + "</select></label>"
    + '<label>Lista de precios<select name="price_list_id"' + (isEdit ? " disabled" : "") + ">" + listOpts + "</select></label></div>"
    + '<label>Precio (' + esc(currency) + ')<input name="price" inputmode="decimal" required placeholder="0.00" autofocus value="' + (isEdit ? centsToInput(price.price_cents) : "") + '"></label>'
    + '<div class="row-2"><label>Vigente desde (opcional)<input type="date" name="valid_from" value="' + esc(isEdit ? price.valid_from : "") + '"></label>'
    + '<label>Vigente hasta (opcional, exclusivo)<input type="date" name="valid_to" value="' + esc(isEdit ? price.valid_to : "") + '"></label></div>'
    + '<p class="hint">Vigencia semiabierta: desde incluido, hasta excluido. No puede solaparse con otro precio activo de la misma variante y lista.</p>'
    + '<label class="check-row"><input type="checkbox" name="active"' + (!isEdit || price.active ? " checked" : "") + '><span>Activo</span></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>' + (isEdit ? "Guardar" : "Asignar precio") + "</button></div></form>";
  ERP.modal({
    title: isEdit ? "Editar precio" : "Nuevo precio",
    bodyHTML: bodyHTML,
    size: "sm",
    onMount: (panel, close) => {
      const form = panel.querySelector("#prPriceForm");
      const errP = panel.querySelector("[data-form-err]");
      const saveBtn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        errP.classList.add("hidden");
        const fd = new FormData(form);
        const cents = parseMoneyCents(fd.get("price"));
        if (cents === null) { errP.textContent = "Precio inválido (usa hasta 2 decimales, p. ej. 1180.00)."; errP.classList.remove("hidden"); return; }
        const body = {
          price_cents: cents,
          valid_from: String(fd.get("valid_from") || ""), valid_to: String(fd.get("valid_to") || ""),
          active: form.querySelector('[name="active"]').checked,
        };
        if (isEdit) body.base_updated_at = price.updated_at;
        else {
          body.variant_id = panel.querySelector('[name="variant_id"]').value;
          body.price_list_id = panel.querySelector('[name="price_list_id"]').value;
        }
        ERP.setBtnLoading(saveBtn, true, "Guardando…");
        try {
          await api(isEdit ? "/erp/api/products/prices/" + price.id : "/erp/api/products/prices",
                    {method: isEdit ? "PATCH" : "POST", body: body});
          ERP.setBtnLoading(saveBtn, false);
          close(true);
          toast(isEdit ? "Precio actualizado." : "Precio asignado.");
          await openProductDetail(d.id);
        } catch (err) {
          ERP.setBtnLoading(saveBtn, false);
          errP.textContent = err && err.message ? err.message : String(err);
          errP.classList.remove("hidden");
        }
      });
    },
  });
}

/* ================= CATEGORIAS ================= */
function catDepth(c, map) {
  let depth = 0, cur = c, seen = new Set();
  while (cur && cur.parent_id && !seen.has(cur.id)) {
    seen.add(cur.id);
    const parent = map[cur.parent_id];
    if (!parent) break;
    depth += 1;
    cur = parent;
  }
  return depth;
}
function catPath(c, map) {
  const parts = [];
  let cur = c, seen = new Set();
  while (cur && !seen.has(cur.id)) {
    seen.add(cur.id);
    parts.unshift(cur.name);
    cur = cur.parent_id ? map[cur.parent_id] : null;
  }
  return parts.join(" / ");
}
async function loadCategories() {
  prShowBanner("catBanner", null);
  const box = $("#catList");
  if (!box._loaded) box.innerHTML = '<p class="hint">Cargando…</p>';
  let cats;
  try { cats = await fetchCategories(); } catch (e) { box.innerHTML = ""; box._loaded = true; prShowBanner("catBanner", e, () => loadCategories()); return; }
  box._loaded = true;
  lookupsLoaded = false;
  if (!cats.length) { box.innerHTML = '<div class="empty"><p>Aún no hay categorías.</p></div>'; return; }
  const map = {}; cats.forEach((c) => { map[c.id] = c; });
  const sorted = cats.slice().sort((a, b) => catPath(a, map).localeCompare(catPath(b, map), "es", {sensitivity: "base"}));
  box.innerHTML = sorted.map((c) => {
    const depth = catDepth(c, map);
    const parent = c.parent_id ? (map[c.parent_id] || {}).name : "";
    const indent = depth ? ('<span style="color:var(--ink-soft)">' + "— ".repeat(depth) + "</span>") : "";
    return '<div class="item pr-item" data-cat-row="' + esc(c.id) + '">'
      + '<div class="item-main"><div class="item-title">' + indent + esc(c.name) + (c.active ? "" : ' <span class="badge">inactiva</span>') + "</div>"
      + '<div class="item-meta">' + (parent ? "<span>Padre: " + esc(parent) + "</span>" : "<span>Raíz</span>")
      + (c.description ? "<span>" + esc(c.description) + "</span>" : "") + "</div></div>"
      + (isAdmin ? '<div class="item-side"><button type="button" class="btn-mini" data-cat-edit="' + esc(c.id) + '">Editar</button>'
        + '<button type="button" class="btn-mini danger" data-cat-del="' + esc(c.id) + '">Eliminar</button></div>' : "")
      + "</div>";
  }).join("");
  box.querySelectorAll("[data-cat-edit]").forEach((b) => b.addEventListener("click", () => openCategoryModal(map[b.dataset.catEdit]).catch(prErr)));
  box.querySelectorAll("[data-cat-del]").forEach((b) => b.addEventListener("click", () => deleteCategory(map[b.dataset.catDel])));
}
function descendantIds(cats, rootId) {
  const out = new Set([rootId]);
  let changed = true;
  while (changed) {
    changed = false;
    cats.forEach((c) => { if (c.parent_id && out.has(c.parent_id) && !out.has(c.id)) { out.add(c.id); changed = true; } });
  }
  return out;
}
async function openCategoryModal(c) {
  await ensureLookups(true);
  const isEdit = !!c;
  const exclude = isEdit ? descendantIds(categoriesCache, c.id) : new Set();
  const parentOpts = '<option value="">Sin categoría padre (raíz)</option>' +
    categoriesCache.filter((x) => !exclude.has(x.id) && (x.active || (isEdit && c.parent_id === x.id)))
      .map((x) => '<option value="' + esc(x.id) + '"' + (isEdit && c.parent_id === x.id ? " selected" : "") + ">" + esc(x.name) + (x.active ? "" : " (inactiva)") + "</option>").join("");
  const bodyHTML = '<form id="prCatForm">'
    + '<label>Nombre<input name="name" required maxlength="120" value="' + esc(c ? c.name : "") + '" autocomplete="off" autofocus></label>'
    + '<label>Descripción<textarea name="description" rows="2" maxlength="400">' + esc(c ? c.description : "") + "</textarea></label>"
    + '<label>Categoría padre<select name="parent_id">' + parentOpts + "</select></label>"
    + (isEdit ? '<label class="check-row"><input type="checkbox" name="active"' + (c.active ? " checked" : "") + '><span>Activa</span></label>' : "")
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>' + (isEdit ? "Guardar" : "Crear categoría") + "</button></div></form>";
  ERP.modal({
    title: isEdit ? "Editar categoría" : "Nueva categoría",
    bodyHTML: bodyHTML,
    size: "sm",
    onMount: (panel, close) => {
      const form = panel.querySelector("#prCatForm");
      const errP = panel.querySelector("[data-form-err]");
      const saveBtn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        errP.classList.add("hidden");
        const fd = new FormData(form);
        const name = String(fd.get("name") || "").trim();
        if (!name) { errP.textContent = "El nombre es requerido."; errP.classList.remove("hidden"); return; }
        const body = {name: name, description: String(fd.get("description") || "").trim(),
                      parent_id: String(fd.get("parent_id") || "")};
        if (isEdit) { body.active = form.querySelector('[name="active"]').checked; body.base_updated_at = c.updated_at; }
        ERP.setBtnLoading(saveBtn, true, "Guardando…");
        try {
          await api(isEdit ? "/erp/api/products/categories/" + c.id : "/erp/api/products/categories",
                    {method: isEdit ? "PATCH" : "POST", body: body});
          ERP.setBtnLoading(saveBtn, false);
          close(true);
          toast(isEdit ? "Categoría actualizada." : "Categoría creada.");
          await loadCategories();
          await loadProducts().catch(() => {});
        } catch (err) {
          ERP.setBtnLoading(saveBtn, false);
          errP.textContent = err && err.message ? err.message : String(err);
          errP.classList.remove("hidden");
        }
      });
    },
  });
}
async function deleteCategory(c) {
  try {
    if (!await confirmDialog({title: "Eliminar categoría", message: "Solo se elimina si no tiene subcategorías ni productos. Si está en uso, desactívala.", confirmText: "Eliminar", danger: true})) return;
    await api("/erp/api/products/categories/" + c.id, {method: "DELETE"});
    toast("Categoría eliminada.");
    await loadCategories();
    await loadProducts().catch(() => {});
  } catch (e) { prErr(e); }
}

/* ================= UNIDADES ================= */
async function loadUnits() {
  prShowBanner("unitBanner", null);
  const box = $("#unitList");
  if (!box._loaded) box.innerHTML = '<p class="hint">Cargando…</p>';
  let units;
  try { units = await fetchUnits(); } catch (e) { box.innerHTML = ""; box._loaded = true; prShowBanner("unitBanner", e, () => loadUnits()); return; }
  box._loaded = true;
  lookupsLoaded = false;
  if (!units.length) { box.innerHTML = '<div class="empty"><p>No hay unidades de medida.</p></div>'; return; }
  box.innerHTML = units.map((u) =>
    '<div class="item pr-item" data-unit-row="' + esc(u.id) + '"><div class="item-main">'
    + '<div class="item-title">' + esc(u.name) + " (" + esc(u.code) + ")" + (u.active ? "" : ' <span class="badge">inactiva</span>') + "</div>"
    + '<div class="item-meta"><span>Dimensión: ' + esc(u.dimension) + "</span><span>1 " + esc(u.code) + " = " + esc(u.factor_to_base) + " (base)</span></div></div>"
    + (isAdmin ? '<div class="item-side"><button type="button" class="btn-mini" data-unit-edit="' + esc(u.id) + '">Editar</button>'
      + '<button type="button" class="btn-mini danger" data-unit-del="' + esc(u.id) + '">Eliminar</button></div>' : "")
    + "</div>").join("");
  const map = {}; units.forEach((u) => { map[u.id] = u; });
  box.querySelectorAll("[data-unit-edit]").forEach((b) => b.addEventListener("click", () => openUnitModal(map[b.dataset.unitEdit]).catch(prErr)));
  box.querySelectorAll("[data-unit-del]").forEach((b) => b.addEventListener("click", () => deleteUnit(map[b.dataset.unitDel])));
}
async function openUnitModal(u) {
  const isEdit = !!u;
  const dims = ["cantidad", "empaque", "masa", "volumen", "longitud", "otro"];
  const bodyHTML = '<form id="prUnitForm">'
    + '<div class="row-2"><label>Código<input name="code" required maxlength="20" value="' + esc(u ? u.code : "") + '" autocomplete="off" autofocus></label>'
    + '<label>Nombre<input name="name" required maxlength="80" value="' + esc(u ? u.name : "") + '"></label></div>'
    + '<label>Dimensión<input name="dimension" list="prDims" required maxlength="40" value="' + esc(u ? u.dimension : "") + '"' + (isEdit ? " disabled" : "") + '>'
    + '<datalist id="prDims">' + dims.map((x) => '<option value="' + x + '">').join("") + "</datalist></label>"
    + '<label>Factor a unidad base<input name="factor_to_base" inputmode="decimal" required placeholder="Ej.: 1000" value="' + esc(u ? u.factor_to_base : "") + '"' + (isEdit ? " disabled" : "") + "></label>"
    + (isEdit ? '<p class="hint">Dimensión y factor son inmutables para no alterar documentos/movimientos; si necesitas otra equivalencia crea una unidad nueva.</p>'
      + '<label class="check-row"><input type="checkbox" name="active"' + (u.active ? " checked" : "") + '><span>Activa</span></label>' : '<p class="hint">1 unidad de esta fila = factor × unidad base de su dimensión.</p>')
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>' + (isEdit ? "Guardar" : "Crear unidad") + "</button></div></form>";
  ERP.modal({
    title: isEdit ? "Editar unidad" : "Nueva unidad de medida",
    bodyHTML: bodyHTML,
    size: "sm",
    onMount: (panel, close) => {
      const form = panel.querySelector("#prUnitForm");
      const errP = panel.querySelector("[data-form-err]");
      const saveBtn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        errP.classList.add("hidden");
        const fd = new FormData(form);
        const body = {code: String(fd.get("code") || "").trim(), name: String(fd.get("name") || "").trim()};
        if (isEdit) { body.active = form.querySelector('[name="active"]').checked; body.base_updated_at = u.updated_at; }
        else { body.dimension = String(fd.get("dimension") || "").trim().toLowerCase(); body.factor_to_base = String(fd.get("factor_to_base") || "").trim(); }
        ERP.setBtnLoading(saveBtn, true, "Guardando…");
        try {
          await api(isEdit ? "/erp/api/products/units/" + u.id : "/erp/api/products/units",
                    {method: isEdit ? "PATCH" : "POST", body: body});
          ERP.setBtnLoading(saveBtn, false);
          close(true);
          toast(isEdit ? "Unidad actualizada." : "Unidad creada.");
          await loadUnits();
        } catch (err) {
          ERP.setBtnLoading(saveBtn, false);
          errP.textContent = err && err.message ? err.message : String(err);
          errP.classList.remove("hidden");
        }
      });
    },
  });
}
async function deleteUnit(u) {
  try {
    if (!await confirmDialog({title: "Eliminar unidad", message: "Solo se elimina si no está en uso por productos. Si está en uso, desactívala.", confirmText: "Eliminar", danger: true})) return;
    await api("/erp/api/products/units/" + u.id, {method: "DELETE"});
    toast("Unidad eliminada.");
    await loadUnits();
  } catch (e) { prErr(e); }
}
async function runConversion() {
  const out = $("#convResult");
  const qty = ($("#convQty").value || "").trim();
  const from = $("#convFrom").value, to = $("#convTo").value;
  out.classList.remove("form-err");
  out.classList.add("hint");
  if (!from || !to) { out.textContent = "Selecciona unidades."; return; }
  try {
    const r = await api("/erp/api/products/units/convert", {method: "POST", body: {from: from, to: to, quantity: qty}});
    out.textContent = r.quantity + " " + r.from + " = " + r.result + " " + r.to;
  } catch (e) {
    out.classList.remove("hint");
    out.classList.add("form-err");
    out.textContent = e.message || String(e);
  }
}

/* ================= LISTAS DE PRECIOS ================= */
async function loadPriceLists() {
  prShowBanner("plBanner", null);
  const box = $("#plList");
  if (!box._loaded) box.innerHTML = '<p class="hint">Cargando…</p>';
  let lists;
  try { lists = await fetchPriceLists(); } catch (e) { box.innerHTML = ""; box._loaded = true; prShowBanner("plBanner", e, () => loadPriceLists()); return; }
  box._loaded = true;
  lookupsLoaded = false;
  if (!lists.length) { box.innerHTML = '<div class="empty"><p>No hay listas de precios.</p></div>'; return; }
  box.innerHTML = lists.map((l) =>
    '<div class="item pr-item" data-pl-row="' + esc(l.id) + '"><div class="item-main">'
    + '<div class="item-title">' + esc(l.name) + (l.is_default ? ' <span class="badge">predeterminada</span>' : "") + (l.active ? "" : ' <span class="badge">inactiva</span>') + "</div>"
    + '<div class="item-meta">' + (l.description ? esc(l.description) : "Lista de precios") + "</div></div>"
    + (isAdmin ? '<div class="item-side"><button type="button" class="btn-mini" data-pl-edit="' + esc(l.id) + '">Editar</button>'
      + '<button type="button" class="btn-mini danger" data-pl-del="' + esc(l.id) + '">Eliminar</button></div>' : "")
    + "</div>").join("");
  const map = {}; lists.forEach((l) => { map[l.id] = l; });
  box.querySelectorAll("[data-pl-edit]").forEach((b) => b.addEventListener("click", () => openPriceListModal(map[b.dataset.plEdit]).catch(prErr)));
  box.querySelectorAll("[data-pl-del]").forEach((b) => b.addEventListener("click", () => deletePriceList(map[b.dataset.plDel])));
}
async function openPriceListModal(l) {
  const isEdit = !!l;
  const bodyHTML = '<form id="prPlForm">'
    + '<label>Nombre<input name="name" required maxlength="80" value="' + esc(l ? l.name : "") + '" autocomplete="off" autofocus></label>'
    + '<label>Descripción<textarea name="description" rows="2" maxlength="300">' + esc(l ? l.description : "") + "</textarea></label>"
    + '<label class="check-row"><input type="checkbox" name="active"' + (!isEdit || l.active ? " checked" : "") + '><span>Activa</span></label>'
    + '<label class="check-row"><input type="checkbox" name="is_default"' + (isEdit && l.is_default ? " checked" : "") + '><span>Lista predeterminada (solo una)</span></label>'
    + '<p class="form-err hidden" data-form-err role="alert"></p>'
    + '<div class="sheet-actions"><button type="button" class="btn-ghost btn-sm" data-form-cancel>Cancelar</button><span class="spacer"></span>'
    + '<button type="submit" class="btn-primary btn-sm" data-form-save>' + (isEdit ? "Guardar" : "Crear lista") + "</button></div></form>";
  ERP.modal({
    title: isEdit ? "Editar lista de precios" : "Nueva lista de precios",
    bodyHTML: bodyHTML,
    size: "sm",
    onMount: (panel, close) => {
      const form = panel.querySelector("#prPlForm");
      const errP = panel.querySelector("[data-form-err]");
      const saveBtn = panel.querySelector("[data-form-save]");
      panel.querySelector("[data-form-cancel]").addEventListener("click", () => close(null));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        errP.classList.add("hidden");
        const fd = new FormData(form);
        const name = String(fd.get("name") || "").trim();
        if (!name) { errP.textContent = "El nombre es requerido."; errP.classList.remove("hidden"); return; }
        const body = {name: name, description: String(fd.get("description") || "").trim(),
                      active: form.querySelector('[name="active"]').checked,
                      is_default: form.querySelector('[name="is_default"]').checked};
        if (isEdit) body.base_updated_at = l.updated_at;
        ERP.setBtnLoading(saveBtn, true, "Guardando…");
        try {
          await api(isEdit ? "/erp/api/products/price-lists/" + l.id : "/erp/api/products/price-lists",
                    {method: isEdit ? "PATCH" : "POST", body: body});
          ERP.setBtnLoading(saveBtn, false);
          close(true);
          toast(isEdit ? "Lista actualizada." : "Lista creada.");
          await loadPriceLists();
        } catch (err) {
          ERP.setBtnLoading(saveBtn, false);
          errP.textContent = err && err.message ? err.message : String(err);
          errP.classList.remove("hidden");
        }
      });
    },
  });
}
async function deletePriceList(l) {
  try {
    if (!await confirmDialog({title: "Eliminar lista de precios", message: "Solo se elimina si no es la predeterminada ni tiene precios. Si está en uso, desactívala.", confirmText: "Eliminar", danger: true})) return;
    await api("/erp/api/products/price-lists/" + l.id, {method: "DELETE"});
    toast("Lista eliminada.");
    await loadPriceLists();
  } catch (e) { prErr(e); }
}

/* ================= INIT / TABS ================= */
function syncProductFab() {
  const fab = $("#btnFabProduct");
  if (!fab) return;
  fab.classList.toggle("hidden", !isAdmin || currentTab !== "productos");
}

function loadTab(id) {
  if (id === "categorias") return loadCategories();
  if (id === "unidades") return loadUnits();
  if (id === "listas") return loadPriceLists();
  return loadProducts();
}
$("#prodSearch").addEventListener("input", () => { prodPage = 1; loadProducts().catch(prErr); });
["prodTypeFilter", "prodCategoryFilter", "prodActiveFilter"].forEach((id) => {
  const el = $("#" + id);
  if (el) el.addEventListener("change", () => { prodPage = 1; loadProducts().catch(prErr); });
});
$("#btnNewProduct").addEventListener("click", () => openProductModal(null).catch(prErr));
$("#btnFabProduct").addEventListener("click", () => openProductModal(null).catch(prErr));
$("#btnCancelProdSheet").addEventListener("click", () => closeSheet("prodFormSheet"));
$("#btnProdImagePick").addEventListener("click", () => {
  const inp = $("#prProdImageInput");
  if (inp) inp.click();
});
$("#prProdImageInput").addEventListener("change", async (e) => {
  const inp = e.currentTarget;
  setFormImageErr(null);
  if (!inp.files || !inp.files.length) return;
  let added;
  try {
    added = await readProductImageFiles(inp.files, formImages.length);
  } catch (err) {
    setFormImageErr(err && err.message ? err.message : String(err));
    inp.value = "";
    return;
  }
  inp.value = "";
  if (!added.length) return;
  if (!formImages.some((img) => img.is_primary) && added.length) added[0].is_primary = true;
  formImages = formImages.concat(added);
  ensureFormPrimary();
  renderFormImages();
});
$("#prProdForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const p = editingProduct;
  const isEdit = !!p;
  const errP = $("#prProdFormErr");
  errP.classList.add("hidden"); errP.textContent = "";
  const fd = new FormData(e.currentTarget);
  const name = String(fd.get("name") || "").trim();
  if (!name) { errP.textContent = "El nombre es requerido."; errP.classList.remove("hidden"); return; }
  const body = {
    name: name, description: String(fd.get("description") || "").trim(),
    code: String(fd.get("code") || "").trim(), type: String(fd.get("type") || "product"),
    category_id: String(fd.get("category_id") || ""), unit_id: String(fd.get("unit_id") || ""),
  };
  if (isEdit) { body.active = $("#prProdActive").checked; body.base_updated_at = p.updated_at; }
  const saveBtn = $("#btnSaveProdSheet");
  const detailWasOpen = !$("#prodDetailSheet").classList.contains("hidden");
  ERP.setBtnLoading(saveBtn, true, "Guardando…");
  try {
    const res = await api(isEdit ? "/erp/api/products/" + p.id : "/erp/api/products",
                          {method: isEdit ? "PATCH" : "POST", body: body});
    const pid = isEdit ? p.id : (res.product || {}).id;
    try {
      if (pid) await syncFormImages(pid);
    } catch (imgErr) {
      try {
        const fresh = (await api("/erp/api/products/" + pid)).product;
        editingProduct = fresh;
        $("#prodFormTitle").textContent = "Editar producto";
        $("#prProdActiveRow").classList.remove("hidden");
        $("#prProdActive").checked = !!fresh.active;
        loadFormImagesFrom(fresh);
        saveBtn.textContent = "Guardar";
      } catch (ignore) {}
      ERP.setBtnLoading(saveBtn, false);
      errP.textContent = "El producto se guardó, pero no se pudieron guardar todas las imágenes: "
        + (imgErr && imgErr.message ? imgErr.message : String(imgErr));
      errP.classList.remove("hidden");
      return;
    }
    ERP.setBtnLoading(saveBtn, false);
    closeSheet("prodFormSheet");
    toast(isEdit ? "Producto actualizado." : "Producto creado.");
    lookupsLoaded = false;
    await loadProducts();
    if (pid && (!isEdit || detailWasOpen)) {
      if (!isEdit) { openProductDetail(pid).catch(() => {}); }
      else { await openProductDetail(pid); }
    }
  } catch (err) {
    ERP.setBtnLoading(saveBtn, false);
    errP.textContent = err && err.message ? err.message : String(err);
    errP.classList.remove("hidden");
  }
});
$("#btnNewCategory").addEventListener("click", () => openCategoryModal(null).catch(prErr));
$("#btnNewUnit").addEventListener("click", () => openUnitModal(null).catch(prErr));
$("#btnNewPriceList").addEventListener("click", () => openPriceListModal(null).catch(prErr));
$("#btnConvert").addEventListener("click", () => { runConversion(); });

(async function initProductos() {
  try {
    const r = await api("/erp/api/me");
    me = r.user; currency = r.currency || "RD$";
    isAdmin = !!(me && (me.role === "admin" || me.is_super));
    if (me) $("#btnAvatar").textContent = ((me.name || me.username || "?").trim().charAt(0) || "?").toUpperCase();
  } catch (e) {
    location.href = "/erp/"; return;
  }
  document.querySelectorAll(".pr-admin").forEach((el) => el.classList.toggle("hidden", !isAdmin));
  if (ERP.paginator) {
    prodPager = ERP.paginator($("#prodPager"), {
      page: 1, total: 0, pageSize: PD_LIMIT,
      onChange: (p) => { prodPage = p; loadProducts().catch(prErr); },
    });
  }
  ERP.initModuleTabs({
    tabs: [
      {id: "productos", label: "Productos", icon: "file"},
      {id: "categorias", label: "Categorías", icon: "list"},
      {id: "unidades", label: "Unidades", icon: "ruler"},
      {id: "listas", label: "Listas", icon: "receipt"},
    ],
    onTab: (id) => {
      if (!tabReady || currentTab !== id) { tabReady = true; currentTab = id; syncProductFab(); loadTab(id).catch(prErr); }
      else syncProductFab();
    },
  });
  const accion = new URLSearchParams(location.search).get("accion") || "";
  if (accion === "nuevo") setTimeout(() => {
    const trigger = ($("#btnNewProduct") && $("#btnNewProduct").getClientRects().length) ? $("#btnNewProduct") : $("#btnFabProduct");
    if (trigger && trigger.getClientRects().length) trigger.click(); else openProductModal(null).catch(prErr);
  }, 350);
  else if (accion === "categorias") setTimeout(() => ERP.setActiveTab && ERP.setActiveTab("categorias"), 150);
  else if (accion === "unidades") setTimeout(() => ERP.setActiveTab && ERP.setActiveTab("unidades"), 150);
  else if (accion === "listas") setTimeout(() => ERP.setActiveTab && ERP.setActiveTab("listas"), 150);
})();
window.__erpMount = () => { loadTab(currentTab || "productos").catch(() => {}); };
