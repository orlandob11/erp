/* Shell del laboratorio: estado de navegacion/configuracion y comunicacion con
   el frame. Se carga una sola vez tambien al montarlo por SPA. */
(function () {
  "use strict";
  const $id = (id) => document.getElementById(id), frame = $id("labFrame");
  const store = {
    get(key, fallback) { try { const v = JSON.parse(localStorage.getItem(key)); return v == null ? fallback : v; } catch (e) { return fallback; } },
    set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) {} },
  };
  const state = {
    id: "", cfg: {}, special: "all", favorites: new Set(store.get("erp-lab-favorites", [])), recents: store.get("erp-lab-recents", []),
    frameReady: false, compare: false, configOpen: true, codeOpen: false, expanded: false,
  };
  const hashId = () => { const h = location.hash.replace(/^#(?:c=)?/, ""); return LAB.byId(h) ? h : ""; };
  const demo = () => LAB.byId(state.id) || LAB.list[0];
  const category = (d) => LAB.categories.find((c) => c.id === d.category) || {label: d.category};
  const escText = (s) => String(s == null ? "" : s);
  function toastParent(msg, error) { if (window.toast) toast(msg, !!error); }

  function navItem(d) {
    const b = document.createElement("button"); b.type = "button"; b.className = "lab-nav-item" + (d.id === state.id ? " active" : "");
    b.dataset.component = d.id; b.innerHTML = '<span></span>' + (state.favorites.has(d.id) ? '<span class="lab-nav-star" aria-label="Favorito">★</span>' : "");
    b.firstChild.textContent = d.title; b.setAttribute("aria-current", d.id === state.id ? "page" : "false");
    b.addEventListener("click", () => select(d.id)); return b;
  }
  function visibleDemos() {
    const needle = $id("labSearch").value.trim().toLowerCase();
    return LAB.list.filter((d) => (state.special !== "favorites" || state.favorites.has(d.id)) && (!needle || (d.title + " " + d.description + " " + d.category + " " + d.api).toLowerCase().includes(needle)));
  }
  function renderNav() {
    const nav = $id("labNav"); nav.innerHTML = "";
    const rows = visibleDemos(), searching = !!$id("labSearch").value.trim() || state.special === "favorites";
    $id("labCount").textContent = LAB.list.length; $id("labFavCount").textContent = state.favorites.size;
    if (!rows.length) { nav.innerHTML = '<div class="empty">Sin componentes para este filtro.</div>'; return; }
    LAB.categories.forEach((cat) => {
      const components = rows.filter((d) => d.category === cat.id); if (!components.length) return;
      const section = document.createElement("section"); section.className = "lab-cat" + (searching || cat.id === demo().category ? "" : " closed");
      const toggle = document.createElement("button"); toggle.type = "button"; toggle.className = "lab-cat-toggle"; toggle.setAttribute("aria-expanded", String(!section.classList.contains("closed")));
      toggle.innerHTML = '<span class="lab-cat-caret">⌄</span><span>' + cat.icon + " " + cat.label + '</span><span class="lab-cat-count">' + components.length + "</span>";
      toggle.addEventListener("click", () => { section.classList.toggle("closed"); toggle.setAttribute("aria-expanded", String(!section.classList.contains("closed"))); });
      const items = document.createElement("div"); items.className = "lab-cat-items"; components.forEach((d) => items.appendChild(navItem(d)));
      section.appendChild(toggle); section.appendChild(items); nav.appendChild(section);
    });
    const recent = $id("labRecents"); recent.innerHTML = "";
    if (!state.recents.length) recent.innerHTML = '<p class="hint">Aún no abres componentes.</p>';
    else state.recents.forEach((id) => { const d = LAB.byId(id); if (!d) return; const b = document.createElement("button"); b.type = "button"; b.className = "lab-recent"; b.textContent = d.title; b.addEventListener("click", () => select(id)); recent.appendChild(b); });
  }
  function updateFavorite() {
    const on = state.favorites.has(state.id), b = $id("labFavorite");
    b.textContent = on ? "★" : "☆"; b.setAttribute("aria-pressed", String(on)); b.setAttribute("aria-label", on ? "Quitar de favoritos" : "Agregar a favoritos");
  }
  function renderDocs() {
    const d = demo();
    $id("labCategory").textContent = category(d).label; $id("labTitle").textContent = d.title; $id("labMobileTitle").textContent = d.title;
    $id("labDescription").textContent = d.description; $id("labStatus").textContent = d.status; $id("labDecision").textContent = d.decision;
    $id("labApi").textContent = d.api; $id("labVariants").textContent = d.variantsText; $id("labStates").textContent = d.statesText;
    $id("labResponsive").textContent = d.responsive; $id("labA11y").textContent = d.a11y; $id("labLimitations").textContent = d.limitations;
    const props = $id("labProps"); props.innerHTML = "";
    (d.props.length ? d.props : [{name: "Sin props externas", description: "Configura y ejecuta los controles directamente en la vista previa."}]).forEach((p) => { const dt = document.createElement("dt"); dt.textContent = p.name; const dd = document.createElement("dd"); dd.textContent = p.description; props.appendChild(dt); props.appendChild(dd); });
    const compare = $id("labCompare"); compare.disabled = !d.variants || !d.variants.length; compare.title = compare.disabled ? "Este componente no tiene variantes comparables en paralelo." : "Comparar variantes con la misma configuración";
    compare.setAttribute("aria-pressed", String(state.compare && !compare.disabled));
    updateFavorite(); updateCode();
  }
  function updateCode() { $id("labCodeText").textContent = LAB.code(demo(), state.cfg); }
  function renderConfig() {
    const d = demo(), box = $id("labConfigFields"); box.innerHTML = ""; $id("labNoConfig").classList.toggle("hidden", !!d.config.length);
    d.config.forEach((f) => {
      const label = document.createElement("label"); label.textContent = f.label;
      if (f.type === "boolean") {
        label.className = "check-row";
        const input = document.createElement("input"); input.type = "checkbox"; input.checked = !!state.cfg[f.key]; input.dataset.config = f.key;
        input.addEventListener("change", () => change(f.key, input.checked)); label.appendChild(input);
        const span = document.createElement("span"); span.textContent = f.label; label.appendChild(span); label.firstChild.textContent = "";
      } else if (f.type === "select") {
        const select = document.createElement("select"); select.dataset.config = f.key; select.setAttribute("aria-label", f.label);
        (f.options || []).forEach((o) => { const opt = document.createElement("option"); opt.value = o.value; opt.textContent = o.label; opt.selected = String(o.value) === String(state.cfg[f.key]); select.appendChild(opt); });
        select.addEventListener("change", () => change(f.key, select.value)); label.appendChild(select);
      } else {
        const input = document.createElement("input"); input.type = f.type === "number" ? "number" : "text"; input.value = state.cfg[f.key] == null ? "" : state.cfg[f.key]; input.dataset.config = f.key;
        if (f.min !== undefined) input.min = f.min; if (f.max !== undefined) input.max = f.max; if (f.step !== undefined) input.step = f.step;
        let timer; input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => change(f.key, f.type === "number" ? Number(input.value) : input.value), 180); });
        label.appendChild(input);
      }
      box.appendChild(label);
    });
  }
  function change(key, value) { state.cfg[key] = value; updateCode(); send(); }
  function payload() { return {type: "lab-render", id: state.id, cfg: Object.assign({}, state.cfg, {_compare: state.compare, _density: $id("labDensity").value})}; }
  function send() { if (state.frameReady) frame.contentWindow.postMessage(payload(), location.origin); }
  function select(id, replace) {
    if (!LAB.byId(id)) return;
    state.id = id; state.cfg = LAB.defaults(demo()); state.compare = false;
    state.recents = [id].concat(state.recents.filter((x) => x !== id)).slice(0, 6); store.set("erp-lab-recents", state.recents);
    if (replace !== false) history.replaceState(null, "", "#c=" + id);
    renderNav(); renderDocs(); renderConfig(); send();
    if (innerWidth <= 900) { $id("labSidebar").classList.remove("open"); $id("labNavToggle").setAttribute("aria-expanded", "false"); }
  }
  function reset() { state.cfg = LAB.defaults(demo()); state.compare = false; renderDocs(); renderConfig(); send(); toastParent("Demostración restablecida"); }
  function expanded(on) {
    state.expanded = on; $id("labPreviewWrap").classList.toggle("is-expanded", on); $id("labExpandClose").classList.toggle("hidden", !on);
    $id("labExpand").setAttribute("aria-pressed", String(on)); document.body.classList.toggle("erp-modal-open", on);
    if (on) $id("labExpandClose").focus(); else $id("labExpand").focus();
  }
  function configVisible(on) {
    state.configOpen = on; $id("labConfig").classList.toggle("hidden", !on); document.querySelector(".lab-main-grid").classList.toggle("config-hidden", !on);
    $id("labConfigToggle").setAttribute("aria-pressed", String(on));
  }
  $id("labSearch").addEventListener("input", renderNav);
  $id("labSearch").addEventListener("keydown", (e) => { if (e.key === "Enter") { const first = visibleDemos()[0]; if (first) select(first.id); } });
  document.querySelectorAll("[data-special]").forEach((b) => b.addEventListener("click", () => { state.special = b.dataset.special; document.querySelectorAll("[data-special]").forEach((x) => x.classList.toggle("active", x === b)); renderNav(); }));
  $id("labFavorite").addEventListener("click", () => { if (state.favorites.has(state.id)) state.favorites.delete(state.id); else state.favorites.add(state.id); store.set("erp-lab-favorites", Array.from(state.favorites)); renderNav(); updateFavorite(); });
  $id("labViewport").addEventListener("change", (e) => { const v = e.target.value; frame.style.width = v ? v + "px" : "100%"; $id("labViewportOut").textContent = v ? v + "px · media queries reales" : "100% del espacio disponible"; });
  $id("labDensity").addEventListener("change", send);
  $id("labCompare").addEventListener("click", () => { state.compare = !state.compare; renderDocs(); send(); });
  $id("labCode").addEventListener("click", () => { state.codeOpen = !state.codeOpen; $id("labCodePanel").classList.toggle("hidden", !state.codeOpen); $id("labCode").setAttribute("aria-pressed", String(state.codeOpen)); });
  $id("labCopyCode").addEventListener("click", async () => { const code = $id("labCodeText").textContent; try { await navigator.clipboard.writeText(code); toastParent("Código copiado"); } catch (e) { const range = document.createRange(); range.selectNodeContents($id("labCodeText")); const sel = getSelection(); sel.removeAllRanges(); sel.addRange(range); toastParent("Código seleccionado para copiar"); } });
  $id("labReset").addEventListener("click", reset); $id("labConfigReset").addEventListener("click", reset);
  $id("labExpand").addEventListener("click", () => expanded(!state.expanded)); $id("labExpandClose").addEventListener("click", () => expanded(false));
  $id("labConfigToggle").addEventListener("click", () => configVisible(!state.configOpen)); $id("labConfigClose").addEventListener("click", () => configVisible(false));
  const closeNav = () => { $id("labSidebar").classList.remove("open"); $id("labNavToggle").setAttribute("aria-expanded", "false"); };
  $id("labNavToggle").addEventListener("click", () => { const open = $id("labSidebar").classList.toggle("open"); $id("labNavToggle").setAttribute("aria-expanded", String(open)); });
  $id("labNavClose").addEventListener("click", () => { closeNav(); $id("labNavToggle").focus(); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.expanded) { e.preventDefault(); expanded(false); }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); $id("labSearch").focus(); }
    if (e.key === "Escape" && $id("labSidebar").classList.contains("open")) { closeNav(); $id("labNavToggle").focus(); }
  });
  window.addEventListener("message", (e) => {
    if (e.origin !== location.origin || e.source !== frame.contentWindow || !e.data) return;
    if (e.data.type === "lab-frame-ready") { state.frameReady = true; send(); }
    else if (e.data.type === "lab-frame-height") { frame.style.height = Math.max(380, Math.min(760, e.data.height + 4)) + "px"; }
    else if (e.data.type === "lab-frame-error") { $id("labDescription").textContent = "Error de demostración: " + e.data.message; }
  });
  /* Handshake tolerante a orden de carga (Safari/WebKit puede cargar el
     iframe antes de que este script registre load/message). */
  function checkFrameReady() {
    try {
      if (frame.contentWindow && frame.contentWindow.__LAB_READY) { state.frameReady = true; send(); }
    } catch (e) { /* noop */ }
  }
  frame.addEventListener("load", checkFrameReady);
  setTimeout(checkFrameReady, 0);
  setTimeout(checkFrameReady, 250);
  window.addEventListener("load", checkFrameReady);
  window.addEventListener("hashchange", () => { const id = hashId(); if (id && id !== state.id) select(id, false); });
  window.addEventListener("erp:viewhide", () => { if (state.expanded) expanded(false); if (state.frameReady) frame.contentWindow.postMessage({type: "lab-suspend"}, location.origin); });
  select(hashId() || "button", false);
})();
