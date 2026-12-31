# Plantilla de módulo + Kit UI del ERP

Copia esta carpeta a `modules/<tu-modulo>/`, renombra la carpeta, ajusta el
`id` (debe coincidir con la carpeta) en `module.json`, cambia la constante
`API` en `app/script.js` y la ruta `/erp/modules/mimodulo/` en `app/index.html`.
Al reiniciar el núcleo (`docker compose restart`) el módulo aparece en el
Home. Esta carpeta (`_template`) se ignora al descubrir módulos.

## Contrato del módulo

| Pieza | Qué es |
|---|---|
| `module.json` | Manifiesto: `id`, `name`, `version`, `description`, `entry` (backend), `app_dir`, `icon` (tu PWA 512), `order`. |
| `module.py` | Backend: `register(ctx)` → `{"init_db", "schema_version", "migrations", "routes", "dashboard", "tools", "search"}` (`init_db` es el paso v1; cada cambio de esquema futuro va en `migrations {n: fn}`). Rutas bajo `/erp/api/modules/<id>/` (el nucleo acepta tambien sin prefijo), tablas con tu prefijo en la BD de cada empresa (`tenants/<empresa>.db`, creada al activar la empresa; `init_db` corre en cada una), archivos propios en tu carpeta por empresa (`uploads/<empresa>/`, usa `ctx.tenant_id(conn)`). Ver el docstring de `module.py`. |
| `app/` | Tu página en `/erp/modules/<id>/`, con la sesión del núcleo compartida. |

## Kit UI del núcleo (central, no se copia)

El kit vive **una sola vez en el núcleo** (`/erp/app/design-tokens.css`,
`kit.css`, `kit.js`, `kit-ds.js`, `topbar.*`, `tabbar.*`, `spa.js`): tu página
solo carga esos assets en ese orden y escribe su lógica propia en
`app/script.js` usando `ERP.*`/`api()` del kit (ver las etiquetas `<script>`
de `app/index.html`). **No copies el kit a tu módulo ni a tu `style.css`**
(`.wrap`, botones, formularios, sheets, diálogos, calendarios, tablas,
badges, toasts, chat IA). El `style.css` de la plantilla está vacío a
propósito: solo añade especializaciones de dominio justificadas.

Componentes **obligatorios** (ver detalle y matriz en `docs/DESIGN_SYSTEM.md`
§12): tokens v2, `.wrap`, topbar/tabbar del núcleo, botones `.btn-*`,
formularios del kit, `.item`/`.card`/`.badge`, sheets del kit con
`openSheet`/`closeSheet`, `ERP.modal`/`confirmDialog`/`promptDialog`,
`toast`, `ERP.datePicker`/`calendar`, `ERP.dataTable` para tablas nuevas,
paginador compartido, loaders/skeletons y estados vacíos. Las
especializaciones existentes (tarjetas de Gastos, `inv-table` 606, nómina)
se conservan y solo consumen tokens.

La página demo de `app/index.html` muestra las piezas funcionando:

- **Carga:** barra superior + overlay con spinner si la API tarda >350 ms (`api()` ya lo incluye).
- **Toast:** `toast(msg)`, `toast(msg, true)` de error, o con acción: `toast("Eliminado", {actionLabel:"Deshacer", onAction:fn})`.
- **Sheets (modales inferiores):** markup `.sheet-backdrop > .sheet > .sheet-grip + h3`; `openSheet(id)`/`closeSheet(id)`; se cierran arrastrando agarradera/título, tocando fuera o con Esc.
- **Diálogos:** `await confirmDialog({title, message, confirmText, danger})` y `await promptDialog({title, label, password})` (requieren `<div id="dialogRoot">`).
- **Borrados con Deshacer (global):** `await undoableDelete({title, message, optimistic, restore, execute, onDone})` — confirma, quita de la UI al instante, muestra el toast «Deshacer» 6 s y solo entonces ejecuta el borrado real en el servidor. Úsalo para toda acción destructiva; si tu lista se refresca desde el servidor, mantén un conjunto de IDs pendientes y fíltralos hasta que venza la ventana. Toda acción destructiva reversible por API (desactivar usuario/módulo) también debe ofrecer Deshacer en su toast.
- **Calendario / fechas:** usa `ERP.datePicker(input, {min, max, onChange})`, `ERP.dateRange(desde, hasta, {onChange})` o `ERP.calendar(el, {mode:"single"|"range"})` del kit (`kit-ds.js`). No copies `openCalendar`/`attachCalendars` ni estilos `.cal-*` al módulo.
- **Overlays y API nueva:** `ERP.modal`, `ERP.drawer`, `ERP.recordPicker`, `ERP.combobox`, `ERP.slider`/`ERP.rangeSlider`, `ERP.accordion`, `ERP.tabs`, `ERP.paginator`, `ERP.fileDrop`, `ERP.colorPicker`, `ERP.dataTable`, `ERP.decimalInput`. Todas devuelven `destroy`/limpieza cuando aplica y comparten `ERP._layers` (foco atrapado, Escape por capa, retorno de foco).
- **Tab-bar dinámico:** declara `MODULE_TABS = [{id,label,icon,go?}]`, marca secciones con `data-tab-panel="<id>"` y botones de escritorio con `data-tab-seg="<id>"`; `initModuleTabs({tabs, onTab})` pinta el tab-bar móvil y sincroniza ambos controles.
- **Buscador global (Ctrl+K):** devuelve `"search": fn(ctx, conn, user, q) -> [{title, subtitle, icon, url}]` en tu `register()` y tus contenidos aparecen solos en la palette junto a módulos y atajos (la URL debe empezar con tu página). Sin declarar nada, el módulo igual aparece por su manifiesto.
- **Logo del núcleo:** el logo de la empresa se sube una sola vez en Cuenta del ERP. En tu backend está disponible con `ctx.logo_bytes(conn)` / `ctx.logo_dataurl(conn)` para incrustarlo en tus PDF/volantes (JPEG).
- **Chat IA flotante (global):** lo provee el kit del núcleo (`initAIChat()` en `app/kit.js` se inicia solo): declara `"tools"` en tu `register()` y el chat aparece con tus herramientas, sin copiar ningún bloque a tu módulo. El historial se comparte entre el núcleo y los módulos.
- **Herramientas para la IA:** en `register()` devuelve `"tools": [...]` — cada una con `name`, `label`, `description`, `parameters` (JSON Schema) y `handler(ctx, conn, user, args)`. Las de lectura las usa el chat directamente; marca `"destructive": True` en las de escritura para que el núcleo pida confirmación al usuario antes de ejecutarlas, y `"admin": True` para las que exigen administrador.
- **Atajos de long-press:** declara `"shortcuts": [{id,label,icon,url}]` en tu `module.json` (URLs dentro de tu página, ej. `/erp/modules/<id>/?accion=...`). El núcleo muestra el menú al mantener presionado tu icono en el Home (o click derecho) y agrega «Desactivar módulo» para administradores. Tu página lee `?accion=` al iniciar y abre lo que corresponda (crear, ir a un tab…).
- **Formularios:** `label` con input/select/textarea, `.row-2`, `.check-row`, `.switch`, `.field-help/.field-error/.field-success`, `.form-err`, `.hint`, `.inline-form`, `.cal-field`; validación con `aria-invalid` y `aria-describedby`.
- **Listas/cards:** `.item`, `.card`, `.summary/.sum-card`, `.badge` + variantes semánticas `.success/.warning/.error/.info/.badge-neutral`, `.chip`, `.search-box`, `.empty`, botones `.btn-*`, `.avatar`, `.status-dot`.
- **Animaciones:** entrada de sheets/diálogos/vistas (`.view-in`), press del FAB, barra de progreso del toast, spinner, `prefers-reduced-motion` respetado.
- **Adopción obligatoria:** ver `docs/DESIGN_SYSTEM.md` §12 y `docs/UI_KIT_FINAL_AUDIT.md`. Los módulos existentes con copias históricas (calendario de Impuestos/Nómina, CSS de chat, badges legacy) son deuda permitida que se migra al tocar cada módulo; no se copia a módulos nuevos.

Convenciones: IDs y clases con los nombres del kit; mensajes de error de
API en `data.error` (el `api()` del kit ya los convierte en errores con `message`);
moneda y empresa salen de `/api/me` (núcleo); el botón **Inicio** (arriba a
la izquierda) siempre vuelve al Home del ERP.
