/* Render aislado de la demo. El ancho del iframe es el viewport real, por eso
   @media de los módulos responde de verdad (no es un max-width decorativo). */
(function () {
  "use strict";
  ["btnAIChatFloat", "aiChatSheet"].forEach((id) => { const el = document.getElementById(id); if (el) el.remove(); });
  const root = document.getElementById("frameRoot");
  let cleanups = [], lastMessage = null;
  function cleanup() {
    cleanups.splice(0).forEach((fn) => { try { fn(); } catch (e) { console.error(e); } });
    if (ERP._layers) ERP._layers.closeAll();
    if (ERP.closePopover) ERP.closePopover();
    root.innerHTML = "";
    ["--dur", "--ease-out", "--motion-intensity"].forEach((p) => root.style.removeProperty(p));
  }
  function height() {
    /* Medir el contenido real, nunca documentElement.scrollHeight (incluye el
       alto del propio iframe y realimentaba el bucle hasta el tope de 760px). */
    const bodyStyle = getComputedStyle(document.body);
    const pad = (parseFloat(bodyStyle.paddingTop) || 0) + (parseFloat(bodyStyle.paddingBottom) || 0);
    const content = Math.max(root.scrollHeight, root.getBoundingClientRect().height, 0);
    parent.postMessage({type: "lab-frame-height", height: Math.ceil(content + pad + 2)}, location.origin);
  }
  function mountOne(demo, cfg, host) {
    host.innerHTML = demo.render(cfg);
    const ctx = {clean: (fn) => { if (typeof fn === "function") cleanups.push(fn); }, delay: (ms, fn) => { const t = setTimeout(fn, ms); cleanups.push(() => clearTimeout(t)); return t; }};
    if (demo.mount) {
      const result = demo.mount(host, cfg, ctx);
      if (typeof result === "function") cleanups.push(result);
    }
  }
  function render(message) {
    lastMessage = message;
    const demo = LAB.byId(message.id);
    if (!demo) { root.innerHTML = '<div class="empty">Componente no encontrado.</div>'; return; }
    cleanup();
    const cfg = Object.assign(LAB.defaults(demo), message.cfg || {});
    document.documentElement.dataset.density = cfg._density || "comfortable";
    if (demo.id === "catalog" && demo.category === "motion") {
      root.style.setProperty("--dur", (+cfg.duration || .25) + "s");
      root.style.setProperty("--ease-out", cfg.easing || "cubic-bezier(.22,.9,.32,1)");
      root.style.setProperty("--motion-intensity", String(+cfg.intensity || 1));
    }
    try {
      if (cfg._compare && demo.variants && demo.variants.length) {
        const grid = document.createElement("div"); grid.className = "demo-compare-grid"; root.appendChild(grid);
        demo.variants.forEach((variant) => {
          const section = document.createElement("section"); section.className = "demo-compare-item";
          const title = document.createElement("h3"); title.textContent = variant.label; section.appendChild(title);
          const host = document.createElement("div"); section.appendChild(host); grid.appendChild(section);
          mountOne(demo, Object.assign({}, cfg, variant.values, {_compare: false}), host);
        });
      } else {
        const host = document.createElement("div"); host.className = "demo-mount"; root.appendChild(host);
        mountOne(demo, cfg, host);
      }
    } catch (e) {
      console.error(e);
      root.innerHTML = '<div class="banner error" role="alert" data-lab-error>Error al montar la demostración: ' + esc(e.message) + "</div>";
      parent.postMessage({type: "lab-frame-error", message: e.message}, location.origin);
    }
    requestAnimationFrame(height); setTimeout(height, 100);
  }
  window.addEventListener("message", (e) => {
    if (e.origin !== location.origin || !e.data || typeof e.data !== "object") return;
    if (e.data.type === "lab-render") render(e.data);
    else if (e.data.type === "lab-suspend") { cleanup(); if (lastMessage) render(lastMessage); }
  });
  if (window.ResizeObserver) { const ro = new ResizeObserver(height); ro.observe(root); }
  window.addEventListener("resize", height);
  /* Bandera para que el shell pueda detectar un frame ya cargado aunque su
     evento load/mensaje ready haya ocurrido antes de registrar el listener. */
  window.__LAB_READY = true;
  parent.postMessage({type: "lab-frame-ready"}, location.origin);
  height();
})();
