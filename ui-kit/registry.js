/* Registro del laboratorio. Las demos viven aqui y en el frame: el shell y la
   vista previa consumen exactamente las mismas definiciones y APIs del kit. */
(function () {
  "use strict";
  const categories = [
    {id: "foundations", label: "Fundamentos", icon: "◈"},
    {id: "buttons", label: "Botones y acciones", icon: "▣"},
    {id: "forms", label: "Formularios", icon: "▤"},
    {id: "color", label: "Color picker", icon: "◉"},
    {id: "sliders", label: "Sliders y rangos", icon: "↔"},
    {id: "overlays", label: "Overlays", icon: "▣"},
    {id: "loaders", label: "Loaders", icon: "◌"},
    {id: "notifications", label: "Notificaciones", icon: "♢"},
    {id: "tables", label: "Tablas", icon: "▦"},
    {id: "cards", label: "Tarjetas y listas", icon: "▥"},
    {id: "navigation", label: "Navegación", icon: "⌘"},
    {id: "motion", label: "Animaciones y motion", icon: "↝"},
    {id: "additional", label: "Componentes adicionales", icon: "＋"},
    {id: "patterns", label: "Patrones del ERP", icon: "▧"},
  ];
  const list = [];
  function define(category, id, title, description, demo, docs) {
    docs = docs || {};
    list.push(Object.assign({
      id, category, title, description, decision: "KEEP", status: "Estable",
      api: "HTML + clases de app/kit.css", props: [], variantsText: "Según el playground.",
      statesText: "Default, hover, focus, disabled cuando aplica.",
      responsive: "Fluido; se prueba con el selector de viewport.",
      a11y: "Controles nativos, foco visible y nombres accesibles.",
      limitations: "Demostración local; no modifica datos del ERP.",
      config: [], render: () => '<div class="empty">Sin demostración.</div>', mount: null,
    }, demo, docs));
  }
  function defaults(demo) {
    const cfg = {};
    (demo.config || []).forEach((c) => { cfg[c.key] = c.value; });
    return Object.assign(cfg, demo.defaults || {});
  }
  function code(demo, cfg) {
    if (demo.code) return demo.code(cfg || defaults(demo));
    const lines = ["<!-- Vista previa generada con la implementación real -->", demo.render(cfg || defaults(demo))];
    if (demo.mount) lines.push("", "// La inicialización JavaScript está descrita en API y ejemplos.", "// " + demo.api);
    return lines.join("\n");
  }
  window.LAB = {categories, list, define, defaults, byId: (id) => list.find((d) => d.id === id), code};
})();
