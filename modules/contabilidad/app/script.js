/* Contabilidad: shell sin operaciones duplicadas; puntos de integración informativos. */
(function () {
  "use strict";
  const qs = (s, r) => (r || document).querySelector(s);
  async function init() {
    try {
      const r = await api("/erp/api/me");
      if (!r || !r.user) { location.href = "/erp/"; return; }
    } catch (e) { location.href = "/erp/"; return; }
    const status = qs("#conStatus");
    if (status) status.textContent = "Shell operativo · puntos de integración preparados · contabilidad avanzada fuera de alcance";
    if (window.ERP && ERP.initModuleTabs) {
      ERP.initModuleTabs({tabs: [{id: "integracion", label: "Puntos de integración", icon: "settings"}], onTab: () => {}});
    }
  }
  init();
})();
