/* Demos de fundamentos y componentes genericos. Solo fixtures locales. */
(function () {
  "use strict";
  const D = LAB.define, q = (r, s) => r.querySelector(s), qa = (r, s) => Array.from(r.querySelectorAll(s));
  const money = (n) => "RD$ " + Number(n).toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const copy = async (text) => { try { await navigator.clipboard.writeText(text); toast("Copiado: " + text); } catch (e) { toast("No se pudo copiar automáticamente.", true); } };
  const click = (root, selector, fn) => { const el = q(root, selector); if (el) el.addEventListener("click", fn); };
  const options = (items) => items.map((v) => ({value: v, label: v}));
  const doc = (api, props, extra) => Object.assign({api, props: (props || []).map((p) => ({name: p[0], description: p[1]}))}, extra || {});
  const field = (key, label, type, values, extra) => Object.assign({key, label, type, value: values}, extra || {});
  const tokens = (names, kind) => '<div class="demo-token-grid">' + names.map((n) => '<button type="button" class="demo-token" data-token="' + n + '" data-kind="' + kind + '"><span class="demo-token-sample" style="' + (kind === "color" ? "background:var(" + n + ")" : kind === "radius" ? "border-radius:var(" + n + ")" : kind === "shadow" ? "box-shadow:var(" + n + ")" : kind === "space" ? "width:var(" + n + ")" : "") + '"></span><code>' + n + '</code><output data-value></output></button>').join("") + "</div>";

  /* 1. Fundamentos */
  D("foundations", "colors", "Colores y paleta semántica", "Valores computados de los tokens reales; pulsa cualquier muestra para copiar token y valor.", {
    decision: "KEEP", status: "Fuente única",
    render: () => '<h3>Marca y texto</h3>' + tokens(["--brand", "--brand-dark", "--brand-soft", "--ink", "--ink-soft", "--bg", "--line"], "color") + '<h3>Estados y superficies</h3>' + tokens(["--success", "--success-bg", "--warning", "--warning-bg", "--error", "--error-bg", "--info", "--info-bg", "--surface", "--surface-2"], "color") + '<div class="demo-feedback" role="status"></div>',
    mount(root, cfg, ctx) {
      qa(root, "[data-token]").forEach((b) => {
        const name = b.dataset.token, value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
        q(b, "[data-value]").textContent = value;
        b.addEventListener("click", () => { copy("var(" + name + ") /* " + value + " */"); q(root, ".demo-feedback").textContent = name + " = " + value; });
      });
    },
  }, doc("app/design-tokens.css · var(--token)", [], {variantsText: "Marca, semánticos, fondos, superficies, texto y bordes.", statesText: "Success, warning, error, info y superficies claras/oscuras.", a11y: "El estado nunca depende solo del color: los componentes añaden icono o texto.", code: () => 'background: var(--brand);\ncolor: var(--ink);\nborder: var(--border);\nbox-shadow: var(--focus-ring);'}));

  D("foundations", "typography", "Tipografía, escala y pesos", "Escala nativa del ERP y pesos en uso, con una muestra configurable.", {
    config: [field("size", "Tamaño", "select", "--fs-title", {options: ["--fs-display", "--fs-title", "--fs-h3", "--fs-body", "--fs-small", "--fs-meta", "--fs-xs"].map((v) => ({value: v, label: v}))}), field("weight", "Peso", "select", "700", {options: options(["400", "600", "700", "800"])}), field("sample", "Texto de muestra", "text", "Cuentas claras, decisiones rápidas")],
    render: (c) => '<div class="demo-type-sample" style="font-size:var(' + c.size + ');font-weight:' + c.weight + '">' + esc(c.sample) + '</div><div class="demo-type-scale">' + [["Display", "--fs-display"], ["Title", "--fs-title"], ["Heading", "--fs-h3"], ["Body", "--fs-body"], ["Small", "--fs-small"], ["Meta", "--fs-meta"]].map((x) => '<button type="button" data-type="' + x[1] + '" style="font-size:var(' + x[1] + ')"><span>' + x[0] + '</span><code>' + x[1] + '</code></button>').join("") + '</div><p class="hint">Familia del sistema: -apple-system, BlinkMacSystemFont, Segoe UI, Roboto, Arial. Pesos 400/600/700/800.</p>',
    mount(root) { qa(root, "[data-type]").forEach((b) => b.addEventListener("click", () => copy("font-size: var(" + b.dataset.type + ");"))); },
  }, doc("--fs-* · --fw-* · --lh-*", [["size", "Token de tamaño aplicado a la muestra."], ["weight", "400 normal, 600 énfasis, 700/800 títulos."]], {code: (c) => '.record-title {\n  font-size: var(' + c.size + ');\n  font-weight: ' + c.weight + ';\n  line-height: var(--lh-title);\n}'}));

  D("foundations", "shape", "Espaciado, radios, sombras y bordes", "Tokens geométricos y de elevación; cada valor se inspecciona y copia.", {
    render: () => '<h3>Espaciado</h3>' + tokens(["--space-2xs", "--space-xs", "--space-sm", "--space-md", "--space-lg", "--space-xl"], "space") + '<h3>Radios</h3>' + tokens(["--radius-sm", "--radius", "--radius-lg"], "radius") + '<h3>Sombras</h3>' + tokens(["--shadow", "--shadow-btn", "--shadow-overlay", "--specular"], "shadow") + '<div class="demo-surface-row"><div class="card">Superficie · --surface</div><div class="card surface-alt">Superficie alterna · --surface-2</div><div class="card border-sample">Borde · --border-strong</div></div>',
    mount(root) { qa(root, "[data-token]").forEach((b) => { const v = getComputedStyle(document.documentElement).getPropertyValue(b.dataset.token).trim(); q(b, "[data-value]").textContent = v; b.addEventListener("click", () => copy(b.dataset.token + ": " + v + ";")); }); },
  }, doc("--space-* · --radius* · --shadow* · --border*", [], {code: () => '.card {\n  padding: var(--space-md);\n  border: var(--border);\n  border-radius: var(--radius);\n  box-shadow: var(--specular), var(--shadow);\n}'}));

  D("foundations", "layout", "Contenedores, grid, flex y separadores", "Composición responsive con los anchos del kit y separación consistente.", {
    config: [field("columns", "Columnas desktop", "select", "3", {options: options(["1", "2", "3", "4"])}), field("gap", "Separación", "select", "--space-md", {options: ["--space-xs", "--space-sm", "--space-md", "--space-lg"].map((v) => ({value: v, label: v}))}), field("container", "Contenedor", "select", "--container-md", {options: ["--container", "--container-md", "--container-wide", "--container-xl"].map((v) => ({value: v, label: v}))})],
    render: (c) => '<div class="demo-container" style="max-width:var(' + c.container + ')"><div class="demo-responsive-grid" style="--demo-columns:' + c.columns + ';gap:var(' + c.gap + ')">' + [1, 2, 3, 4].map((n) => '<div class="card demo-grid-cell">Celda ' + n + '<small>minmax(0, 1fr)</small></div>').join("") + '</div><hr class="demo-separator"><div class="action-row"><span class="control-static">Flex A</span><span class="spacer"></span><span class="control-static">Flex B</span></div></div>',
  }, doc(".wrap · .wrap--wide · .row-2 · .spacer", [["columns", "Número de columnas a partir de 768px."], ["gap", "Token de espacio entre celdas."], ["container", "Ancho máximo de lectura."]], {responsive: "Una columna en móvil; N columnas desde 768px; sin desbordamiento.", code: (c) => '<main class="wrap' + (c.container === "--container-wide" ? " wrap--wide" : "") + '">\n  <div style="display:grid;grid-template-columns:repeat(' + c.columns + ',minmax(0,1fr));gap:var(' + c.gap + ')">…</div>\n</main>'}));

  D("foundations", "icons", "Iconos, avatares y estados", "Set SVG de trazo uniforme del kit; pulsa para copiar el nombre de icono.", {
    render: () => '<div class="demo-icons">' + Object.keys(ICONS).map((n) => '<button type="button" data-icon-name="' + n + '" title="Copiar ' + n + '">' + icon(n) + '<span>' + n + '</span></button>').join("") + '</div><div class="action-row demo-block"><span class="avatar sm">CM</span><span class="avatar">RJ</span><span class="avatar lg">LP</span><span class="avatar-group" aria-label="3 personas"><span class="avatar sm">CM</span><span class="avatar sm">RJ</span><span class="avatar sm">LP</span></span><span><i class="status-dot inline ok"></i>Activo</span><span><i class="status-dot inline warn"></i>Pendiente</span><span><i class="status-dot inline err"></i>Error</span></div>',
    mount(root) { qa(root, "[data-icon-name]").forEach((b) => b.addEventListener("click", () => copy('icon("' + b.dataset.iconName + '")'))); },
  }, doc('icon(name) · .avatar(.sm/.lg) · .avatar-group · .status-dot', [["name", "Clave existente en ICONS de kit.js."]], {a11y: "SVG aria-hidden; el botón conserva un nombre textual.", code: () => '<button class="icon-btn" aria-label="Editar">\n  ' + icon("edit") + '\n</button>\n<span class="avatar">RJ</span>'}));

  D("foundations", "states", "Estados, foco y motion tokens", "Estados forzados para inspección y valores de interacción/movimiento.", {
    render: () => '<div class="action-row"><button class="btn-primary">Default</button><button class="btn-primary is-hover">Hover</button><button class="btn-primary is-active">Active</button><button class="btn-ghost is-focus">Focus</button><button class="btn-ghost is-selected">Selected</button><button class="btn-primary" disabled>Disabled</button><button class="btn-primary btn-loading"><span class="btn-spin"></span>Loading</button></div><h3>Interacción y capas</h3>' + tokens(["--tap", "--control-h", "--control-h-sm", "--control-h-lg", "--focus-ring", "--z-nav", "--z-sheet", "--z-dialog", "--z-popover", "--z-toast", "--z-loader"], "space") + '<h3>Movimiento</h3>' + tokens(["--dur-fast", "--dur", "--dur-slow", "--ease-out", "--ease-in-out", "--ease-spring"], "space") + '<p class="hint">prefers-reduced-motion reduce las duraciones a .01s y desactiva las animaciones no esenciales.</p>',
    mount(root) { qa(root, "[data-token]").forEach((b) => { const v = getComputedStyle(document.documentElement).getPropertyValue(b.dataset.token).trim(); q(b, "[data-value]").textContent = v; b.addEventListener("click", () => copy(b.dataset.token + ": " + v + ";")); }); },
  }, doc("--state-* · --control-h* · --focus-ring · --dur* · --ease-* · --z-*", [], {statesText: "Default, hover, active, focus, selected, disabled y loading demostrados simultáneamente."}));

  /* 2. Botones */
  const buttonClass = (c) => ({primary: "btn-primary", secondary: "btn-secondary", ghost: "btn-ghost", danger: "btn-danger", "danger-ghost": "btn-danger-ghost", success: "btn-success", warning: "btn-warning", text: "btn-text", link: "btn-link"}[c.variant] || "btn-primary") + (c.size === "sm" ? " btn-sm" : c.size === "lg" ? " btn-lg" : "") + (c.full ? " btn-big" : "");
  D("buttons", "button", "Button Playground", "Variantes, tamaños, icono, contenido, ancho y estados; la acción y la carga son reales.", {
    decision: "KEEP", config: [field("variant", "Variante", "select", "primary", {options: options(["primary", "secondary", "ghost", "danger", "danger-ghost", "success", "warning", "text", "link"])}), field("size", "Tamaño", "select", "md", {options: [{value: "sm", label: "Compacto"}, {value: "md", label: "Normal"}, {value: "lg", label: "Grande"}]}), field("label", "Texto", "text", "Guardar cambios"), field("icon", "Icono", "select", "check", {options: [{value: "", label: "Sin icono"}].concat(["check", "plus", "download", "edit", "trash", "refresh", "send"].map((v) => ({value: v, label: v})))}), field("full", "Ancho completo", "boolean", false), field("disabled", "Disabled", "boolean", false), field("loading", "Loading inicial", "boolean", false)],
    variants: [{label: "Primario", values: {variant: "primary"}}, {label: "Secundario", values: {variant: "secondary"}}, {label: "Ghost", values: {variant: "ghost"}}, {label: "Peligro", values: {variant: "danger"}}],
    render: (c) => '<div class="demo-center"><button type="button" data-main-btn class="' + buttonClass(c) + '"' + (c.disabled ? " disabled" : "") + '>' + (c.icon ? icon(c.icon) : "") + esc(c.label) + '</button></div><output class="demo-output" role="status">Pulsa el botón para ejecutar una acción local.</output>',
    mount(root, c, ctx) {
      const b = q(root, "[data-main-btn]"); if (c.loading) ERP.setBtnLoading(b, true, "Guardando…");
      b.addEventListener("click", async () => {
        q(root, ".demo-output").textContent = "Acción ejecutada: " + c.label;
        ERP.setBtnLoading(b, true, "Procesando…"); ctx.delay(700, () => { if (b.isConnected) { ERP.setBtnLoading(b, false); toast("Acción completada (demo).", {type: "success"}); } });
      });
    },
    code: (c) => '<button type="button" class="' + buttonClass(c) + '"' + (c.disabled ? " disabled" : "") + '>\n  ' + (c.icon ? icon(c.icon) : "") + esc(c.label) + '\n</button>\n\n<script src="/erp/app/kit.js"></script>\n<script src="/erp/app/kit-ds.js"></script>\n<script>\n  // Carga real, conserva y restaura el contenido:\n  ERP.setBtnLoading(document.querySelector("button"), true, "Guardando…");\n  ERP.setBtnLoading(document.querySelector("button"), false);\n</' + 'script>',
  }, doc("Clases .btn-* · ERP.setBtnLoading(btn, loading, label?)", [["variant", "Clase visual semántica existente."], ["size", "btn-sm / normal / btn-lg; altura con tokens."], ["loading", "Spinner, disabled y restauración del HTML previo."]], {a11y: "Botón real con foco visible; loading usa disabled y spinner oculto a lectores."}));

  D("buttons", "actions", "Grupos, split, FAB y acciones contextuales", "Acciones primarias, dropdown, confirmación y acciones de registro.", {
    render: () => '<div class="demo-stack"><div class="action-row"><div class="btn-group"><button class="btn-primary" data-act="create">Crear</button><button class="btn-ghost" data-act="edit">Editar</button><button class="btn-ghost" data-act="export">Exportar</button></div><span class="btn-group"><button class="btn-primary" data-act="save">Guardar</button><button class="btn-primary" data-split aria-label="Más acciones" aria-haspopup="menu">▾</button></span><button class="btn-danger-ghost" data-confirm>Eliminar con confirmación</button></div><div class="action-row"><button class="btn-text" data-act="text">Text button</button><button class="btn-link" data-act="link">Link button</button><button class="icon-btn" data-act="icon" aria-label="Actualizar">' + icon("refresh") + '</button><button class="fab demo-fab" data-act="fab" aria-label="Crear registro">＋</button></div><div class="item"><div class="item-main"><div class="item-title">Registro con acciones contextuales</div><div class="item-meta">Menú anclado con navegación por flechas</div></div><button class="icon-btn" data-context aria-label="Acciones del registro">' + icon("moreVertical") + '</button></div></div><output class="demo-output" role="status"></output>',
    mount(root) {
      const out = q(root, ".demo-output"), say = (s) => { out.textContent = s; toast(s); };
      qa(root, "[data-act]").forEach((b) => b.addEventListener("click", () => say("Acción: " + b.dataset.act)));
      click(root, "[data-split]", (e) => ERP.menu(e.currentTarget, [{label: "Duplicar", onClick: () => say("Duplicado local")}, {label: "Exportar CSV", onClick: () => say("CSV generado local")}, {label: "Eliminar", danger: true, onClick: () => say("Sin borrado en demo")}]));
      click(root, "[data-context]", (e) => ERP.menu(e.currentTarget, [{label: "Ver detalle", onClick: () => say("Detalle abierto")}, {label: "Editar", onClick: () => say("Edición abierta")}]));
      click(root, "[data-confirm]", async () => { if (await confirmDialog({title: "Eliminar registro", message: "Confirma la acción destructiva de demostración.", danger: true, confirmText: "Eliminar"})) say("Eliminación simulada"); else say("Acción cancelada"); });
    },
  }, doc(".btn-group · .fab · ERP.menu(anchor, items) · confirmDialog(opts)", [["items", "[{label, danger, disabled, onClick}]."], ["danger", "Estilo destructivo; exige confirmación en el patrón."]], {a11y: "Menú con ↑/↓/Home/End, Escape y retorno de foco al ancla."}));

  /* 3. Formularios */
  D("forms", "text", "Campos de texto y validación", "Texto, email, password, number, search, textarea, helper y estados de validación.", {
    render: () => '<form class="demo-form" novalidate><div class="row-2"><label>Texto<input name="name" required maxlength="60" value="Comercial Pérez"><span class="field-help">Nombre visible del contacto.</span></label><label>Email<input name="email" type="email" required placeholder="correo@empresa.do"><span class="field-help">Se valida al enviar.</span></label></div><div class="row-2"><label>Password<span class="input-with-action"><input name="password" type="password" value="demo12345"><button type="button" class="btn-mini" data-pass aria-pressed="false">Mostrar</button></span></label><label>Número<input name="amount" type="number" min="1" max="9999" step="1" value="125"></label></div><label>Buscar<input name="search" type="search" placeholder="Filtrar conceptos…"><span class="field-help" data-search-help>Escribe para filtrar la lista.</span></label><div class="demo-inline-list" data-search-list></div><label>Textarea<textarea name="note" rows="3" maxlength="140">Factura recibida y revisada.</textarea><span class="field-help" data-count></span></label><div class="row-2"><label>Readonly<input value="RNC 101010632" readonly></label><label>Disabled<input value="No editable" disabled></label></div><label>Estado success<input value="valor@valido.do" aria-invalid="false"><span class="field-success">✓ Formato verificado</span></label><label>Estado error<input value="valor incorrecto" aria-invalid="true" aria-describedby="demo-field-error"><span class="field-error" id="demo-field-error">Revisa este valor.</span></label><p class="form-err hidden" data-form-err role="alert"></p><div class="sheet-actions"><button class="btn-primary" type="submit">Validar formulario</button><button class="btn-ghost" type="reset">Restablecer</button></div><output class="demo-output" role="status"></output></form>',
    mount(root, c, ctx) {
      const form = q(root, "form"), pass = q(root, '[name="password"]'), concepts = ["Combustible", "Almuerzo", "Papelería", "Peaje"];
      click(root, "[data-pass]", (e) => { const show = pass.type === "password"; pass.type = show ? "text" : "password"; e.currentTarget.textContent = show ? "Ocultar" : "Mostrar"; e.currentTarget.setAttribute("aria-pressed", String(show)); });
      const search = q(root, '[name="search"]'), draw = () => { const needle = search.value.toLowerCase(); q(root, "[data-search-list]").innerHTML = concepts.filter((x) => x.toLowerCase().includes(needle)).map((x) => '<span class="tag">' + x + "</span>").join("") || '<span class="hint">Sin resultados</span>'; };
      search.addEventListener("input", draw); draw();
      const note = q(root, '[name="note"]'), count = () => { q(root, "[data-count]").textContent = note.value.length + " / 140 caracteres"; }; note.addEventListener("input", count); count();
      form.addEventListener("submit", (e) => { e.preventDefault(); const email = q(root, '[name="email"]'), ok = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.value) && q(root, '[name="name"]').value.trim(); email.setAttribute("aria-invalid", String(!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.value))); q(root, "[data-form-err]").classList.toggle("hidden", !!ok); q(root, "[data-form-err]").textContent = ok ? "" : "Completa el nombre y un correo válido."; q(root, ".demo-output").textContent = ok ? "Formulario válido ✓" : "Hay campos por corregir."; if (ok) toast("Validación correcta", {type: "success"}); });
      form.addEventListener("reset", () => ctx.delay(0, draw));
    },
  }, doc('label > input · .input-group · .field-help/.field-error/.field-success · aria-invalid', [["aria-invalid", "true/false enlazado con el mensaje mediante aria-describedby."], ["type", "email/password/number/search conservan semántica y teclado móvil."]], {a11y: "Labels visibles, error con role=alert y mensajes que no dependen del color."}));

  D("forms", "select", "Select, multi-select y autocomplete", "Select nativo y combobox accesible con filtrado, teclado y selección real.", {
    render: () => '<div class="row-2"><label>Select<select data-select><option>Proveedor</option><option>Cliente</option><option>Empleado</option></select></label><label>Multi-select<select multiple size="4" data-multi><option selected>Cliente</option><option selected>Proveedor</option><option>Empleado</option><option>Otro</option></select></label></div><label>Combobox / autocomplete<input data-combo placeholder="Escribe suplidor o contacto…"><span class="field-help">↑/↓ navega · Enter selecciona · Escape cierra la lista.</span></label><label>Combobox con valores personalizados<input data-combo-free placeholder="Ej.: proveedor nuevo"><span class="field-help">También acepta un valor escrito libremente al cambiar.</span></label><output class="demo-output" role="status"></output>',
    mount(root, c, ctx) {
      const out = q(root, ".demo-output"), update = () => { out.textContent = "Rol: " + q(root, "[data-select]").value + " · Multi: " + Array.from(q(root, "[data-multi]").selectedOptions).map((o) => o.value).join(", "); };
      q(root, "[data-select]").addEventListener("change", update); q(root, "[data-multi]").addEventListener("change", update); update();
      const records = ["Suplidor Central SRL", "Comercial Pérez", "Abarrotes Nacional", "Distribuidora Sur", "Importadora Vega", "Ferretería El Tornillo"];
      const cb = ERP.combobox(q(root, "[data-combo]"), {options: records, onSelect: (v) => { out.textContent = "Seleccionado: " + v; }}); ctx.clean(cb.destroy);
      const free = ERP.combobox(q(root, "[data-combo-free]"), {options: ["Crédito fiscal", "Consumidor final", "Gubernamental"]}); ctx.clean(free.destroy);
      q(root, "[data-combo-free]").addEventListener("change", (e) => { out.textContent = "Valor libre: " + e.target.value; });
    },
    code: () => 'const combo = ERP.combobox(input, {\n  options: ["Suplidor Central SRL", "Comercial Pérez"],\n  onSelect: (value) => console.log(value)\n});\n// Al desmontar la vista:\ncombo.destroy();',
  }, doc("ERP.combobox(input, {options, max, onSelect})", [["options", "Array o función (texto actual) de strings/{value,label}."], ["destroy", "Retira listeners documentales y restaura el input."]], {a11y: "role=combobox, aria-expanded, listbox y opciones; teclado completo."}));

  D("forms", "choices", "Checkbox, radio, toggle y segmented", "Selección simple/múltiple, grupos nativos y segmentado accesible.", {
    render: () => '<div class="row-2"><fieldset class="demo-fieldset"><legend>Checkbox group</legend><label class="check-row"><input type="checkbox" value="cliente" checked><span>Cliente<small>Puede recibir facturas</small></span></label><label class="check-row"><input type="checkbox" value="proveedor" checked><span>Proveedor<small>Puede emitir gastos</small></span></label><label class="check-row"><input type="checkbox" value="empleado"><span>Empleado</span></label><label class="check-row"><input type="checkbox" disabled><span>Disabled</span></label></fieldset><fieldset class="demo-fieldset"><legend>Radio group</legend><label class="check-row"><input type="radio" name="demo-doc" value="company" checked><span>Empresa</span></label><label class="check-row"><input type="radio" name="demo-doc" value="person"><span>Persona</span></label></fieldset></div><label class="switch"><input type="checkbox" data-switch checked><span class="switch-track" aria-hidden="true"></span><span>Notificaciones activadas</span></label><div class="ds-tabs" role="group" aria-label="Periodo"><button class="active" data-seg="Día">Día</button><button data-seg="Semana">Semana</button><button data-seg="Mes">Mes</button></div><output class="demo-output" role="status"></output>',
    mount(root) {
      const out = q(root, ".demo-output"), update = () => { const roles = qa(root, 'input[type="checkbox"][value]:checked').map((x) => x.value); const type = q(root, 'input[name="demo-doc"]:checked').value; out.textContent = "Roles: " + roles.join(", ") + " · Tipo: " + type + " · Toggle: " + q(root, "[data-switch]").checked + " · Periodo: " + q(root, "[data-seg].active").dataset.seg; };
      qa(root, "input").forEach((i) => i.addEventListener("change", update)); qa(root, "[data-seg]").forEach((b) => b.addEventListener("click", () => { qa(root, "[data-seg]").forEach((x) => x.classList.toggle("active", x === b)); update(); })); update();
    },
  }, doc('.check-row · .switch > input + .switch-track · .ds-tabs', [], {a11y: "Fieldset/legend agrupa; el switch conserva un checkbox real y label completo."}));

  D("forms", "numeric", "Moneda, porcentaje, teléfono y stepper", "Prefijos/sufijos, formato decimal, límites y valores sincronizados.", {
    config: [field("decimals", "Decimales", "select", "2", {options: options(["0", "2"])}), field("max", "Máximo stepper", "number", 10)],
    render: (c) => '<label>Moneda<span class="input-group"><span class="ig-pre">RD$</span><input data-money value="1250.5" inputmode="decimal"></span><span class="field-help">Al salir: formato con ' + c.decimals + ' decimales.</span></label><label>Porcentaje<span class="input-group"><input data-percent value="18" inputmode="decimal"><span class="ig-suf">%</span></span></label><label>Teléfono<span class="input-group"><span class="ig-pre">+1</span><input data-phone type="tel" value="8095550100" maxlength="12"></span></label><label>Cantidad</label><div class="stepper" role="group" aria-label="Cantidad"><button type="button" data-minus aria-label="Restar">−</button><output data-step aria-live="polite">2</output><button type="button" data-plus aria-label="Sumar">＋</button></div><output class="demo-output" role="status"></output>',
    mount(root, c) {
      const moneyInput = ERP.decimalInput(q(root, "[data-money]"), {decimals: +c.decimals, min: 0});
      const pct = ERP.decimalInput(q(root, "[data-percent]"), {decimals: 2, min: 0, max: 100});
      const phone = q(root, "[data-phone]"); phone.addEventListener("input", () => { const d = phone.value.replace(/\D/g, "").slice(0, 10); phone.value = d.replace(/(\d{3})(\d{0,3})(\d{0,4})/, (m, a, b, x) => a + (b ? "-" + b : "") + (x ? "-" + x : "")); });
      let value = 2; const out = q(root, "[data-step]"), update = () => { out.textContent = value; q(root, "[data-minus]").disabled = value <= 0; q(root, "[data-plus]").disabled = value >= +c.max; q(root, ".demo-output").textContent = "Cantidad " + value + " · Monto " + q(root, "[data-money]").value + " · Porcentaje " + q(root, "[data-percent]").value + " · Teléfono " + phone.value; };
      click(root, "[data-minus]", () => { value = Math.max(0, value - 1); update(); }); click(root, "[data-plus]", () => { value = Math.min(+c.max, value + 1); update(); });
      [q(root, "[data-money]"), q(root, "[data-percent]"), phone].forEach((i) => { i.addEventListener("input", update); i.addEventListener("change", update); i.addEventListener("blur", () => setTimeout(update, 0)); }); update();
    },
    code: (c) => 'const amount = ERP.decimalInput(input, {decimals: ' + c.decimals + ', min: 0});\namount.get(); // número o null\namount.set(1250.50);\namount.destroy();',
  }, doc(".input-group/.ig-pre/.ig-suf · .stepper · ERP.decimalInput", [["decimals", "Decimales al formatear en blur."], ["min/max", "Límites aplicados en la frontera del control."]], {limitations: "Formato visual en-US; la persistencia monetaria sigue siendo entera en cents en el backend."}));

  D("forms", "dates", "Fecha, hora y rango de fechas", "Controles nativos y date pickers del kit con rango normalizado.", {
    render: () => '<div class="row-2"><label>Fecha nativa<input type="date" data-native value="2026-12-31"></label><label>Hora<input type="time" data-time value="09:30"></label></div><div class="row-2"><label>Desde (picker)<input data-from readonly placeholder="AAAA-MM-DD" value="2026-12-01"></label><label>Hasta (picker)<input data-to readonly placeholder="AAAA-MM-DD" value="2026-12-15"></label></div><label>Calendario de rango (selecciona dos días)</label><div data-calendar></div><output class="demo-output" role="status"></output>',
    mount(root, c, ctx) {
      const out = q(root, ".demo-output"), update = () => { out.textContent = "Nativa: " + q(root, "[data-native]").value + " " + q(root, "[data-time]").value + " · Rango inputs: " + q(root, "[data-from]").value + " → " + q(root, "[data-to]").value; };
      qa(root, "input").forEach((i) => i.addEventListener("change", update));
      const range = ERP.dateRange(q(root, "[data-from]"), q(root, "[data-to]"), {onChange: update}); ctx.clean(range.destroy);
      const cal = ERP.calendar(q(root, "[data-calendar]"), {mode: "range", value: "2026-12-01", value2: "2026-12-15", min: "2026-01-01", max: "2026-12-31", onChange: (v) => { out.textContent = "Calendario: " + v.start + " → " + v.end + (v.complete ? " ✓" : " (elige hasta)"); }}); ctx.clean(cal.destroy); update();
    },
    code: () => 'const range = ERP.dateRange(fromInput, toInput, {\n  onChange: ({start, end}) => console.log(start, end)\n});\nconst calendar = ERP.calendar(element, {\n  mode: "range", min: "2026-01-01", max: "2026-12-31",\n  onChange: ({start, end, complete}) => {}\n});\nrange.destroy(); calendar.destroy();',
  }, doc("ERP.datePicker · ERP.dateRange · ERP.calendar({mode:'range'})", [["min/max", "Fechas ISO permitidas; días fuera quedan disabled."], ["onChange", "Fecha ISO o {start,end,complete}."]], {a11y: "Grid con nombres ISO, botones de mes y flechas para moverse por días."}));

  D("forms", "files", "File input, drag & drop e image preview", "Archivos locales con preview, eliminación y limpieza de object URLs; nada se sube.", {
    render: () => '<div data-files></div><output class="demo-output" role="status">0 archivos</output>',
    mount(root, c, ctx) {
      const files = ERP.fileDrop(q(root, "[data-files]"), {multiple: true, max: 4, accept: "image/*,application/pdf", onChange: (list) => { q(root, ".demo-output").textContent = list.length + " archivo(s) · solo memoria local"; }}); ctx.clean(files.destroy);
    },
    code: () => 'const upload = ERP.fileDrop(element, {\n  multiple: true, max: 4, accept: "image/*,application/pdf",\n  onChange: (files) => console.log(files)\n});\nupload.clear(); upload.destroy(); // revoca object URLs',
  }, doc("ERP.fileDrop(el, {accept,multiple,max,onChange})", [["max", "Número máximo de archivos en memoria."], ["destroy", "Revoca URLs y retira listeners drag/drop."]], {limitations: "No implementa subida al servidor; eso pertenece al módulo y a su validación de adjuntos.", a11y: "Zona activable con click/Enter/Espacio y botón Quitar con nombre de archivo."}));

  /* 4. Color */
  D("color", "picker", "Color Picker Playground", "HEX, RGB, HSL y alpha editables; swatches, historial temporal, copia y restablecer.", {
    decision: "IMPROVE", status: "API ampliada",
    config: [field("value", "Color inicial", "text", "#0f766e"), field("alpha", "Permitir alpha", "boolean", true)],
    render: (c) => '<div data-picker></div><div class="demo-color-result"><span data-color-box></span><output data-color-out role="status">#0f766e</output></div><p class="hint">El historial vive solo durante esta demostración. Ningún cambio modifica la marca ni los tokens del ERP.</p>',
    mount(root, c, ctx) {
      const picker = ERP.colorPicker(q(root, "[data-picker]"), {value: c.value, alpha: c.alpha, onChange: (hex, detail) => { q(root, "[data-color-out]").textContent = hex + " · " + detail.rgb + " · " + detail.hsl; q(root, "[data-color-box]").style.background = detail.rgb; }}); ctx.clean(picker.destroy);
    },
    code: (c) => 'const picker = ERP.colorPicker(element, {\n  value: "' + c.value + '", alpha: ' + c.alpha + ',\n  onChange: (hex, {rgb, hsl, rgba}) => console.log(hex, rgb, hsl)\n});\npicker.get();       // #rrggbb[aa]\npicker.detail();    // {hex, rgb, hsl}\npicker.set("#15803d80");\npicker.reset(); picker.destroy();',
  }, doc("ERP.colorPicker(el, {value,alpha,swatches,onChange})", [["value", "#RRGGBB o #RRGGBBAA inicial."], ["onChange", "(hex, {hex,rgb,hsl,rgba}); compatible con callback de un argumento."], ["history", "Historial temporal en memoria, no persiste marca."]], {a11y: "Campos con labels, errores aria-invalid, swatches con nombre y salida role=status."}));

  /* 5. Sliders */
  D("sliders", "single", "Slider Playground", "Min, max, step, valor, marcas, tooltip y número sincronizado; touch y teclado nativos.", {
    config: [field("min", "Mínimo", "number", 0), field("max", "Máximo", "number", 100), field("step", "Step", "number", 5), field("value", "Valor", "number", 40), field("marks", "Mostrar marcas", "boolean", true), field("disabled", "Disabled", "boolean", false)],
    render: () => '<label>Valor deslizante y numérico</label><div data-slider></div><output class="demo-output" role="status"></output>',
    mount(root, c, ctx) {
      const slider = ERP.slider(q(root, "[data-slider]"), {min: c.min, max: c.max, step: c.step, value: c.value, disabled: c.disabled, marks: c.marks ? [c.min, Math.round((c.min + c.max) / 2), c.max] : null, label: "Porcentaje de avance", onChange: (v) => { q(root, ".demo-output").textContent = "Valor actual: " + v; }}); ctx.clean(slider.destroy);
    },
    code: (c) => 'const slider = ERP.slider(element, {\n  min: ' + c.min + ', max: ' + c.max + ', step: ' + c.step + ', value: ' + c.value + ',\n  marks: [' + c.min + ', ' + c.max + '], disabled: ' + c.disabled + ',\n  onChange: (value) => output.textContent = value\n});\nslider.set(60); slider.get(); slider.destroy();',
  }, doc("ERP.slider(el, {min,max,step,value,marks,disabled,onChange})", [["marks", "Array de valores o null."], ["set/get", "Modifica y lee el valor sincronizado."]], {a11y: "Dos inputs etiquetados; range admite flechas, PageUp/Down, Home/End y touch."}));

  D("sliders", "range", "Doble rango", "Dos extremos que no se cruzan, valores numéricos, marcas y tooltip combinado.", {
    config: [field("min", "Mínimo", "number", 0), field("max", "Máximo", "number", 10000), field("step", "Step", "number", 100), field("value", "Desde", "number", 2000), field("value2", "Hasta", "number", 7500), field("disabled", "Disabled", "boolean", false)],
    render: () => '<label>Rango de importe RD$</label><div data-range></div><output class="demo-output" role="status"></output>',
    mount(root, c, ctx) {
      const slider = ERP.rangeSlider(q(root, "[data-range]"), {min: c.min, max: c.max, step: c.step, value: c.value, value2: c.value2, disabled: c.disabled, marks: [c.min, c.max], onChange: (v) => { q(root, ".demo-output").textContent = money(v[0]) + " – " + money(v[1]); }}); ctx.clean(slider.destroy);
    },
    code: (c) => 'const range = ERP.rangeSlider(element, {\n  min: ' + c.min + ', max: ' + c.max + ', step: ' + c.step + ', value: ' + c.value + ', value2: ' + c.value2 + ',\n  onChange: ([from, to]) => console.log(from, to)\n});\nrange.set(1000, 5000); range.destroy();',
  }, doc("ERP.rangeSlider(el, {value,value2,...slider})", [["value/value2", "Extremos inicial; se normalizan para que nunca se crucen."]], {a11y: "Etiquetas Mínimo/Máximo y entradas numéricas equivalentes."}));

  /* 6. Overlays */
  D("overlays", "modal", "Modal Playground", "Modal, confirmación, destructivo, formulario, grande, fullscreen y scroll; Escape/foco/cierre configurables.", {
    decision: "REFACTOR", status: "Foco unificado",
    config: [field("type", "Tipo", "select", "confirm", {options: [{value: "confirm", label: "Confirmación"}, {value: "danger", label: "Destructivo"}, {value: "form", label: "Con formulario"}, {value: "lg", label: "Grande"}, {value: "fullscreen", label: "Fullscreen"}, {value: "scroll", label: "Con scroll"}]}), field("title", "Título", "text", "Revisar operación"), field("message", "Contenido", "text", "Los cambios se aplican solo a esta demostración."), field("width", "Ancho CSS", "text", "420px"), field("outside", "Cerrar clic exterior", "boolean", true), field("escape", "Cerrar con Escape", "boolean", true), field("buttons", "Acciones", "select", "2", {options: [{value: "1", label: "Solo aceptar"}, {value: "2", label: "Cancelar + aceptar"}]})],
    variants: [{label: "Confirmación", values: {type: "confirm"}}, {label: "Destructivo", values: {type: "danger"}}, {label: "Con formulario", values: {type: "form"}}],
    render: () => '<div class="action-row"><button class="btn-primary" data-open>Abrir modal</button><button class="btn-ghost" data-focus-test>Probar retorno de foco</button></div><output class="demo-output" role="status">El modal bloquea el fondo y atrapa Tab; al cerrar devuelve el foco.</output>',
    mount(root, c) {
      function open() {
        const isForm = c.type === "form", body = isForm ? '<form data-modal-form><label>Concepto<input name="concept" required autofocus value="Compra de materiales"></label><label>Monto<input name="amount" type="number" min="1" value="1250"></label><p class="form-err hidden" data-error></p></form>' : c.type === "scroll" ? '<p>' + esc(c.message) + '</p>' + Array.from({length: 18}, (_, i) => '<div class="item"><div class="item-main"><div class="item-title">Línea de detalle ' + (i + 1) + '</div><div class="item-meta">Contenido desplazable sin perder el título.</div></div></div>').join("") : '<p class="dialog-msg">' + esc(c.message) + "</p>";
        const actions = (c.buttons === "2" ? [{label: "Cancelar", value: false}] : []).concat([{label: c.type === "danger" ? "Eliminar" : isForm ? "Guardar" : "Aceptar", primary: c.type !== "danger", danger: c.type === "danger", value: true, keepOpen: isForm, onClick: (close, panel) => { if (isForm) { const input = panel.querySelector('[name="concept"]'); if (!input.value.trim()) { panel.querySelector("[data-error]").textContent = "El concepto es obligatorio."; panel.querySelector("[data-error]").classList.remove("hidden"); input.focus(); return false; } close({concept: input.value, amount: panel.querySelector('[name="amount"]').value}); } }}]);
        const h = ERP.modal({title: c.title, bodyHTML: body, size: c.type === "lg" ? "lg" : c.type === "form" ? undefined : "sm", fullscreen: c.type === "fullscreen", scroll: c.type === "scroll", outside: c.outside, escape: c.escape, actions});
        if (!c.width.includes("420") && c.type !== "fullscreen") h.el.style.maxWidth = c.width;
        h.result.then((v) => { q(root, ".demo-output").textContent = "Resultado: " + JSON.stringify(v) + " · foco devuelto al disparador"; });
      }
      click(root, "[data-open]", open); click(root, "[data-focus-test]", open);
    },
    code: (c) => 'const modal = ERP.modal({\n  title: ' + JSON.stringify(c.title) + ',\n  message: ' + JSON.stringify(c.message) + ',\n  size: "' + (c.type === "lg" ? "lg" : "sm") + '", fullscreen: ' + (c.type === "fullscreen") + ', scroll: ' + (c.type === "scroll") + ',\n  outside: ' + c.outside + ', escape: ' + c.escape + ',\n  actions: [{label:"Cancelar",value:false},{label:"Aceptar",primary:true,value:true}]\n});\nconst result = await modal.result; // null al descartar',
  }, doc("ERP.modal({title,message/bodyHTML,size,fullscreen,scroll,outside,escape,actions,onMount})", [["result", "Promise con el value de la acción o null al cerrar."], ["close(value)", "Cierre programático; devuelve foco y libera la capa."]], {a11y: "role=dialog, aria-modal, título enlazado, focus trap, Escape solo capa superior y retorno al opener.", limitations: "bodyHTML es para markup interno confiable; message escapa texto de usuario."}));

  D("overlays", "sheets", "Sheets y drawers", "Bottom sheet expandible, bottom sheet con pie fijo de acciones, drawers laterales y panel no modal; apertura/cierre reales.", {
    render: () => '<div class="action-row"><button class="btn-primary" data-sheet>Bottom sheet</button><button class="btn-primary" data-sheet-footer>Bottom sheet con pie fijo</button><button class="btn-ghost" data-left>Drawer izquierdo</button><button class="btn-ghost" data-right>Drawer derecho modal</button><button class="btn-ghost" data-right-footer>Drawer con pie fijo</button><button class="btn-ghost" data-nonmodal>Panel no modal</button></div><output class="demo-output">Sheet: arrastra el asa o doble clic para expandir. Bottom sheet con pie fijo: cuerpo desplazable y acciones inferiores siempre visibles.</output><div id="demo-lab-sheet" class="sheet-backdrop hidden"><div class="sheet" role="dialog" aria-modal="true"><div class="sheet-grip"></div><button class="sheet-close" data-sheet-close aria-label="Cerrar">' + icon("x") + '</button><h3>Detalle del gasto</h3><p>Bottom sheet real del kit. Doble clic en el título o arrastre vertical para expandir.</p><label>Nota editable<textarea rows="3">Revisado por administración.</textarea></label><div class="sheet-actions"><button class="btn-ghost" data-expand>Expandir / contraer</button><button class="btn-primary" data-sheet-close>Listo</button></div></div></div><div id="demo-lab-sheet-footer" class="sheet-backdrop hidden"><div class="sheet has-footer" role="dialog" aria-modal="true" aria-labelledby="demoSheetFooterTitle"><div class="sheet-grip"></div><button class="sheet-close" data-sheet-footer-close aria-label="Cerrar">' + icon("x") + '</button><h3 id="demoSheetFooterTitle">Nuevo registro · pie fijo</h3><div class="sheet-body"><p>Bottom sheet con cabecera fija, cuerpo desplazable y barra inferior fija con Cancelar y Guardar, igual que el formulario de crear cotización.</p><form data-sheet-footer-form><label>Nombre del registro<input name="sheet_name" value="Registro de demostración" autofocus></label><label>Notas<textarea rows="2">Contenido editable de ejemplo.</textarea></label><p class="form-err hidden" data-sheet-footer-error role="alert"></p></form>' + Array.from({length: 15}, (_, i) => '<div class="item"><div class="item-main"><div class="item-title">Detalle ' + (i + 1) + '</div><div class="item-meta">Contenido para demostrar que el pie permanece fijo mientras el cuerpo se desplaza.</div></div></div>').join("") + '</div><div class="sheet-footer" role="group" aria-label="Acciones del formulario"><button type="button" class="btn-ghost" data-sheet-footer-cancel>Cancelar</button><button type="button" class="btn-primary" data-sheet-footer-save>Guardar</button></div></div></div><div id="demo-lab-left" class="drawer-backdrop hidden"><aside class="drawer left" role="dialog" aria-modal="false" aria-label="Navegación"><h3>Drawer izquierdo</h3><p class="hint">Panel lateral no modal: no bloquea el fondo.</p><button class="btn-ghost" data-drawer-close>Cerrar</button></aside></div>',
    mount(root, c, ctx) {
      click(root, "[data-sheet]", () => openSheet("demo-lab-sheet")); click(root, "[data-left]", () => ERP.openDrawer("demo-lab-left"));
      click(root, "[data-expand]", () => q(root, "#demo-lab-sheet .sheet").classList.toggle("expanded"));
      click(root, "[data-sheet-footer]", () => {
        const sheet = q(root, "#demo-lab-sheet-footer");
        const err = sheet.querySelector("[data-sheet-footer-error]"); if (err) { err.textContent = ""; err.classList.add("hidden"); }
        openSheet("demo-lab-sheet-footer");
        const input = sheet.querySelector('[name="sheet_name"]'); if (input) setTimeout(() => { try { input.focus(); } catch (e) {} }, 60);
      });
      click(root, "[data-sheet-footer-cancel]", () => { closeSheet("demo-lab-sheet-footer"); q(root, ".demo-output").textContent = "Bottom sheet con pie fijo cancelado"; toast("Bottom sheet cancelado"); });
      click(root, "[data-sheet-footer-close]", () => { closeSheet("demo-lab-sheet-footer"); q(root, ".demo-output").textContent = "Bottom sheet con pie fijo cancelado"; toast("Bottom sheet cancelado"); });
      click(root, "[data-sheet-footer-save]", () => {
        const sheet = q(root, "#demo-lab-sheet-footer");
        const input = sheet.querySelector('[name="sheet_name"]');
        const err = sheet.querySelector("[data-sheet-footer-error]");
        if (!input || !input.value.trim()) {
          if (err) { err.textContent = "El nombre es obligatorio."; err.classList.remove("hidden"); }
          if (input) input.focus();
          return;
        }
        const value = input.value.trim();
        if (err) err.classList.add("hidden");
        closeSheet("demo-lab-sheet-footer");
        q(root, ".demo-output").textContent = "Bottom sheet guardado: " + value;
        toast("Guardado local del bottom sheet", {type: "success"});
      });
      click(root, "[data-right]", () => ERP.drawer({title: "Drawer derecho modal", modal: true, bodyHTML: '<p>Bloquea fondo, atrapa foco y cierra con Escape o clic exterior.</p><label>Campo editable<input value="Valor de detalle"></label>'}));
      click(root, "[data-right-footer]", () => {
        const out = q(root, ".demo-output");
        const rows = Array.from({length: 15}, (_, i) => '<div class="item"><div class="item-main"><div class="item-title">Detalle ' + (i + 1) + '</div><div class="item-meta">Contenido para demostrar que el pie permanece fijo mientras el cuerpo se desplaza.</div></div></div>').join("");
        ERP.drawer({
          title: "Editar registro · pie fijo",
          modal: true,
          bodyHTML: '<p>Drawer modal con cabecera fija, cuerpo desplazable y barra inferior fija con Cancelar y Guardar (mismo patrón que el formulario de crear cotización).</p>'
            + '<form data-drawer-form><label>Nombre del registro<input name="drawer_name" value="Registro de demostración" autofocus></label>'
            + '<label>Descripción<textarea rows="2">Contenido editable de ejemplo.</textarea></label>'
            + '<p class="form-err hidden" data-drawer-error role="alert"></p></form>' + rows,
          actions: [
            {label: "Cancelar", value: null},
            {label: "Guardar", primary: true, keepOpen: true, onClick: (close, panel) => {
              const input = panel.querySelector('[name="drawer_name"]');
              const err = panel.querySelector("[data-drawer-error]");
              if (!input || !input.value.trim()) {
                if (err) { err.textContent = "El nombre es obligatorio."; err.classList.remove("hidden"); }
                if (input) input.focus();
                return false;
              }
              close({name: input.value.trim()});
            }}
          ],
          onMount: (panel) => { const input = panel.querySelector('[name="drawer_name"]'); if (input) setTimeout(() => { try { input.focus(); } catch (e) {} }, 50); },
          onClose: (v) => {
            if (v && v.name) { out.textContent = "Drawer guardado: " + v.name; toast("Guardado local del drawer", {type: "success"}); }
            else { out.textContent = "Drawer con pie fijo cancelado"; toast("Drawer cancelado"); }
          }
        });
      });
      click(root, "[data-nonmodal]", () => ERP.drawer({title: "Panel no modal", modal: false, bodyHTML: '<p>aria-modal=false; el resto de la página sigue disponible y no se bloquea el scroll.</p><button class="btn-primary" data-panel-action>Acción dentro del panel</button>', onMount: (panel) => { panel.querySelector("[data-panel-action]").addEventListener("click", () => toast("Acción del panel no modal")); }}));
      ctx.clean(() => { closeSheet("demo-lab-sheet"); closeSheet("demo-lab-sheet-footer"); ERP.closeDrawer("demo-lab-left"); });
    },
    code: () => '<div class="sheet-backdrop hidden" id="formSheet">\n  <div class="sheet has-footer" role="dialog" aria-modal="true">\n    <div class="sheet-grip"></div><h3>Nuevo registro</h3>\n    <div class="sheet-body">… formulario desplazable …</div>\n    <div class="sheet-footer" role="group" aria-label="Acciones del formulario">\n      <button class="btn-ghost">Cancelar</button><button class="btn-primary">Guardar</button>\n    </div>\n  </div>\n</div>\nopenSheet("formSheet"); closeSheet("formSheet");\nERP.openDrawer("detailDrawer"); ERP.closeDrawer("detailDrawer");\nconst modalDrawer = ERP.drawer({title:"Detalle", modal:true, bodyHTML:"…"});',
  }, doc("openSheet/closeSheet · .sheet.has-footer · ERP.openDrawer(id,{modal}) · ERP.drawer(opts)", [["has-footer", "Variante de bottom sheet con cabecera fija, cuerpo desplazable (.sheet-body) y pie fijo (.sheet-footer)."], ["expanded", ".sheet.expanded lleva el sheet a pantalla completa."], ["modal", "true bloquea y atrapa; false mantiene panel no modal."], ["actions / footerHTML", "El drawer también admite barra fija inferior con acciones o HTML propio."]], {a11y: "Sheet/drawer modal con foco gestionado; bottom sheet con pie fijo usa role=group y botones reales; Escape cierra y devuelve foco."}));

  D("overlays", "floating", "Popover, dropdown, context menu y tooltip", "Flotantes anclados con posición, teclado y acciones; tooltip accesible por hover/focus.", {
    render: () => '<div class="action-row"><button class="btn-primary" data-pop>Popover</button><button class="btn-ghost" data-menu aria-haspopup="menu">Dropdown ▾</button><button class="btn-ghost" data-context>Menú contextual (clic derecho)</button><button class="btn-ghost" data-tooltip="Información complementaria visible también con foco">Tooltip hover/focus</button></div><output class="demo-output" role="status">Escape cierra solo el flotante superior y devuelve el foco al ancla.</output>',
    mount(root) {
      const out = q(root, ".demo-output");
      click(root, "[data-pop]", (e) => { const el = ERP.popover(e.currentTarget, '<div class="popover-content"><strong>Resumen del registro</strong><p>Popover no modal con contenido interactivo.</p><button class="btn-primary btn-sm" data-pop-action>Marcar revisado</button></div>'); if (el) el.querySelector("[data-pop-action]").addEventListener("click", () => { out.textContent = "Marcado revisado"; ERP.closePopover(); }); });
      const items = [{label: "Ver detalle", onClick: () => { out.textContent = "Detalle"; }}, {label: "Duplicar", onClick: () => { out.textContent = "Duplicado"; }}, {label: "Acción deshabilitada", disabled: true}, {label: "Eliminar", danger: true, onClick: () => { out.textContent = "Eliminación simulada"; }}];
      click(root, "[data-menu]", (e) => ERP.menu(e.currentTarget, items));
      q(root, "[data-context]").addEventListener("contextmenu", (e) => { e.preventDefault(); ERP.menu(e.currentTarget, items); });
    },
    code: () => 'ERP.popover(anchor, "<p>Contenido interno confiable</p>");\nERP.menu(anchor, [\n  {label:"Editar", onClick: edit},\n  {label:"Eliminar", danger:true, onClick: remove}\n]);\nERP.closePopover();\n// Tooltip CSS: <button data-tooltip="Ayuda">…</button>',
  }, doc("ERP.popover · ERP.menu · ERP.closePopover · [data-tooltip]", [["items", "Acciones con danger/disabled y callback real."], ["anchor", "Elemento usado para posición y retorno de foco."]], {a11y: "Menú role=menu con flechas; tooltip también visible al enfocar, no solo hover."}));

  D("overlays", "palette", "Command palette y selector de registros", "Búsqueda de acciones y selección de contactos con datos locales.", {
    render: () => '<div class="action-row"><button class="btn-primary" data-palette>Command palette (Ctrl+K)</button><button class="btn-ghost" data-record>Selector de registros</button></div><output class="demo-output" role="status">Ninguna selección todavía.</output>',
    mount(root, c, ctx) {
      const open = () => ERP.commandPalette([{label: "Crear gasto local", sub: "Acción", onSelect: () => toast("Crear gasto (demo)")}, {label: "Mostrar resumen", sub: "Acción", onSelect: () => { q(root, ".demo-output").textContent = "Resumen: 24 registros · RD$ 48,250.00"; }}, {label: "Simular error", sub: "Prueba", onSelect: () => toast("Error simulado", true)}]);
      click(root, "[data-palette]", open);
      const key = (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); open(); } }; document.addEventListener("keydown", key); ctx.clean(() => document.removeEventListener("keydown", key));
      click(root, "[data-record]", () => ERP.recordPicker({title: "Seleccionar contacto", records: [{id: 1, label: "Suplidor Central SRL", meta: "RNC 131246796 · Proveedor"}, {id: 2, label: "Comercial Pérez", meta: "RNC 101010632 · Cliente/Proveedor"}, {id: 3, label: "Rosa Jiménez", meta: "Empleado · Nómina"}], onSelect: (r) => { q(root, ".demo-output").textContent = "Contacto seleccionado: " + r.label; }}));
    },
    code: () => 'ERP.commandPalette([{label:"Crear gasto", sub:"Acción", onSelect:create}]);\nconst picker = ERP.recordPicker({\n  records: [{id:1,label:"Suplidor Central",meta:"RNC 131246796"}],\n  onSelect: (record) => console.log(record)\n});',
  }, doc("ERP.commandPalette(items) · ERP.recordPicker({records,onSelect})", [["records", "[{id,label,meta}], filtrados localmente."], ["onSelect", "Recibe el registro elegido; no escribe en backend."]], {a11y: "Combobox, listbox, ↑/↓/Enter/Escape, foco atrapado en el modal de registros."}));

  /* 7. Loaders */
  D("loaders", "spinners", "Spinners y simulación de carga", "Spinner inline, botón, sección, página y loading overlay con duración y resultado configurables.", {
    config: [field("duration", "Duración (ms)", "number", 1600), field("result", "Estado posterior", "select", "success", {options: [{value: "success", label: "Éxito"}, {value: "error", label: "Error"}]})],
    render: () => '<div class="action-row"><span class="spinner sm" role="img" aria-label="Cargando"></span><span class="spinner" role="img" aria-label="Cargando"></span><span class="spinner lg" role="img" aria-label="Cargando"></span><span class="spinner sm inline"></span><span>Spinner inline</span></div><div class="action-row demo-block"><button class="btn-primary" data-button>Button loader</button><button class="btn-ghost" data-section>Section loader</button><button class="btn-ghost" data-page>Page loader</button><button class="btn-ghost" data-overlay>Loading overlay</button></div><div class="card loading-region" data-region><strong>Sección de resultados</strong><p class="hint">El contenido reaparece con el estado configurado.</p></div><output class="demo-output" role="status"></output>',
    mount(root, c, ctx) {
      const out = q(root, ".demo-output"), region = q(root, "[data-region]");
      function finish(kind) { out.textContent = "Carga " + kind + " finalizada: " + c.result; toast(c.result === "success" ? "Datos cargados" : "No se pudieron cargar los datos", c.result === "error" ? true : {type: "success"}); }
      click(root, "[data-button]", (e) => { const b = e.currentTarget; ERP.setBtnLoading(b, true, "Cargando…"); ctx.delay(+c.duration, () => { ERP.setBtnLoading(b, false); finish("de botón"); }); });
      click(root, "[data-section]", () => { const old = region.innerHTML; region.innerHTML = '<div class="section-loader"><span class="spinner"></span>Cargando sección…</div>'; ctx.delay(+c.duration, () => { region.innerHTML = old + '<p class="field-success">Resultado: ' + c.result + "</p>"; finish("de sección"); }); });
      click(root, "[data-page]", () => { loadingStart(); ctx.delay(+c.duration, () => { loadingEnd(); finish("de página"); }); });
      click(root, "[data-overlay]", () => { const o = document.createElement("div"); o.className = "loading-overlay"; o.innerHTML = '<span class="spinner"></span>'; region.appendChild(o); ctx.delay(+c.duration, () => { o.remove(); finish("overlay"); }); });
    },
  }, doc(".spinner(.sm/.lg/.inline) · ERP.setBtnLoading · loadingStart/loadingEnd · .loading-overlay", [["duration", "Simula latencia real con temporizador cancelable al reset."], ["page", "El loader global muestra barra ya y overlay tras 900ms."]], {a11y: "Spinner con nombre accesible; resultado anunciado role=status."}));

  D("loaders", "progress", "Progreso lineal y circular", "Progreso determinado con aria-valuenow y estado posterior de éxito/error.", {
    config: [field("duration", "Duración (ms)", "number", 2000), field("result", "Resultado", "select", "success", {options: options(["success", "error"])})],
    render: () => '<button class="btn-primary" data-start>Iniciar progreso</button><div class="demo-block"><div class="progress" role="progressbar" aria-label="Progreso lineal" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" data-linear><span></span></div><output class="progress-value" data-value>0%</output></div><div class="progress circular" role="progressbar" aria-label="Progreso circular" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" data-circular><svg viewBox="0 0 80 80"><circle class="track" cx="40" cy="40" r="33"></circle><circle class="fill" cx="40" cy="40" r="33" stroke-dasharray="207.35" stroke-dashoffset="207.35"></circle></svg></div><output class="demo-output" role="status"></output>',
    mount(root, c, ctx) {
      click(root, "[data-start]", () => {
        const start = Date.now(), linear = q(root, "[data-linear]"), fill = q(root, "[data-circular] .fill"), circle = q(root, "[data-circular]");
        function tick() { const p = Math.min(100, Math.round((Date.now() - start) / +c.duration * 100)); q(linear, "span").style.width = p + "%"; linear.setAttribute("aria-valuenow", p); q(root, "[data-value]").textContent = p + "%"; fill.style.strokeDashoffset = String(207.35 * (1 - p / 100)); circle.setAttribute("aria-valuenow", p); if (p < 100) ctx.delay(40, tick); else { linear.classList.add(c.result); q(root, ".demo-output").textContent = "Progreso completado con estado " + c.result; } }
        tick();
      });
    },
  }, doc(".progress>span · .progress.circular · aria-valuenow", [["duration", "Duración de simulación; el valor avanza en tiempo real."], ["result", "Clase semántica success/error al finalizar."]], {a11y: "role=progressbar con min/max/now actualizados."}));

  D("loaders", "skeletons", "Skeletons y carga prolongada", "Texto, tarjeta, tabla, formulario, imagen y lista; transición a contenido o error.", {
    config: [field("duration", "Duración (ms)", "number", 1800), field("result", "Resultado", "select", "success", {options: options(["success", "error"])})],
    render: () => '<button class="btn-primary" data-start>Simular carga prolongada</button><div data-skeletons class="demo-block"></div><output class="demo-output" role="status"></output>',
    mount(root, c, ctx) {
      const box = q(root, "[data-skeletons]"), out = q(root, ".demo-output");
      const skel = '<div class="skel skel-text"></div><div class="skel skel-text" style="width:72%"></div><div class="skel skel-card"></div><div class="skel skel-table-row"></div><div class="skel skel-table-row"></div><div class="row-2"><div class="skel skel-form"></div><div class="skel skel-form"></div></div><div class="skel skel-image"></div><div class="skel skel-card"></div>';
      const draw = () => { box.innerHTML = skel; out.textContent = "Cargando…"; ctx.delay(+c.duration, () => { if (c.result === "success") { box.innerHTML = '<div class="item"><span class="avatar">SC</span><div class="item-main"><div class="item-title">Datos cargados</div><div class="item-meta">Texto, tarjetas, tabla y formularios ya disponibles.</div></div></div><div class="banner success">La carga terminó correctamente.</div>'; out.textContent = "Skeleton → contenido real"; } else { box.innerHTML = '<div class="empty"><strong>No se pudo cargar</strong><p>Comprueba la conexión.</p><button class="btn-ghost" data-retry>Reintentar</button></div>'; q(box, "[data-retry]").addEventListener("click", draw); out.textContent = "Skeleton → error recuperable"; } }); };
      click(root, "[data-start]", draw); draw();
    },
  }, doc(".skel · .skel-text/.skel-card/.skel-form/.skel-image/.skel-table-row", [], {statesText: "Loading prolongado, success con contenido y error con reintento real.", a11y: "Shimmer desactivado con reduced motion; resultado textual anunciado."}));

  /* 8. Notificaciones */
  D("notifications", "toasts", "Toasts", "Success, error, warning, info, acción y persistente, con duración configurable.", {
    config: [field("type", "Tipo", "select", "success", {options: options(["success", "error", "warning", "info"])}), field("message", "Mensaje", "text", "Cambios guardados correctamente"), field("duration", "Duración ms (0 persistente)", "number", 3200), field("action", "Incluir acción", "boolean", false)],
    render: () => '<div class="action-row"><button class="btn-primary" data-show>Mostrar toast</button><button class="btn-ghost" data-persistent>Mostrar persistente</button><button class="btn-ghost" data-dismiss>Descartar</button></div><output class="demo-output" role="status">Los toasts quedan por encima de los overlays (--z-toast).</output>',
    mount(root, c) {
      const show = (persistent) => { toast(c.message, {type: c.type === "error" ? undefined : c.type, ms: persistent ? 0 : +c.duration, actionLabel: c.action ? "Deshacer" : undefined, onAction: c.action ? () => { q(root, ".demo-output").textContent = "Acción Deshacer ejecutada"; } : undefined}); if (c.type === "error") { const t = document.getElementById("toast"); t.classList.add("err"); } };
      click(root, "[data-show]", () => show(false)); click(root, "[data-persistent]", () => show(true)); click(root, "[data-dismiss]", () => document.getElementById("toast").classList.add("hidden"));
    },
    code: (c) => 'toast(' + JSON.stringify(c.message) + ', ' + (c.type === "error" ? "true" : '{type:"' + c.type + '", ms:' + c.duration + (c.action ? ', actionLabel:"Deshacer", onAction:undo' : "") + "}") + ";\n// Persistente: toast(mensaje, {ms:0});",
  }, doc("toast(msg, true | {type,ms,actionLabel,onAction})", [["type", "success/warning/info; true o .err para error."], ["ms", "0 mantiene el toast hasta descartarlo o reemplazarlo."]], {a11y: "Mensaje textual visible; el tipo no depende solo del color. El contenedor se marca role=status/alert en la implementación."}));

  D("notifications", "feedback", "Alertas, banners y estados de página", "Alert, banner, feedback inline, empty, no results, offline, permisos, error y success con acciones.", {
    config: [field("state", "Estado", "select", "empty", {options: options(["success", "info", "warning", "error", "empty", "no-results", "offline", "permission"])}), field("query", "Texto de filtro", "text", "proveedor inexistente")],
    render: (c) => '<div data-state></div><div class="demo-block"><h4>Feedback inline persistente</h4><div class="banner success" role="status">✓ Los datos se guardaron correctamente.</div><div class="banner warning" role="alert">⚠ Hay 3 registros por revisar.</div><div class="banner error" role="alert">No se pudo completar la última sincronización.</div><div class="banner info">La exportación conserva el formato DGII.</div></div>',
    mount(root, c) {
      const map = {
        success: ["✓ Operación completada", "El registro quedó actualizado.", "success"], info: ["Información", "Hay una nueva versión del reporte.", "info"], warning: ["Revisión necesaria", "Faltan datos fiscales en dos líneas.", "warning"], error: ["Error al procesar", "No se modificó ningún dato. Puedes reintentar.", "error"],
        empty: ["Aún no hay registros", "Crea el primero para comenzar.", "empty"], "no-results": ["Sin resultados", "No hay coincidencias para «" + c.query + "».", "empty"], offline: ["Sin conexión", "Tus cambios locales se conservan; reintenta al volver la red.", "offline"], permission: ["Permiso denegado", "Solicita acceso a un administrador.", "permission"],
      };
      const v = map[c.state], action = ["error", "offline"].includes(c.state) ? '<button class="btn-primary btn-sm" data-retry>Reintentar</button>' : c.state === "empty" ? '<button class="btn-primary btn-sm" data-create>Crear registro</button>' : c.state === "no-results" ? '<button class="btn-ghost btn-sm" data-clear>Limpiar filtro</button>' : "";
      q(root, "[data-state]").innerHTML = '<div class="' + (["empty", "no-results", "offline", "permission"].includes(c.state) ? "empty state-" + c.state : "banner " + v[2]) + '" role="' + (c.state === "error" ? "alert" : "status") + '"><div class="state-illustration" aria-hidden="true">' + ({success: "✓", info: "i", warning: "!", error: "×", empty: "▤", "no-results": "⌕", offline: "↯", permission: "🔒"}[c.state]) + '</div><strong>' + esc(v[0]) + '</strong><p>' + esc(v[1]) + '</p>' + action + "</div>";
      const retry = q(root, "[data-retry]"); if (retry) retry.addEventListener("click", () => toast("Reintento ejecutado", {type: "info"}));
      const create = q(root, "[data-create]"); if (create) create.addEventListener("click", () => { q(root, "[data-state]").innerHTML = '<div class="banner success">Registro local creado ✓</div>'; });
      const clear = q(root, "[data-clear]"); if (clear) clear.addEventListener("click", () => { q(root, "[data-state]").innerHTML = '<div class="item"><div class="item-main"><div class="item-title">Filtro restablecido</div><div class="item-meta">24 registros disponibles</div></div></div>'; });
    },
  }, doc(".banner.success/info/warning/error · .empty · role=status/alert", [["state", "Composición semántica y acción asociada."]], {a11y: "Icono + título + texto; error con role=alert y acciones nativas."}));

  /* 12. Motion */
  D("motion", "catalog", "Animaciones y motion", "Fade, slide, scale, overlays, listas, hover/press/focus y transiciones con parámetros reales.", {
    config: [field("duration", "Duración (s)", "number", 0.25), field("easing", "Easing", "select", "var(--ease-out)", {options: ["var(--ease-out)", "var(--ease-in-out)", "var(--ease-spring)", "linear"].map((v) => ({value: v, label: v}))}), field("direction", "Dirección slide", "select", "up", {options: options(["up", "left", "right"])}), field("intensity", "Intensidad", "number", 1)],
    render: () => '<div class="action-row"><button class="btn-mini" data-anim="anim-fade">Fade</button><button class="btn-mini" data-anim="anim-scale">Scale</button><button class="btn-mini" data-slide>Slide</button><button class="btn-mini" data-backdrop>Backdrop</button><button class="btn-mini" data-modal>Modal</button><button class="btn-mini" data-drawer>Drawer</button><button class="btn-mini" data-sheet>Bottom sheet</button><button class="btn-mini" data-pop>Popover/dropdown</button><button class="btn-mini" data-toast>Toast</button></div><div class="demo-motion-stage"><div class="demo-motion-box anim-hover anim-press" data-box tabindex="0">Caja animable<small>hover / press / focus</small></div></div><div class="action-row"><button class="btn-ghost" data-add>List enter</button><button class="btn-ghost" data-remove>List exit</button><button class="btn-ghost" data-expand>Expand/collapse</button><button class="btn-ghost" data-loading>Loading transition</button></div><div data-list></div><div class="acc-panel hidden" data-expand-panel>Contenido expandible con transición de entrada.</div><div data-loading-box class="demo-block"></div><div class="action-row demo-block"><span class="spinner sm"></span><div class="progress" style="flex:1"><span style="width:65%"></span></div><div class="skel skel-text" style="width:100px"></div></div><p class="hint">Con prefers-reduced-motion las animaciones no esenciales se desactivan; el uso no depende del movimiento.</p>',
    mount(root, c, ctx) {
      const box = q(root, "[data-box]");
      function animate(cls) { box.className = "demo-motion-box " + cls; void box.offsetWidth; box.className = "demo-motion-box anim-hover anim-press " + cls; }
      qa(root, "[data-anim]").forEach((b) => b.addEventListener("click", () => animate(b.dataset.anim)));
      click(root, "[data-slide]", () => animate(c.direction === "left" ? "anim-slide-left" : c.direction === "right" ? "anim-slide-right" : "anim-slide-up"));
      click(root, "[data-backdrop]", () => { const bd = q(root, ".demo-motion-stage"); bd.classList.remove("anim-backdrop"); void bd.offsetWidth; bd.classList.add("anim-backdrop"); });
      click(root, "[data-modal]", () => ERP.modal({title: "Motion modal", message: "Animación dialogIn con los tokens configurados.", actions: [{label: "Cerrar", primary: true}]}));
      click(root, "[data-drawer]", () => ERP.drawer({title: "Motion drawer", bodyHTML: "<p>Transición lateral.</p>", modal: true}));
      click(root, "[data-sheet]", () => { if (!q(root, "#motion-sheet")) { const d = document.createElement("div"); d.id = "motion-sheet"; d.className = "sheet-backdrop hidden"; d.innerHTML = '<div class="sheet" role="dialog" aria-modal="true"><div class="sheet-grip"></div><h3>Motion sheet</h3><button class="btn-primary" data-sheet-close>Cerrar</button></div>'; root.appendChild(d); } openSheet("motion-sheet"); });
      click(root, "[data-pop]", (e) => ERP.menu(e.currentTarget, [{label: "Popover animado", onClick: () => toast("Acción")}]));
      click(root, "[data-toast]", () => toast("Toast con transición de entrada"));
      click(root, "[data-add]", () => { const item = document.createElement("div"); item.className = "item anim-list-enter"; item.textContent = "Elemento " + (q(root, "[data-list]").children.length + 1); q(root, "[data-list]").appendChild(item); });
      click(root, "[data-remove]", () => { const item = q(root, "[data-list]").lastElementChild; if (item) { item.classList.add("anim-list-exit"); ctx.delay(+c.duration * 1000, () => item.remove()); } });
      click(root, "[data-expand]", () => q(root, "[data-expand-panel]").classList.toggle("hidden"));
      click(root, "[data-loading]", () => { const b = q(root, "[data-loading-box]"); b.innerHTML = '<div class="skel skel-card"></div>'; ctx.delay(800, () => { b.innerHTML = '<div class="banner success anim-fade">Contenido cargado</div>'; }); });
    },
    code: (c) => ':root {\n  --dur: ' + c.duration + 's;\n  --ease-out: ' + c.easing + ';\n  --motion-intensity: ' + c.intensity + ';\n}\n// Clases: anim-fade, anim-slide-up/left/right, anim-scale,\n// anim-backdrop, anim-list-enter/exit, anim-hover, anim-press.\n@media (prefers-reduced-motion:reduce) { /* sin animación */ }',
  }, doc("--dur* · --ease-* · --motion-intensity · .anim-*", [["duration", "Aplicado a --dur en el frame de preview."], ["intensity", "Escala el desplazamiento de slides/listas/hover."]], {a11y: "prefers-reduced-motion respetado; foco no depende de animación."}));

  /* 13. Adicionales */
  D("additional", "accordion", "Accordion y collapsible", "Paneles expandibles con estado accesible y modo simple/múltiple.", {
    config: [field("single", "Solo uno abierto", "boolean", true)],
    render: () => '<div data-accordion></div><button class="btn-ghost demo-block" data-collapse aria-expanded="false">Collapsible independiente</button><div class="acc-panel hidden" data-collapse-panel>Contenido auxiliar que puede mostrarse u ocultarse sin navegar.</div>',
    mount(root, c, ctx) {
      const acc = ERP.accordion(q(root, "[data-accordion]"), {single: c.single, items: [{title: "Datos generales", content: "Nombre, documento y moneda del registro.", open: true}, {title: "Información fiscal", content: "RNC, e-NCF, ITBIS y retenciones."}, {title: "Accesibilidad y responsive", content: "El panel conserva foco y funciona a 320px."}]}); ctx.clean(acc.destroy);
      click(root, "[data-collapse]", (e) => { const open = q(root, "[data-collapse-panel]").classList.toggle("hidden") === false; e.currentTarget.setAttribute("aria-expanded", String(open)); });
    },
    code: (c) => 'const accordion = ERP.accordion(element, {\n  single: ' + c.single + ',\n  items: [{title:"Datos generales",content:"…",open:true}],\n  onChange: (index, open) => {}\n});\naccordion.destroy();',
  }, doc("ERP.accordion(el,{items,single,onChange})", [["items", "[{title,content/html,open}]."], ["single", "Cierra los demás al abrir uno."]], {a11y: "button aria-expanded; paneles asociados y foco que no se mueve al abrir."}));

  D("additional", "chips", "Badges, tags, chips y search filters", "Indicadores semánticos, filtros activos y chips removibles con resultados reales.", {
    render: () => '<div class="action-row"><span class="badge success">Pagado</span><span class="badge warning">Pendiente</span><span class="badge error">Vencido</span><span class="badge info">Importado</span><span class="badge badge-neutral">Borrador</span><span><i class="status-dot inline ok"></i>En línea</span></div><div class="filter-chips" data-filters><button class="chip active" data-filter="all">Todos</button><button class="chip" data-filter="paid">Pagados</button><button class="chip" data-filter="pending">Pendientes</button></div><div class="action-row" data-tags><span class="tag">Este mes <button data-remove-tag aria-label="Quitar filtro Este mes">×</button></span><span class="tag">Monto &gt; RD$ 1,000 <button data-remove-tag aria-label="Quitar filtro de monto">×</button></span></div><div data-results></div>',
    mount(root) {
      const records = [{name: "Combustible", status: "pending"}, {name: "Papelería", status: "paid"}, {name: "Peaje", status: "paid"}, {name: "Hospedaje", status: "pending"}];
      function draw(filter) { q(root, "[data-results]").innerHTML = records.filter((r) => filter === "all" || r.status === filter).map((r) => '<div class="item"><div class="item-main"><div class="item-title">' + r.name + '</div></div><span class="badge ' + (r.status === "paid" ? "success" : "warning") + '">' + r.status + "</span></div>").join("") || '<div class="empty">Sin resultados</div>'; }
      qa(root, "[data-filter]").forEach((b) => b.addEventListener("click", () => { qa(root, "[data-filter]").forEach((x) => x.classList.toggle("active", x === b)); draw(b.dataset.filter); }));
      qa(root, "[data-remove-tag]").forEach((b) => b.addEventListener("click", () => { b.closest(".tag").remove(); toast("Filtro removido"); })); draw("all");
    },
  }, doc(".badge.* · .status-dot · .chip(.active) · .tag", [], {a11y: "Texto de estado y botón Quitar con aria-label; chip seleccionado también por fondo/forma."}));

  D("additional", "steps", "Progress steps y timeline", "Progreso por pasos navegable e historial cronológico.", {
    render: () => '<ol class="steps" data-steps></ol><div class="sheet-actions"><button class="btn-ghost" data-prev>← Anterior</button><button class="btn-primary" data-next>Siguiente →</button></div><output class="demo-output" role="status"></output><h3>Timeline</h3><ol class="timeline"><li><strong>Reporte creado</strong><time>15 dic 2026 · 09:12</time><p>4 facturas importadas.</p></li><li><strong>Revisión fiscal</strong><time>15 dic 2026 · 11:40</time><p>RNC y e-NCF verificados.</p></li><li><strong>Exportación 606</strong><time>15 dic 2026 · 12:05</time><p>TXT DGII generado.</p></li></ol>',
    mount(root) {
      const labels = ["Borrador", "Revisión", "Confirmación", "Exportado"]; let current = 0;
      function draw() { q(root, "[data-steps]").innerHTML = labels.map((l, i) => '<li class="step ' + (i < current ? "done" : i === current ? "active" : "") + '" data-step="' + (i + 1) + '" aria-current="' + (i === current ? "step" : "false") + '">' + l + "</li>").join(""); q(root, "[data-prev]").disabled = current === 0; q(root, "[data-next]").disabled = current === labels.length - 1; q(root, ".demo-output").textContent = "Paso " + (current + 1) + " de 4: " + labels[current]; }
      click(root, "[data-prev]", () => { current = Math.max(0, current - 1); draw(); }); click(root, "[data-next]", () => { current = Math.min(labels.length - 1, current + 1); draw(); }); draw();
    },
  }, doc(".steps>.step(.active/.done) · .timeline", [], {a11y: "aria-current=step y botones disabled en los extremos."}));

  D("additional", "pagination", "Paginación, tabs y breadcrumbs", "Paginador reutilizable, tabs con teclado y migas de pan con navegación activa.", {
    render: () => '<nav aria-label="Migas de pan" class="breadcrumbs"><a href="#erp" data-crumb="ERP">ERP</a><span aria-hidden="true">›</span><a href="#impuestos" data-crumb="Impuestos">Impuestos</a><span aria-hidden="true">›</span><strong aria-current="page">606</strong></nav><div data-tabs></div><div data-pager></div><output class="demo-output" role="status"></output>',
    mount(root, c, ctx) {
      const out = q(root, ".demo-output");
      qa(root, "[data-crumb]").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); out.textContent = "Navegar a " + a.dataset.crumb; }));
      const tabs = ERP.tabs(q(root, "[data-tabs]"), {items: [{id: "all", label: "Todos", count: 24, html: "<p>24 documentos del periodo.</p>"}, {id: "pending", label: "Pendientes", count: 7, html: "<p>7 documentos por revisar.</p>"}, {id: "paid", label: "Pagados", count: 17, html: "<p>17 documentos pagados.</p>"}], onChange: (id) => { out.textContent = "Tab activo: " + id; }}); ctx.clean(tabs.destroy);
      const pager = ERP.paginator(q(root, "[data-pager]"), {total: 47, pageSize: 5, onChange: (p) => { out.textContent = "Página " + p + " · registros " + ((p - 1) * 5 + 1) + "–" + Math.min(p * 5, 47); }}); ctx.clean(pager.destroy);
    },
    code: () => 'const pager = ERP.paginator(element, {\n  total: 47, pageSize: 5, onChange: (page) => load(page)\n});\nconst tabs = ERP.tabs(element, {items:[{id:"all",label:"Todos",html:"…"}]});\npager.destroy(); tabs.destroy();',
  }, doc("ERP.paginator · ERP.tabs · .breadcrumbs", [["onChange", "Página o tab activo; actualiza contenido real."]], {a11y: "Tabs con roving tabindex y flechas; breadcrumb nav con aria-current=page."}));

  D("additional", "calendar", "Calendario mensual y rango", "Calendario inline con mes navegable, hoy, limpiar y selección de fecha/rango.", {
    config: [field("mode", "Modo", "select", "single", {options: [{value: "single", label: "Fecha simple"}, {value: "range", label: "Rango"}]}), field("min", "Mínimo", "text", "2026-01-01"), field("max", "Máximo", "text", "2026-12-31")],
    render: () => '<div data-calendar></div><output class="demo-output" role="status"></output>',
    mount(root, c, ctx) {
      const cal = ERP.calendar(q(root, "[data-calendar]"), {mode: c.mode, value: c.mode === "range" ? "2026-12-05" : "2026-12-15", value2: c.mode === "range" ? "2026-12-20" : undefined, min: c.min, max: c.max, onChange: (v) => { q(root, ".demo-output").textContent = typeof v === "string" ? "Fecha: " + v : "Rango: " + v.start + " → " + v.end + (v.complete ? " ✓" : ""); }}); ctx.clean(cal.destroy);
    },
    code: (c) => 'const calendar = ERP.calendar(element, {\n  mode: "' + c.mode + '", value: "2026-12-15", min: "' + c.min + '", max: "' + c.max + '",\n  onChange: (value) => console.log(value)\n});\ncalendar.set("2026-12-01"); calendar.destroy();',
  }, doc("ERP.calendar(el,{mode,value,value2,min,max,onChange})", [["mode", "single o range."], ["set", "Reposiciona fecha y mes visible."]], {a11y: "Grid semántico, nombres ISO, días disabled y navegación con flechas."}));
})();
