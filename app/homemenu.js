/* Menu emergente de iconos del Home (long-press), compartido del core.
   Estilos: .shortcut-menu/.sc-* en app/kit.css.
   API:
     ERP.showShortcutMenu(module, x, y, opts)
       module: {id,name,icon,url,shortcuts:[{label,icon,url}]}
       opts: {showDisable, onDisable(module), extraItems:[{label,icon,href|action}]}
     ERP.closeShortcutMenu()
     ERP.bindHomeMenu(gridEl, {resolve(id), editing(), prefetch(m), menuFor(m), onTileClick(tile), tileSelector})
   Las opciones son dinamicas por modulo: el core construye los items desde
   los shortcuts del manifiesto del modulo (+ Abrir y extras que pase la pagina). */
(function () {
  "use strict";
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function iconOf(name) {
    if (window.icon && window.ICONS && window.ICONS[name]) return window.icon(name);
    if (window.icon) return window.icon(name);
    return esc(name || "•");
  }
  function menuEl() {
    var m = document.getElementById("shortcutMenu");
    if (!m) {
      m = document.createElement("div");
      m.id = "shortcutMenu";
      m.className = "shortcut-menu hidden";
      m.setAttribute("role", "menu");
      document.body.appendChild(m);
    }
    return m;
  }
  function closeShortcutMenu() {
    var menu = document.getElementById("shortcutMenu");
    if (menu) { menu.classList.add("hidden"); menu.innerHTML = ""; }
    var lp = document.querySelectorAll(".longpressing");
    for (var i = 0; i < lp.length; i++) lp[i].classList.remove("longpressing");
  }
  function showShortcutMenu(module, x, y, opts) {
    if (!module) return null;
    opts = opts || {};
    var menu = menuEl();
    var items = "";
    if (module.url) {
      items += '<a class="sc-item" href="' + esc(module.url) + '" role="menuitem"><span class="sc-ico">' + iconOf("folder-open") + "</span><span>Abrir módulo</span></a>";
    }
    (module.shortcuts || []).forEach(function (s) {
      items += '<a class="sc-item" href="' + esc(s.url) + '" role="menuitem"><span class="sc-ico">' + iconOf(s.icon) + "</span><span>" + esc(s.label) + "</span></a>";
    });
    (opts.extraItems || []).forEach(function (it, idx) {
      if (it.divider) { items += '<div class="sc-divider"></div>'; return; }
      if (it.href) {
        items += '<a class="sc-item" href="' + esc(it.href) + '" role="menuitem"><span class="sc-ico">' + iconOf(it.icon) + "</span><span>" + esc(it.label) + "</span></a>";
      } else {
        items += '<button type="button" class="sc-item" data-home-action="' + idx + '" role="menuitem"><span class="sc-ico">' + iconOf(it.icon) + "</span><span>" + esc(it.label) + "</span></button>";
      }
    });
    if (opts.showDisable) {
      items += '<div class="sc-divider"></div><button type="button" class="sc-item danger" data-sc-disable="' + esc(module.id) + '" role="menuitem"><span class="sc-ico">' + iconOf("power") + '</span><span>Desactivar módulo</span></button>';
    }
    menu.innerHTML =
      '<div class="sc-head"><img src="' + esc(module.icon || "") + '" alt=""><span>' + esc(module.name || "") + "</span></div>" + items;
    menu.classList.remove("hidden");
    var w = menu.offsetWidth || 260, hgt = menu.offsetHeight || 160;
    var left = Math.max(8, Math.min(x, window.innerWidth - w - 8));
    var top = y + 8;
    if (top + hgt > window.innerHeight - 8) top = Math.max(8, y - hgt - 8);
    menu.style.left = left + "px";
    menu.style.top = top + "px";
    var dis = menu.querySelector("[data-sc-disable]");
    if (dis) dis.addEventListener("click", function () {
      closeShortcutMenu();
      if (opts.onDisable) opts.onDisable(module);
    });
    menu.querySelectorAll("[data-home-action]").forEach(function (b) {
      b.addEventListener("click", function () {
        var it = (opts.extraItems || [])[+b.dataset.homeAction];
        closeShortcutMenu();
        if (it && it.action) it.action(module);
      });
    });
    return menu;
  }
  function bindHomeMenu(grid, opts) {
    if (!grid || grid.dataset.homeMenuBound) return;
    grid.dataset.homeMenuBound = "1";
    opts = opts || {};
    var tileSel = opts.tileSelector || "[data-module]";
    var lpTimer = null, lpFired = false, lpTile = null, lpStartX = 0, lpStartY = 0;
    function clearLP() {
      if (lpTimer) { clearTimeout(lpTimer); lpTimer = null; }
      if (lpTile) lpTile.classList.remove("longpressing");
    }
    function openFor(tile, x, y) {
      var m = opts.resolve ? opts.resolve(tile.dataset.module) : null;
      if (!m) return;
      showShortcutMenu(m, x, y, opts.menuFor ? opts.menuFor(m) : {});
    }
    grid.addEventListener("pointerdown", function (e) {
      if (opts.editing && opts.editing()) return;
      var tile = e.target.closest(tileSel);
      if (!tile) return;
      if (opts.prefetch) { try { opts.prefetch(opts.resolve ? opts.resolve(tile.dataset.module) : null); } catch (err) { /* noop */ } }
      lpFired = false; lpTile = tile; lpStartX = e.clientX; lpStartY = e.clientY;
      tile.classList.add("longpressing");
      lpTimer = setTimeout(function () {
        lpTimer = null; lpFired = true;
        tile.classList.remove("longpressing");
        try { if (navigator.vibrate) navigator.vibrate(10); } catch (err) { /* noop */ }
        var r = tile.getBoundingClientRect();
        openFor(tile, r.left, r.bottom);
      }, 480);
    });
    grid.addEventListener("pointermove", function (e) {
      if (!lpTimer) return;
      if (Math.hypot(e.clientX - lpStartX, e.clientY - lpStartY) > 12) clearLP();
    });
    grid.addEventListener("pointerup", clearLP);
    grid.addEventListener("pointercancel", clearLP);
    grid.addEventListener("pointerleave", clearLP);
    grid.addEventListener("click", function (e) {
      if (lpFired) { e.preventDefault(); e.stopPropagation(); }
    }, true);
    grid.addEventListener("click", function (e) {
      if (opts.editing && opts.editing()) return;
      if (lpFired) { lpFired = false; return; }
      var tile = e.target.closest(tileSel);
      if (tile && opts.onTileClick) opts.onTileClick(tile);
    });
    grid.addEventListener("contextmenu", function (e) {
      var tile = e.target.closest(tileSel);
      if (!tile) return;
      e.preventDefault();
      clearLP();
      openFor(tile, e.clientX || tile.getBoundingClientRect().left, e.clientY || tile.getBoundingClientRect().bottom);
    });
    document.addEventListener("pointerdown", function (e) {
      var menu = document.getElementById("shortcutMenu");
      if (menu && !menu.classList.contains("hidden") && !menu.contains(e.target) && !e.target.closest(tileSel)) closeShortcutMenu();
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") closeShortcutMenu();
    });
  }
  window.ERP = window.ERP || {};
  window.ERP.showShortcutMenu = showShortcutMenu;
  window.ERP.closeShortcutMenu = closeShortcutMenu;
  window.ERP.bindHomeMenu = bindHomeMenu;
})();
