/* Tab-bar inferior compartida de modulos ERP (ver tabbar.css).
   El core renderiza los botones; cada modulo declara su contenido:
     ERP.setModuleTabs([{id,label,icon,...extra}], activeId, onSelect)
   - onSelect(tab) es opcional: si el modulo ya maneja sus clicks
     (initModuleTabs propio), no se pasa y el core solo renderiza.
   - ERP.setActiveModuleTab(id) re-renderiza marcando otro tab activo.
   Los iconos salen de window.icon del modulo (kit de cada pagina).
   Un solo listener delegado de click para todas las paginas.

   Efecto lens (estilo iOS): una pastilla de cristal (.tab-lens) marca el tab
   activo; al arrastrar sobre la barra la lupa sigue el puntero, magnifica el
   icono del tab mas cercano y al soltar hace snap con spring sobre ese tab,
   disparando su click sintetico (mismo flujo que un tap: listeners del
   modulo + onSelect). Sin arrastre, el comportamiento es el click normal. */
(function () {
  "use strict";
  /* Estado POR VISTA (clave: el elemento de su barra): con varias vistas SPA
     cacheadas, un singleton global haria que los clicks de un modulo resolvieran
     contra los tabs del ultimo modulo montado (tabbar muerta al volver). */
  var stateByBar = new WeakMap();
  var fallbackState = { items: [], active: null, onSelect: null, cfg: null };
  function stateFor(bar) {
    if (!bar) return fallbackState;
    var st = stateByBar.get(bar);
    if (!st) { st = { items: [], active: null, onSelect: null, cfg: null }; stateByBar.set(bar, st); }
    return st;
  }
  function rootFor(bar) {
    var c = bar && bar.closest ? bar.closest("[data-spa-view]") : null;
    return c || activeRoot();
  }
  var lens = null;
  var drag = null; /* {pointerId, startX, captured, downId} */
  var ignoreClick = null; /* {id, until} click nativo tras un arrastre (red de seguridad) */
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function barEl() {
    /* Con varias vistas cacheadas hay un #moduleTabbar por modulo (ids duplicados):
       se renderiza siempre en el de la vista visible, nunca en uno oculto. */
    var bars = document.querySelectorAll("#moduleTabbar");
    if (!bars.length) return document.getElementById("moduleTabbar");
    if (bars.length === 1) return bars[0];
    for (var i = 0; i < bars.length; i++) {
      var c = bars[i].closest ? bars[i].closest("[data-spa-view]") : null;
      if (!c || c.style.display !== "none") return bars[i];
    }
    return bars[0];
  }
  function ensureLens(bar) {
    if (!lens) {
      lens = document.createElement("span");
      lens.className = "tab-lens";
      lens.setAttribute("aria-hidden", "true");
    }
    if (lens.parentNode !== bar) bar.insertBefore(lens, bar.firstChild);
    bar.classList.add("has-lens");
  }
  function placeLens(animate) {
    var bar = barEl();
    if (!bar || !lens || lens.parentNode !== bar) return;
    var btn = bar.querySelector(".nav-btn.active") || bar.querySelector(".nav-btn");
    if (!btn) { lens.style.width = "0px"; return; }
    if (!animate) lens.style.transition = "none";
    lens.style.width = btn.offsetWidth + "px";
    lens.style.transform = "translateX(" + btn.offsetLeft + "px)";
    if (!animate) { void lens.offsetWidth; lens.style.transition = ""; }
  }
  function render() { renderBar(barEl()); }
  function parentTabId(bar, id) {
    var state = stateFor(bar);
    for (var i = 0; i < state.items.length; i++) {
      var t = state.items[i];
      if (t.id === id && t.parent) return t.parent;
    }
    return id;
  }
  function renderBar(bar) {
    if (!bar) return;
    var state = stateFor(bar);
    bar.classList.toggle("hidden", !state.items.length);
    var iconFn = window.icon;
    var activeId = parentTabId(bar, state.active);
    var visible = state.items.filter(function (t) { return !t.hidden; });
    bar.innerHTML = visible.map(function (t) {
      var active = t.id === activeId;
      var pop = t.ariaHaspopup ? ' aria-haspopup="' + esc(t.ariaHaspopup) + '" aria-expanded="false"' : "";
      return '<button type="button" class="nav-btn' + (active ? " active" : "") + '" data-mtab="' + esc(t.id) + '"' +
        (active ? ' aria-current="page"' : "") + pop + '>' +
        '<span class="nav-ico">' + (iconFn ? iconFn(t.icon) : "") + "</span><span>" + esc(t.label) + "</span></button>";
    }).join("");
    if (visible.length) { ensureLens(bar); placeLens(true); }
  }
  function tabBtnAt(bar, clientX) {
    var btns = bar.querySelectorAll(".nav-btn");
    var best = null, bestD = Infinity;
    for (var i = 0; i < btns.length; i++) {
      var r = btns[i].getBoundingClientRect();
      var c = r.left + r.width / 2;
      var d = Math.abs(clientX - c);
      if (d < bestD) { bestD = d; best = btns[i]; }
    }
    return best;
  }
  function markNear(bar, btn) {
    var btns = bar.querySelectorAll(".nav-btn");
    for (var i = 0; i < btns.length; i++) btns[i].classList.toggle("lens-near", btns[i] === btn);
  }
  document.addEventListener("click", function (e) {
    var b = e.target.closest ? e.target.closest("[data-mtab]") : null;
    if (!b) return;
    if (ignoreClick && b.dataset.mtab === ignoreClick.id && Date.now() < ignoreClick.until) { ignoreClick = null; return; }
    var bar = b.closest ? b.closest('[id="moduleTabbar"]') : null;
    var state = stateFor(bar || barEl());
    var t = null;
    for (var i = 0; i < state.items.length; i++) if (state.items[i].id === b.dataset.mtab) { t = state.items[i]; break; }
    if (!t) return;
    state.active = t.id;
    renderBar(bar || barEl());
    if (state.onSelect) state.onSelect(t);
  });
  document.addEventListener("pointerdown", function (e) {
    var b = e.target.closest ? e.target.closest("[data-mtab]") : null;
    if (!b) return;
    var bar = b.closest ? b.closest('[id="moduleTabbar"]') : null;
    if (!bar || !bar.contains(b) || !stateFor(bar).items.length) return;
    drag = { pointerId: e.pointerId, startX: e.clientX, captured: false, downId: b.dataset.mtab };
  });
  document.addEventListener("pointermove", function (e) {
    if (!drag || e.pointerId !== drag.pointerId) return;
    var bar = barEl();
    if (!bar || !lens) return;
    if (!drag.captured && Math.abs(e.clientX - drag.startX) < 7) return;
    if (!drag.captured) {
      drag.captured = true;
      try { bar.setPointerCapture(e.pointerId); } catch (err) { /* noop */ }
      bar.classList.add("dragging");
    }
    var btn = tabBtnAt(bar, e.clientX);
    if (!btn) return;
    var br = bar.getBoundingClientRect();
    var x = e.clientX - br.left;
    lens.style.width = btn.offsetWidth + "px";
    lens.style.transform = "translateX(" + Math.max(0, Math.min(x - btn.offsetWidth / 2, br.width - btn.offsetWidth)) + "px)";
    markNear(bar, btn);
  });
  function endDrag(e, commit) {
    if (!drag || e.pointerId !== drag.pointerId) return;
    var wasDrag = drag.captured;
    var bar = barEl();
    drag = null;
    if (!bar) return;
    bar.classList.remove("dragging");
    var btn = commit ? tabBtnAt(bar, e.clientX) : null;
    markNear(bar, null);
    if (!wasDrag) return;
    if (btn) {
      /* Snap con spring (transicion CSS por defecto) y click sintetico del tab destino:
         reutiliza el flujo normal (listener del modulo + onSelect de este core). */
      lens.style.width = btn.offsetWidth + "px";
      lens.style.transform = "translateX(" + btn.offsetLeft + "px)";
      btn.click();
      /* El click nativo posterior al pointerup (si el navegador lo retargetiza al boton) no debe duplicar la seleccion. */
      ignoreClick = { id: btn.dataset.mtab, until: Date.now() + 400 };
    } else {
      placeLens(true);
    }
  }
  document.addEventListener("pointerup", function (e) { endDrag(e, true); });
  document.addEventListener("pointercancel", function (e) { endDrag(e, false); });
  window.addEventListener("resize", function () { placeLens(false); });
  /* Los paneles/segs se acotan a la vista SPA activa: con vistas cacheadas,
     tocar los de todo el documento esconde los paneles de otros modulos
     (al volver a ese modulo nadie los re-muestra: queda en blanco). */
  function activeRoot() { return (window.ERP && ERP.activeViewEl) || document; }
  function syncSegs(id) {
    var bar = barEl();
    syncSegsIn(activeRoot(), parentTabId(bar, id));
  }
  function syncSegsIn(root, id) {
    var segs = root.querySelectorAll("[data-tab-seg]");
    for (var i = 0; i < segs.length; i++) segs[i].classList.toggle("active", segs[i].dataset.tabSeg === id);
  }
  function setActiveTab(id) { setActiveTabFor(barEl(), id); }
  function setActiveTabFor(bar, id) {
    var state = stateFor(bar);
    state.active = id;
    var root = rootFor(bar);
    var panels = root.querySelectorAll("[data-tab-panel]");
    for (var i = 0; i < panels.length; i++) panels[i].classList.toggle("hidden", panels[i].dataset.tabPanel !== id);
    syncSegsIn(root, parentTabId(bar || barEl(), id));
    renderBar(bar || barEl());
    if (state.cfg && state.cfg.onTab) state.cfg.onTab(id);
    if (state.cfg && state.cfg.onSetTab) state.cfg.onSetTab(id);
  }
  window.ERP = window.ERP || {};
  window.ERP.setModuleTabs = function (items, activeId, onSelect) {
    var bar = barEl();
    var state = stateFor(bar);
    state.items = items || [];
    state.active = activeId || (state.items[0] && state.items[0].id) || null;
    if (onSelect !== undefined) state.onSelect = onSelect;
    renderBar(bar);
  };
  window.ERP.setActiveModuleTab = function (id) {
    var bar = barEl();
    stateFor(bar).active = id;
    syncSegsIn(activeRoot(), parentTabId(bar, id));
    renderBar(bar);
  };
  window.ERP.setActiveTab = setActiveTab;
  /* Estado ARIA de un acceso que abre un panel/dialog (ej. Mas en modulos con
     muchas secciones). Se resuelve sobre la barra visible/activa, nunca sobre
     otra vista SPA cacheada. Los modulos sin tabs con ariaHaspopup no cambian. */
  window.ERP.setModuleTabExpanded = function (id, expanded) {
    var bar = barEl();
    if (!bar) return;
    var btns = bar.querySelectorAll("[data-mtab]");
    for (var i = 0; i < btns.length; i++) {
      if (btns[i].dataset.mtab === id) {
        btns[i].setAttribute("aria-expanded", expanded ? "true" : "false");
        return;
      }
    }
  };
  window.ERP.getActiveTab = function () { return stateFor(barEl()).active; };
  window.ERP.getModuleTabs = function () { return stateFor(barEl()).items; };
  window.ERP.initModuleTabs = function (cfg) {
    var bar = barEl();
    var st = stateFor(bar);
    st.cfg = cfg || {};
    /* Enlaza solo los seg. aun no enlazados: en el SPA cada modulo entrante
       trae los suyos (los de las vistas cacheadas ya quedaron enlazados). El
       click resuelve la barra de SU vista, no la activa global. */
    document.querySelectorAll("[data-tab-seg]").forEach(function (b) {
      if (b.dataset.erpSegBound) return;
      b.dataset.erpSegBound = "1";
      b.addEventListener("click", function () {
        var root = b.closest ? b.closest("[data-spa-view]") : null;
        var sbar = (root && root.querySelector('[id="moduleTabbar"]')) || barEl();
        setActiveTabFor(sbar, b.dataset.tabSeg);
      });
    });
    var first = (st.cfg.tabs && st.cfg.tabs[0]) || null;
    window.ERP.setModuleTabs(st.cfg.tabs || [], first ? first.id : null, function (tab) {
      if (tab.go) tab.go(); else setActiveTab(tab.id);
    });
    if (first) setActiveTab(first.id);
  };
  /* FAB flotante compartido: el modulo solo declara etiqueta/accion/visibilidad. */
  window.ERP.setFab = function (o) {
    o = o || {};
    var fid = o.id || "fab";
    /* Con vistas cacheadas hay un #fab por modulo: resolver en la activa. */
    var rootEl = window.ERP && ERP.activeViewEl;
    var el = rootEl ? rootEl.querySelector('[id="' + fid + '"]') : null;
    if (!el) el = document.getElementById(fid);
    if (!el) return;
    var visible = ("visible" in o) ? o.visible : !!o.action;
    el.classList.toggle("hidden", !visible);
    if (o.label !== undefined) { el.setAttribute("aria-label", o.label); el.title = o.label; }
    if (o.report !== undefined) el.classList.toggle("report", !!o.report);
    if ("action" in o) el.onclick = o.action || null;
  };
  window.ERP.renderModuleTabbar = render;
})();
