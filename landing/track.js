/* Tracking de la landing: clic en el boton de acceso (conversion del SaaS). */
(function () {
  var cta = document.querySelector(".cta");
  if (!cta) return;
  cta.addEventListener("click", function () {
    try {
      fetch("/api/track", {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-ERP-Request": "1"},
        body: JSON.stringify({kind: "cta", meta: "landing"}),
        keepalive: true
      }).catch(function () {});
    } catch (e) { /* noop */ }
  });
})();
