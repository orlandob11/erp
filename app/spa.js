/* Navegacion SPA del ERP (shell en el core, sin recarga de pagina).
   Intercepta enlaces internos y clicks de tiles del Home: descarga la pagina
   destino, la monta como vista cacheada (sus scripts se ejecutan una sola vez
   y su CSS propio se activa/desactiva al entrar/salir) y usa History API.
   Las vistas visitadas quedan vivas en el DOM: volver es instantaneo, con su
   scroll y estado. Si algo falla, cae a la navegacion clasica (location.href).
   Las paginas directas (MPA) siguen funcionando igual sin este script. */
(function () {
  "use strict";
  /* Alcance del SPA: solo la app bajo /erp. Fuera de esa ruta (landing en /,
     login clasico) este script no se activa ni intercepta navegaciones. */
  if (location.pathname !== "/erp" && location.pathname.indexOf("/erp/") !== 0) return;
  var MAX_VIEWS = 4;
  var views = new Map(); /* url -> {el, links:[], scroll} en orden de uso */
  var evicted = new Set();
  var currentUrl = location.pathname + location.search;
  var loading = false;
  var SHARED_CSS = ["/erp/app/design-tokens.css", "/erp/app/kit.css", "/erp/app/tabbar.css", "/erp/app/topbar.css"];

  function isShared(href) {
    return SHARED_CSS.some(function (p) { return href.indexOf(p) === 0; });
  }
  function loadingBar(on) {
    var b = document.getElementById("loadingBar");
    if (b) b.classList.toggle("hidden", !on);
  }
  function ensureHostView() {
    var cur = views.get(currentUrl);
    if (cur) return cur;
    var box = document.createElement("div");
    box.setAttribute("data-spa-view", currentUrl);
    document.body.appendChild(box);
    Array.prototype.slice.call(document.body.childNodes).forEach(function (n) {
      /* #erpShellHost (chat/toast/dialogos del kit) vive fuera de las vistas:
         nunca se adopta dentro de un contenedor de modulo. */
      if (n !== box && n.id !== "erpShellHost") box.appendChild(n);
    });
    var ownLinks = Array.prototype.filter.call(
      document.querySelectorAll('head link[rel="stylesheet"]'),
      function (l) { return !isShared(l.getAttribute("href") || ""); });
    cur = { el: box, links: ownLinks, scroll: 0 };
    views.set(currentUrl, cur);
    if (window.ERP) ERP.activeViewEl = cur.el;
    return cur;
  }
  /* Al activar la vista del Home hay que honrar ?view= (avatar -> cuenta):
     su script no se re-ejecuta si ya esta cargado, asi que sin esto la
     navegacion SPA a /erp/?view=cuenta aterriza siempre en Inicio. */
  function applyHomeView(url) {
    try {
      var u = new URL(url, location.href);
      if ((u.pathname === "/erp" || u.pathname === "/erp/") && typeof window.showView === "function") {
        /* El markup del Home trae #mainView oculto y lo muestra enterApp()
           al ejecutarse el script del core; si el script ya estaba cargado
           (host = Home) no se re-ejecuta y la vista queda en blanco (solo el
           fondo). Con sesion activa en este realm, se muestra aqui. */
        var loggedIn = false;
        try { loggedIn = typeof me !== "undefined" && !!me; } catch (e) { /* noop */ }
        if (loggedIn) {
          var root = (window.ERP && ERP.activeViewEl) || document;
          var mv = root.querySelector("#mainView"), av = root.querySelector("#authView");
          if (mv) mv.classList.remove("hidden");
          if (av) av.classList.add("hidden");
        }
        window.showView(u.searchParams.get("view") === "cuenta" ? "cuenta" : "inicio");
      }
    } catch (e) { /* noop */ }
  }
  function setViewActive(url, active) {
    var v = views.get(url);
    if (!v) return;
    v.el.style.display = active ? "" : "none";
    if (!active) {
      /* Aviso a la vista saliente: que detenga trabajo invisible (camara/
         loops de escaneo) que seguiria consumiendo el hilo en segundo plano. */
      try { window.dispatchEvent(new CustomEvent("erp:viewhide", {detail: {url: url}})); } catch (e) { /* noop */ }
    }
    v.links.forEach(function (l) { try { if (l.sheet) l.sheet.disabled = !active; } catch (e) { /* noop */ } });
  }
  function touch(url) {
    var v = views.get(url);
    if (v) { views.delete(url); views.set(url, v); }
  }
  function evictIfNeeded() {
    while (views.size > MAX_VIEWS) {
      var oldest = views.keys().next().value;
      if (oldest === currentUrl) break;
      var v = views.get(oldest);
      if (v) {
        v.links.forEach(function (l) { try { l.sheet.disabled = true; } catch (e) { /* noop */ } l.parentNode && l.parentNode.removeChild(l); });
        v.el.parentNode && v.el.parentNode.removeChild(v.el);
      }
      views.delete(oldest);
      evicted.add(oldest);
    }
  }
  function alreadyLoaded(src) {
    return Array.prototype.some.call(document.querySelectorAll("script[src]"), function (s) {
      return s.getAttribute("src") === src || s.src.indexOf(src.split("?")[0]) >= 0;
    });
  }
  async function spaGo(url, opts) {
    opts = opts || {};
    if (loading) return;
    if (url === currentUrl) return;
    /* Destinos fuera de /erp (landing, externos): navegacion normal completa. */
    try {
      var _p = new URL(url, location.href).pathname;
      if (_p !== "/erp" && _p.indexOf("/erp/") !== 0) { location.href = url; return; }
    } catch (e) { location.href = url; return; }
    if (evicted.has(url)) { location.href = url; return; }
    if (window.ERP && ERP.closeShortcutMenu) ERP.closeShortcutMenu();
    var prev = views.get(currentUrl);
    if (prev) prev.scroll = window.scrollY;
    /* El Home nunca se duplica: si ya hay una vista del Home cacheada (la
       anfitriona o una montada), se reutiliza para cualquier ?view= en vez de
       montar otra sin bindings ni datos del script del core (que no se
       re-ejecuta). Se re-clavea la entrada a la URL pedida. */
    if (!views.has(url)) {
      var _isHome = false;
      try {
        var _hp = new URL(url, location.href).pathname;
        _isHome = (_hp === "/erp" || _hp === "/erp/");
      } catch (e) { /* noop */ }
      if (_isHome) {
        var _foundKey = null;
        views.forEach(function (_v, _k) {
          if (_foundKey !== null) return;
          try {
            var _kp = new URL(_k, location.href).pathname;
            if (_kp === "/erp" || _kp === "/erp/") _foundKey = _k;
          } catch (e) { /* noop */ }
        });
        if (_foundKey !== null) {
          var _hv = views.get(_foundKey);
          setViewActive(currentUrl, false);
          views.delete(_foundKey);
          views.set(url, _hv);
          currentUrl = url;
          setViewActive(url, true);
          if (window.ERP) ERP.activeViewEl = _hv.el;
          if (window.ERP && ERP.moveShellDom) ERP.moveShellDom(_hv.el);
          if (window.ERP && ERP.setupSheetDrag) ERP.setupSheetDrag();
          if (window.ERP && ERP.renderTopbars) ERP.renderTopbars();
          touch(url);
          if (!opts.pop) history.pushState({ spa: url }, "", url);
          document.title = _hv.title || document.title;
          window.scrollTo(0, _hv.scroll || 0);
          applyHomeView(url);
          return;
        }
      }
    }
    if (views.has(url)) {
      /* Vista cacheada: mostrar sin red ni re-evaluar scripts (instantaneo). */
      setViewActive(currentUrl, false);
      currentUrl = url;
      setViewActive(url, true);
      if (window.ERP) ERP.activeViewEl = views.get(url).el;
      /* Politica de chat al navegar: persiste tal cual (abierto/cerrado, borrador,
         scroll e historial viven en el singleton del kit dentro de #erpShellHost,
         fuera de las vistas; aqui solo se garantiza que este montado ahi). */
      if (window.ERP && ERP.moveShellDom) ERP.moveShellDom(views.get(url).el);
      if (window.ERP && ERP.setupSheetDrag) ERP.setupSheetDrag();
      if (window.ERP && ERP.renderTopbars) ERP.renderTopbars();
      touch(url);
      if (!opts.pop) history.pushState({ spa: url }, "", url);
      document.title = views.get(url).title || document.title;
      window.scrollTo(0, views.get(url).scroll || 0);
      applyHomeView(url);
      return;
    }
    loading = true;
    loadingBar(true);
    try {
      var res = await fetch(url, {headers: {"Accept": "text/html"}, credentials: "same-origin"});
      if (!res.ok) throw new Error("http " + res.status);
      var html = await res.text();
      var doc = new DOMParser().parseFromString(html, "text/html");
      ensureHostView();
      setViewActive(currentUrl, false);
      var box = document.createElement("div");
      box.setAttribute("data-spa-view", url);
      var links = [];
      var cssReady = [];
      Array.prototype.forEach.call(doc.querySelectorAll('head link[rel="stylesheet"]'), function (lk) {
        var href = lk.getAttribute("href") || "";
        if (document.querySelector('link[rel="stylesheet"][href="' + href.replace(/"/g, "") + '"]')) return;
        var nl = document.createElement("link");
        nl.rel = "stylesheet"; nl.href = href;
        nl.setAttribute("data-spa-css", url);
        /* No montar el contenido hasta que su CSS este aplicado: si el box
           entra al body con el stylesheet aun cargando, el navegador lo pinta
           sin estilos (FOUC). onload/onerror se fijan antes de insertar. */
        cssReady.push(new Promise(function (resolve) {
          var done = false;
          var fin = function () { if (!done) { done = true; resolve(); } };
          nl.onload = fin;
          nl.onerror = fin;
          if (typeof setTimeout === "function") setTimeout(fin, 4000);
        }));
        document.head.appendChild(nl);
        /* Los CSS compartidos del core (kit/topbar/tabbar) quedan siempre activos:
           si el documento anfitrion no los traia (ej. el Home sin tabbar.css),
           se agregan aqui una sola vez y no se desactivan al cambiar de vista. */
        if (!isShared(href)) links.push(nl);
      });
      Array.prototype.slice.call(doc.body.childNodes).forEach(function (n) {
        box.appendChild(document.importNode(n, true));
      });
      /* Scripts de la pagina destino que no sean del core y aun no ejecutados:
         se ejecutan una sola vez al montar (los compartidos ya estan vivos). */
      /* Scripts compartidos del core: clasicos, solo si aun no estan en el documento.
         Script propio de la pagina (modulo o app): como MODULO ES aislado, para que sus
         let/const no colisionen con los del documento anfitrion ni entre paginas. */
      var sharedRe = /\/erp\/app\/(kit|kit-ds|topbar|tabbar|homemenu|spa)\.js/;
      Array.prototype.forEach.call(box.querySelectorAll("script[src]"), function (old) {
        var src = old.getAttribute("src") || "";
        old.setAttribute("data-spa-script", src);
        /* topbar.js se re-ejecuta siempre al montar (es idempotente por elemento
           y renderiza el header de la vista entrante aunque en el host haya
           quedado una version del shell sin renderTopbars). */
        var forceTopbar = /\/erp\/app\/topbar\.js/.test(src);
        if (alreadyLoaded(src) && !forceTopbar) { old.parentNode && old.parentNode.removeChild(old); return; }
        if (sharedRe.test(src)) {
          /* Los scripts clonados desde el documento parseado llegan marcados como
             ya ejecutados y el navegador NO los re-ejecuta al insertarlos:
             se recrea un elemento fresco para que corra una vez, en orden. */
          var cs = document.createElement("script");
          cs.src = src;
          cs.async = false;
          cs.setAttribute("data-spa-script", src);
          old.parentNode.replaceChild(cs, old);
        } else {
          var ms = document.createElement("script");
          ms.type = "module";
          ms.async = false;
          ms.src = src;
          ms.setAttribute("data-spa-script", src);
          ms.onload = function () {
            /* El modulo registro su arranque en __erpMount (DOMContentLoaded ya paso en el SPA). */
            try { if (typeof window.__erpMount === "function") window.__erpMount(); } catch (e) { console.error(e); }
          };
          old.parentNode.replaceChild(ms, old);
        }
      });
      /* Scripts del <head> de la pagina destino (ej. jsQR): agregarlos si faltan. */
      Array.prototype.forEach.call(doc.querySelectorAll("head script[src]"), function (hs) {
        var src = hs.getAttribute("src") || "";
        if (src && !alreadyLoaded(src)) {
          var nl = document.createElement("script");
          nl.src = src;
          document.head.appendChild(nl);
        }
      });
      delete window.__erpMount;
      if (window.ERP) ERP.activeViewEl = box;
      /* Chat y shell quedan en #erpShellHost (fuera de esta vista): persisten
         el estado abierto/cerrado, el borrador y el scroll entre modulos. */
      if (window.ERP && ERP.moveShellDom) ERP.moveShellDom(box);
      await Promise.all(cssReady);
      document.body.appendChild(box);
      /* El topbar del modulo entrante puede no haberse renderizado si topbar.js
         ya estaba cargado de una vista anterior (su script se omite): se fuerza
         el render de los placeholders aun no renderizados antes de que el
         script del modulo (diferido) enlace sus botones. */
      if (window.ERP && ERP.renderTopbars) ERP.renderTopbars();
      /* Enlazar el drag de las hojas del modulo recien montado (las anteriores ya lo estan). */
      if (window.ERP && ERP.setupSheetDrag) ERP.setupSheetDrag();
      if (doc.title) document.title = doc.title;
      views.set(url, {el: box, links: links, scroll: 0, title: doc.title});
      currentUrl = url;
      evictIfNeeded();
      if (!opts.pop) history.pushState({spa: url}, "", url);
      window.scrollTo(0, 0);
      applyHomeView(url);
    } catch (e) {
      loading = false;
      loadingBar(false);
      if (prev) setViewActive(currentUrl, true);
      location.href = url;
      return;
    }
    loading = false;
    loadingBar(false);
  }
  document.addEventListener("click", function (e) {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var a = e.target.closest ? e.target.closest("a[href]") : null;
    if (!a || a.target === "_blank" || a.hasAttribute("download")) return;
    var u;
    try { u = new URL(a.getAttribute("href"), location.href); } catch (err) { return; }
    if (u.origin !== location.origin || !(u.pathname === "/erp" || u.pathname.startsWith("/erp/"))) return;
    if (u.pathname === location.pathname && u.search === location.search) return;
    e.preventDefault();
    spaGo(u.pathname + u.search);
  });
  window.addEventListener("popstate", function () {
    var url = location.pathname + location.search;
    if (url !== currentUrl) spaGo(url, {pop: true});
  });
  window.ERP = window.ERP || {};
  window.ERP.spaGo = spaGo;
  window.ERP.spaCurrent = function () { return currentUrl; };
})();
