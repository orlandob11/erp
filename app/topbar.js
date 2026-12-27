/* Topbar compartida de modulos ERP (ver topbar.css).
   Renderiza, en cada <header class="topbar" data-erp-topbar data-title="...">,
   el mismo markup para todos los modulos: Inicio, titulo, Actualizar y avatar.
   Conserva los ids btnHome/btnRefresh/btnAvatar/modTitle para que el script
   de cada modulo siga bindeando sus acciones (refresh propio, inicial del avatar).
   Se ejecuta al cargar (los scripts van al final del body, el header ya existe). */
(function () {
  "use strict";
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  var HOME_ICON = '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><rect x="3" y="3" width="8" height="8" rx="2.2" fill="currentColor"/><rect x="13" y="3" width="8" height="8" rx="2.2" fill="currentColor" opacity=".65"/><rect x="3" y="13" width="8" height="8" rx="2.2" fill="currentColor" opacity=".65"/><rect x="13" y="13" width="8" height="8" rx="2.2" fill="currentColor"/></svg>';
  var REFRESH_ICON = '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a9 9 0 1 1-9-9c2.5 0 4.8 1 6.4 2.6L21 8"/><path d="M21 3v5h-5"/></svg>';
  /* Re-ejecutable: en el SPA cada modulo entrante trae su propio placeholder y
     esta funcion renderiza solo los aun no renderizados (bandera por elemento). */
  function renderTopbars() {
    var hosts = document.querySelectorAll("[data-erp-topbar]");
    for (var i = 0; i < hosts.length; i++) {
      var h = hosts[i];
      if (h.getAttribute("data-erp-topbar-rendered")) continue;
      h.setAttribute("data-erp-topbar-rendered", "1");
      var title = h.getAttribute("data-title") || (document.title || "").replace(/\s*—\s*ERP\s*$/, "") || "ERP";
      h.innerHTML =
        '<a id="btnHome" class="home-btn" href="/erp/" title="Volver al inicio del ERP" aria-label="Volver al inicio">' + HOME_ICON + "<span>Inicio</span></a>" +
        '<span class="mod-title-text" id="modTitle">' + esc(title) + "</span>" +
        '<span class="spacer"></span>' +
        '<button type="button" id="btnRefresh" class="icon-btn" title="Actualizar" aria-label="Actualizar">' + REFRESH_ICON + "</button>" +
        '<a id="btnAvatar" class="avatar" href="/erp/?view=cuenta" title="Mi cuenta" aria-label="Mi cuenta">?</a>';
    }
  }
  /* Inicial del avatar desde /api/me (una sola vez por documento, cacheada):
     el placeholder "?" solo debe verse mientras llega la respuesta. Cada
     modulo puede seguir seteandola a su manera; esto es la red de seguridad
     para que ningun modulo la deje en "?" (p. ej. si no desenvuelve .user). */
  var _mePromise = null;
  function fillAvatars() {
    /* cache compartida en window.ERP: este script se re-ejecuta en cada
       montaje SPA y no debe repetir el /api/me en cada navegacion. */
    var store = window.ERP = window.ERP || {};
    if (!store._avatarPromise) {
      store._avatarPromise = (typeof fetch === "function")
        ? fetch("/erp/api/me", {headers: {"X-ERP-Request": "1"}, credentials: "same-origin"})
            .then(function (r) { return r.ok ? r.json() : null; })
            .catch(function () { return null; })
        : Promise.resolve(null);
    }
    _mePromise = store._avatarPromise;
    return _mePromise.then(function (r) {
      var u = r && (r.user || r);
      var initial = u ? (((u.name || u.username || "?").trim().charAt(0)) || "?").toUpperCase() : "?";
      document.querySelectorAll('[id="btnAvatar"]').forEach(function (el) { el.textContent = initial; });
    });
  }
  var _renderTopbars = renderTopbars;
  renderTopbars = function () { _renderTopbars(); fillAvatars(); };
  window.ERP = window.ERP || {};
  window.ERP.renderTopbars = renderTopbars;
  window.ERP.fillAvatars = fillAvatars;
  renderTopbars();
})();
