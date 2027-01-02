# Design System del ERP — UI/UX Laboratory

Sistema de diseño **propio del ERP, centralizado en el Core**. No es una librería externa ni un tema nuevo: sistematiza la identidad ya existente del ERP (verde/teal de marca, tarjetas translúcidas, topbar/tabbar, sheets, tipografía del sistema) y la convierte en infraestructura visual y funcional reutilizable durante los próximos años.

> **Estado:** laboratorio interactivo completo sobre los componentes compartidos del ERP (40 componentes en 14 categorías). Se mantiene como herramienta interna de administradores; no es un módulo comercial. El trabajo vive en `foundation/erp-design-system` para auditoría independiente.
>
> **SHA base del contrato:** `1b379d1bacaf20609b518c6d6422155afb1af88c` (rama `foundation/erp-design-system`, 7 commits ahead de `development` `b1b5df8c`). **SHA de cierre auditado:** `52dd627ae024c6a1b3cb79094ae013b518497437`, validado en GitHub Actions **CI #106** (en verde). No se modificó `main`, no se modificó `development`, no se hizo merge ni PR.

## 1. Arquitectura del Design System (capas A–E)

```
A. Tokens        app/design-tokens.css   ← :root único: color, estados, tipo, pesos,
                                            espaciado, radios, sombras, bordes, superficies,
                                            contenedores, breakpoints documentados, z-index,
                                            motion, foco, alturas de control y densidad.
B. Componentes   app/kit.css             ← CSS compartido de todos los componentes visuales.
   visuales
C. Componentes   app/kit.js              ← Núcleo JS compartido: api, toast, diálogos, sheets,
   interactivos                             foco/capas (ERP._layers), popover/menús, paleta,
                                            drawers, loading, escáner QR, chat IA.
                 app/kit-ds.js           ← Ampliación DS sin duplicar kit.js: modal/drawer
                                            dinámicos, combobox, sliders, calendarios, tabs,
                                            acordeón, paginador, file drop, color picker,
                                            tabla de datos, decimal input, record picker.
D. Patrones      cada módulo sobre A–C  ← Gastos, Impuestos 606, Nómina, Contactos, Productos, Inventario, Ventas y futuros módulos.
   de negocio                              Contactos ya adopta A–C en su rama foundation/contacts-domain
                                            (fusionada a development; la adopta su módulo).
E. Catálogo      ui-kit/                 ← laboratorio solo-admin que consume A–C reales.
```

- Toda página enlaza, en este orden: `design-tokens.css?v=2`, `topbar.css`, `tabbar.css`, `kit.css?v=16`, `kit-ds.js` tras `kit.js?v=20`, y `spa.js?v=16`, además de su `style.css` propio si es módulo.
- **Los módulos no tienen copias visuales exclusivas del catálogo**: las demos se montan en un iframe aislado del mismo origen que carga las hojas reales del kit y de Gastos/Impuestos. La tabla 606 y las tarjetas de Gastos se preservan tal cual.
- **CSP:** todo el laboratorio usa scripts externos versionados (sin scripts inline). El servidor sirve `ui-kit/frame.html` con `X-Frame-Options: SAMEORIGIN` y `frame-ancestors 'self'` exclusivamente para permitir el selector de viewport real; `/erp/ui-kit` conserva `X-Frame-Options: DENY` y `frame-ancestors 'none'`.

### Capas de componentes

| Capa | Dónde | Regla |
|---|---|---|
| A · Tokens | `app/design-tokens.css` | Única fuente de verdad. Un módulo no declara colores/espaciados propios fuera de tokens. |
| B · Visuales | `app/kit.css` | Clases reutilizables: `.btn-*`, `.card`, `.item`, `.tbl`, `.ds-slider`, `.cal-*`, `.field-*`, `.badge.*`, `.banner.*`, `.anim-*`, etc. |
| C · Interactivos | `app/kit.js`, `app/kit-ds.js` | APIs `ERP.*` con estado encapsulado, limpieza de listeners y sin contaminación global. |
| D · Negocio | módulos | Composiciones sobre A–C; se conservan las especializaciones existentes (gastos, 606, nómina). |
| E · Laboratorio | `ui-kit/` | Shell de navegación/configuración + frame de demo con las mismas APIs que un módulo. |

## 2. Tokens v2 (`app/design-tokens.css`, fuente única)

| Grupo | Tokens principales |
|---|---|
| Marca y neutros | `--brand #0f766e`, `--brand-dark`, `--brand-soft`, `--brand-hover`, `--brand-active`, `--ink`, `--ink-soft`, `--bg`, `--card`, `--line`, `--grey-bg`, `--surface`, `--surface-2`, `--glass-line`, `--specular` |
| Estados semánticos | `--success(--bg)`, `--warning(--bg)`, `--error(--bg)`, `--info(--bg)`, `--amber(--bg)`, `--green(--bg)`, `--red(--bg)` |
| Estados de interacción | `--state-hover`, `--state-active`, `--state-selected`, `--state-disabled`, `--state-loading`, `--border-focus` |
| Tipografía | `--fs-display 1.45rem`, `--fs-title 1.25rem`, `--fs-h3 1.05rem`, `--fs-body 1rem`, `--fs-small .9rem`, `--fs-meta .83rem`, `--fs-xs .75rem`; `--fw-normal/medium/bold/heavy` 400/600/700/800; `--lh-body`, `--lh-title` |
| Espaciado | `--space-2xs .2rem`, `--space-xs .35rem`, `--space-sm .6rem`, `--space-md 1rem`, `--space-lg 1.5rem`, `--space-xl 2rem`, `--space-2xl 3rem` |
| Radios / bordes / sombras | `--radius-sm 10px`, `--radius 16px`, `--radius-lg 24px`; `--border`, `--border-strong`; `--shadow`, `--shadow-btn`, `--shadow-overlay`, `--shadow-popover` |
| Controles / foco | `--tap 44px`, `--control-h 44px`, `--control-h-sm 40px`, `--control-h-lg 52px`, `--focus-ring`; densidad `data-density="compact"` con mínimos táctiles en `pointer:coarse` |
| Contenedores | `--container 620px`, `--container-md 720px`, `--container-wide 1100px`, `--container-xl 1280px`, `--container-max 1440px` |
| Breakpoints (documentados, no variables CSS) | 320/360/390/430 compacto · 768 tablet · 1024 escritorio · 1280/1440 ancho |
| Motion | `--dur-fast .15s`, `--dur .25s`, `--dur-slow .45s`, `--ease-out`, `--ease-in-out`, `--ease-standard`, `--ease-spring`, `--motion-intensity`; `prefers-reduced-motion` reduce duraciones a `.01s` |
| Z-index | nav 40 · tabbar 45 · fab 46 · sheet 50 · dialog 60 · popover/menú 70 · tooltip 80 · toast 90 · loader 100 |

Los valores originales del ERP no fueron reemplazados; los aliases nuevos derivan de ellos. La identidad visual se mantiene intacta (ver §4).

## 3. Inventario auditado y decisiones (KEEP / IMPROVE / REFACTOR / REPLACE / NEW)

Evidencia revisada antes de escribir: código real de `app/`, módulos Gastos/Impuestos/Nómina/`_template` y rama `foundation/contacts-domain` (solo lectura), más ejecución en navegador y capturas de Home, Cuenta, Gastos, formularios, 606, Nómina y móvil (ver `docs/ui-kit-evidence/antes/`). El catálogo anterior del SHA base estaba bloqueado por CSP (script inline), no montaba tablas ni viewport, y la SPA perdía `design-tokens.css` al navegar fuera del Home.

| Patrón / componente | Evidencia | Decisión | Por qué |
|---|---|---|---|
| Tokens `:root` de color/tipo/espacio | `design-tokens.css` + copias en módulos | **KEEP** | Es la identidad real del ERP; no se inventó paleta alternativa. Se amplían aliases de estados/control/motion sin cambiar valores base. |
| `.wrap` único | `kit.css` | **REPLACE** (ya aplicado en base) | Elimina duplicados por módulo; los overrides de escritorio se conservan como especialización. |
| `.btn-primary/ghost/danger/mini/icon-btn` | `kit.css` | **KEEP** | Funcionan y son la firma visual; se añaden variantes faltantes (`.btn-secondary`, `.btn-warning`, `.btn-text`, `.btn-link`, `.btn-lg`, `.btn-group`) sobre los mismos tokens. |
| `.item*` (listas de registros) | `kit.css` | **KEEP** | Patrón de escaneo usado por Contactos/Nómina/606/Productos/Inventario/Ventas; se conserva y se documenta junto a `.card`. Las cards compactas de Productos, Inventario y Ventas reutilizan `.item.compact` + `.avatar` + `.badge` + `.icon-btn` con el menú vertical `moreVertical` de `ERP.menu`. |
| Tarjetas de Gastos (`.expense-item`, `.date-badge`, `.sum-card*`, `.report-card`) | `modules/gastos` | **KEEP** | Especialización real con estados/selección/importes/reportes; jamás se sustituye por tabla. El laboratorio copia su composición con fixtures. |
| Tabla 606 (`.inv-table`, `.table-wrap`, barra de selección, acciones por fila) | `modules/impuestos` | **KEEP** | Columnas fiscales, selección, reordenamiento y exportaciones propias; se preserva y el laboratorio solo usa la misma estructura/clases con fixtures. |
| `.tbl` genérica + `.pager-row` | `kit.css` | **KEEP + NEW** | Base para tablas nuevas; `ERP.dataTable` añade orden/filtro/selección/paginación/columnas sin tocar la 606. |
| Sheets (`openSheet/closeSheet`, arrastre, expandido) | `kit.js` | **KEEP + REFACTOR** | Se conserva el visual y gesto; se unifica foco/escape en `ERP._layers`, se atrapa Tab y se devuelve foco al disparador. |
| Diálogos `confirmDialog/promptDialog/_dialog` | `kit.js` | **REFACTOR** | El DOM y API siguen igual; antes no enfocaban al abrir ni devolvían foco. Ahora usan el gestor de capas. |
| Popover / `ERP.menu` / paleta / drawers | `kit.js` | **REFACTOR** | Se corrige cierre en capas (Escape cerraba sheet y drawer a la vez), foco al abrir/cerrar, navegación por flechas y re-anclaje del popover. |
| Toast | `kit.js` | **KEEP + IMPROVE** | Misma apariencia/API; z-index con token, tipos success/warning/info y persistente ya existentes se documentan y prueban. |
| Calendario de módulos | `modules/*/app/script.js` (copia) | **IMPROVE + NEW en kit** | Se mantiene el calendario de módulos para no romper su comportamiento; se incorpora `ERP.calendar/datePicker/dateRange` reutilizable en `kit-ds.js` con rango, teclado y ARIA. |
| Color picker `ERP.colorPicker` | `kit.js` | **IMPROVE (API compatible)** | Misma API `get/set/onChange`; ahora soporta alpha, campos RGB/HSL editables, historial temporal, reset, copiar, preview y validación `aria-invalid`. No persiste marca. |
| Sliders / `ERP.bindRange` | `kit.js` | **KEEP + NEW** | Se conserva `ERP.bindRange`; se añade `ERP.slider/rangeSlider` con doble extremo, step, marcas, tooltip, número sincronizado y disabled. |
| Loaders / skeletons | `kit.css` | **KEEP + IMPROVE** | Se conservan `.spinner/.skel/.progress/.loading-bar/.page-loader`; se añaden circular, overlay, section loader y simulación con estado final. |
| Formularios | `kit.css` (labels genéricos) | **KEEP + NEW** | Se conservan reglas existentes; se añaden `.field-help/.field-error/.field-success`, `aria-invalid`, `.check-row` compartido (sin alterar Cuenta: sus checkboxes de organización conservan su clase visual original), combobox, archivos con preview y entradas numéricas. |
| Navegación (topbar/tabbar/SPA) | `topbar.js`, `tabbar.js`, `spa.js` | **KEEP + REFACTOR** | Se conserva el visual; se corrige la SPA para compartir `design-tokens.css` entre vistas y asegurar orden de scripts de página. |
| Overlays nuevos (modal grande/fullscreen/scroll, drawer dinámico, record picker, command palette, tooltip) | no existían como API reutilizable | **NEW** | Necesarios para operaciones SaaS; implementados sobre capas/estilos del kit, no como maqueta. |
| Tabla de datos genérica, accordion, tabs, paginador, steps, timeline, chips/tags, timeline, file drop, badges semánticos, avatar group | no existían en el kit | **NEW** | Componentes habituales de aplicación administrativa; reutilizables y documentados en el laboratorio. |
| Motion tokens y utilidades `.anim-*` | duraciones ad-hoc | **IMPROVE** | Duraciones/easing centralizados, catálogo probador y `prefers-reduced-motion` respetado. |
| Laboratorio `/ui-kit` | `ui-kit/index.html` (inline JS) | **REPLACE** | El anterior se bloqueaba por CSP, tenía secciones estáticas y controles decorativos. Se reemplaza por shell + registry + frame aislado con 40 componentes funcionales. |
| Icono de módulo | manifiestos | **KEEP** | Regla vigente: icono propio, semántico y distinto por módulo; Contactos estrena el suyo en su rama. |

Nada existente se eliminó por simplificar. Las especializaciones (Gastos, 606, Nómina, Home) siguen siendo la referencia visual.

## 4. Auditoría de identidad visual

Referencia capturada con Playwright en una copia aislada del ERP con datos de demostración (nunca producción): `Home`, `Cuenta`, `Gastos` (+ formulario), `Impuestos 606`, `Nómina` en escritorio, móvil y modo oscuro. Capturas en `docs/ui-kit-evidence/antes/` y `docs/ui-kit-evidence/despues/`.

| Pantalla | Referencia antes | Después | Verificación |
|---|---|---|---|
| Home | tarjetas, rejilla de iconos, topbar | sin cambios visuales | estilos computados idénticos en escritorio/móvil/oscuro |
| Cuenta | tarjetas, formularios, organización, tarjeta UI Kit | tarjeta UI Kit conservada y visible solo admin | estilos computados idénticos (solo cambia el nombre de clase de los checkboxes de organización, con estilo computado idéntico) |
| Gastos | resumen, chips, `expense-item`, sheet | sin cambios | estilos computados idénticos; sheet ahora atrapa y devuelve foco |
| Impuestos 606 | resumen, barra de selección, `.inv-table` | sin cambios | tabla y tokens verificados en navegador |
| Nómina | resumen, empleados, tabs | sin cambios | carga sin errores de consola |
| Modo oscuro | tokens oscuros del kit | nuevo laboratorio usa los mismos tokens | capturas `lab-table-dark.png` / `antes/uikit-oscuro.png` |

**Matriz de fundamentos** (comprobada por script comparando estilos computados y por el catálogo): marca `#0f766e`, superficies `--surface/--card` con `--specular + --shadow`, radios 16/24/10, tipografía del sistema, botones con `--tap`, sheets redondeados, topbar/tabbar translúcidas, semánticos success/warning/error/info, z-index por capas. El laboratorio consume estas mismas hojas: no tiene una paleta ni tarjetas propias.

## 5. Catálogo de componentes (40 componentes · 14 categorías)

| Categoría | Componentes incluidos |
|---|---|
| 1. Fundamentos (6) | Colores y paleta semántica · Tipografía/escala/pesos · Espaciado/radios/sombras/bordes/superficies · Contenedores/grid/flex/separadores · Iconos/avatares/estados · Estados/focus/motion tokens |
| 2. Botones y acciones (2) | Button Playground (variantes, tamaños, icono, texto, disabled, loading, full width, acción real) · Grupos, split, FAB, text/link, confirmación, acciones contextuales y dropdown |
| 3. Formularios (6) | Texto/email/password/number/search/textarea/readonly/disabled/validación · Select/multi-select/combobox/autocomplete · Checkbox/radio/toggle/segmented · Moneda/porcentaje/teléfono/stepper · Fecha/hora/date picker/rango · File input/drag & drop/image preview |
| 4. Color picker (1) | Selector nativo, HEX/RGB/HSL, alpha, muestras, historial temporal, copiar, restablecer, preview |
| 5. Sliders y rangos (2) | Slider simple (min/max/step/marcas/tooltip/número/disabled) · Doble rango normalizado |
| 6. Overlays (4) | Modal Playground (confirmación/destructivo/formulario/grande/fullscreen/scroll, Escape/click/foco/ancho) · Sheets y drawers (bottom sheet expandible, bottom sheet con pie fijo de acciones, drawer izq/der, drawer con pie fijo de acciones, no modal) · Popover/dropdown/context menu/tooltip · Command palette y selector de registros |
| 7. Loaders (3) | Spinners/button/section/page/overlay con duración y resultado · Progreso lineal y circular · Skeletons y carga prolongada con éxito/error/reintento |
| 8. Notificaciones (2) | Toasts (success/error/warning/info/acción/persistente) · Banners, alert, feedback inline, empty, no results, offline, permiso, error y success |
| 9. Tablas (2) | Data Table Playground (simple/compacta/densa, orden, filtro, paginación, selección masiva, acciones por fila, columnas configurables, columna fijada, loading/empty/responsive/datos extensos) · Tabla especializada 606 |
| 10. Tarjetas y listas (2) | Summary/financial/record/selectable/action/expense/contact cards · Listas compactas/avatar/estado/contextual/móvil-desktop/grid cards |
| 11. Navegación (1) | Topbar/sidebar/tabbar/tabs/breadcrumbs/menú de usuario/navegación secundaria/módulo/búsqueda/command palette/estado activo/contadores |
| 12. Animaciones y motion (1) | Fade/slide/scale/backdrop/modal/drawer/bottom sheet/popover/dropdown/toast/shimmer/spinner/progress/expand-collapse/hover/press/focus/list enter-exit/loading transitions, con duración/easing/dirección/intensidad |
| 13. Componentes adicionales (5) | Accordion/collapsible · Badges/status/tags/chips/search filters · Progress steps/timeline · Paginación/tabs/breadcrumbs · Calendario/rango |
| 14. Patrones del ERP (3) | Patrón Gastos · Patrón Impuestos 606 · Patrón Contactos |

**Cobertura obligatoria del contrato:** todas las familias de §6 están presentes (algunas comparten demo por afinidad, p. ej. tarjetas y listas, o los estados de notificación). Cada componente declara nombre, descripción, API, props/opciones, variantes, estados, notas responsive, accesibilidad y limitaciones en el panel de documentación, con código copiable generado desde la configuración vigente.

### Fixtures y correspondencia con módulos reales

- **Gastos:** `expense-item`, `date-badge`, `sum-card`, `badge-unassigned/submitted/paid`, selección y creación de reporte se corresponden con `expenseItemHTML`/`renderSummary`/`renderReportsList` de `modules/gastos/app/script.js`. No se llama a su API ni se suben fotos.
- **606:** mismas columnas (`rnc_emisor`, `encf`, `fecha`, `monto_total`, `itbis`, `subtotal`, `exento`, retención), `.table-wrap > .tbl.inv-table`, barra de selección y acciones por fila que `modules/impuestos`. No reemplaza las pruebas golden de exportación.
- **Contactos:** composición visual tomada de `foundation/contacts-domain` (`.item.ct-item`, detalle en sheet/drawer, roles cliente/proveedor/empleado, perfil fiscal) sin llamar a `/api/contacts`. Esa rama ya fue fusionada a `development` y su módulo adopta este Design System (no solo el laboratorio).
- Todos los fixtures son locales y en memoria; ninguna demo escribe datos reales del tenant.

## 6. Experiencia del laboratorio (`/erp/ui-kit`)

- **Sidebar:** marca/nombre, buscador global (con `Enter` para abrir el primer resultado), categorías colapsables, subcategorías/componentes con contador, favoritos (`localStorage`), recientes, indicador de 40 componentes.
- **Área principal:** nombre, descripción, estado/madurez y decisión; vista previa interactiva en iframe aislado (overlays dentro del frame, sin escapar al shell); documentación en tres columnas; panel de código generado desde la config actual.
- **Panel de configuración:** propiedades dinámicas (selects, booleanos, textos/números) que remontan la demo real; reiniciar estados; ocultar/mostrar panel.
- **Controles generales (todos funcionales):** buscar, navegar por categorías, favoritos, recientes, copiar código, restablecer demostración, reiniciar estados, cambiar viewport (320/360/390/430/768/1024/1280/1440/100%), densidad (cómoda/compacta), comparar variantes, mostrar/ocultar código, ocultar panel de configuración y vista previa ampliada con Escape.
- **Viewport real:** al elegir un ancho se cambia el ancho del iframe; las `@media` de los módulos responden de verdad. El contenedor hace scroll interno cuando el ancho pedido supera el espacio. No es un `max-width` decorativo.
- **Navegación móvil:** barra con botón «Componentes», sidebar como panel deslizable con cierre explícito/Escape, sin desbordamiento horizontal; el `hash` (`#c=<id>`) permite enlazar componentes y sobrevive recargas.
- **Integración Cuenta:** tarjeta existente «Design System (UI Kit)» con botón «Abrir el catálogo»; visible solo para admin de tenant o super; backend protege `/erp/ui-kit` y todos sus assets (anónimo 401, miembro 403 con auditoría `ui_kit_denied`, admin 200). No se registra como módulo ni aparece en Home/`/api/dashboard`.

## 7. APIs compartidas

### CSS (`app/kit.css`)

- Base existente: `.btn-primary/.btn-success/.btn-ghost/.btn-danger(-ghost)/.btn-sm/.btn-lg/.btn-big/.btn-mini(.danger)/.icon-btn/.btn-secondary/.btn-warning/.btn-text/.btn-link`, `.btn-loading + .btn-spin`, `.btn-group`, `.seg`, `.item*`, `.card`, `.badge(.success/.warning/.error/.info/.badge-neutral)`, `.tbl-wrap > .tbl(.num, .dense, .compact, .sticky)`, `.pager-row/.pager-info`, `.banner.*`, `.empty`, `.skel*`, `.spinner(.sm/.lg/.inline)`, `.progress(.circular/.success/.warning/.error)`, `.drawer-backdrop > .drawer.left/.right/.drawer.has-footer/.drawer-nonmodal`, `.popover > .menu-item`, `[data-tooltip]`, `.switch > input + .switch-track`, `.input-group`, `.stepper`, `.ds-slider`, `.range-tooltip/.range-marks`, `.avatar(.sm/.lg)`, `.avatar-group`, `.status-dot`, `.anim-*`, `.cmdk*`, `.cp-*` (compatibilidad).
- Nuevos: `.modal-head/.modal-x/.modal-body/.modal-lg/.modal-sm/.modal-full/.modal-scroll`, `.drawer-body`, `.drawer-footer`, `.sheet.has-footer`, `.sheet-body`, `.sheet-footer`, `.record-pick-list`, `.cal-pop/.cal-inline/.cal-anchor/.cal-grid/.cal-day(.today/.selected/.in-range)`, `.cb-wrap/.cb-list/.cb-option`, `.ds-color-picker/.cp-main/.cp-fields/.cp-history`, `.file-drop/.file-chip/.drop-zone`, `.ds-table/.table-toolbar/.table-bulk`, `.ds-tabs/.ds-tab-panel`, `.accordion/.acc-trigger/.acc-panel`, `.steps/.step/.timeline`, `.field-help/.field-error/.field-success/.control-static/.check-row`, `.loading-overlay/.loading-region/.section-loader`, `.state-illustration`, `.badge-*` semánticos, `.tag/.filter-chips`.

### JavaScript

**`app/kit.js` (API estable, compatible con consumidores actuales):**
- `openSheet(id)/closeSheet(id)` (variante `.sheet.has-footer` con `.sheet-body` desplazable y `.sheet-footer` fijo), `confirmDialog({title,message,confirmText,cancelText,danger})`, `promptDialog({...})`, `undoableDelete(...)`, `toast(msg, true | {type,ms,actionLabel,onAction})`, `loadingStart()/loadingEnd()`, `api(path, opts)`. `openSheet` enlaza automáticamente el arrastre de sheets creados dinámicamente (asa/título: arrastrar abajo cierra, arriba amplía a pantalla completa; doble clic en el asa alterna).
- `ERP.setBtnLoading(btn, loading, label?)` — spinner + disabled reales, restaura el HTML previo.
- `ERP.popover(anchor, html, opts?)`, `ERP.closePopover()`, `ERP.menu(anchor, [{label,danger,disabled,onClick}])`.
- `ERP.openDrawer(id, {modal?, outside?})/ERP.closeDrawer(id)`; `ERP.commandPalette(items)`.
- `ERP.bindRange(input, output, fmt?)`; `ERP.colorPicker(el, opts)` delega a la implementación ampliada de `kit-ds.js` con la misma firma.
- `ERP._layers`: gestor único de capas (Escape cierra solo la superior, focus trap en modales, retorno de foco, bloqueo de scroll). Los componentes nuevos lo usan sin duplicar lógica.

**`app/kit-ds.js` (componentes DS nuevos):**
- `ERP.modal({title,message|bodyHTML,size,fullscreen,scroll,outside,escape,actions,onMount})` → `{close, result, el}`. `result` es Promise con el `value` de la acción.
- `ERP.drawer({title,side,modal,bodyHTML,footerHTML,actions,outside,onMount})` → `{close, result, el}`; `actions`/`footerHTML` activan `.drawer.has-footer` con cabecera fija, `.drawer-body` desplazable y `.drawer-footer` fijo abajo (Cancelar/Guardar/Aceptar, `safe-area-inset-bottom`).
- `ERP.recordPicker({title,records,onSelect})` → modal con búsqueda local.
- `ERP.combobox(input, {options,max,onSelect})` → `{close,refresh,destroy}` (ARIA combobox/listbox, teclado).
- `ERP.decimalInput(input, {decimals,min,max,live,onChange})` → `{get,set,destroy}` (formato moneda/porcentaje).
- `ERP.slider(el, opts)` / `ERP.rangeSlider(el, opts)` → `{get,set,destroy}` con marcas, tooltip, número sincronizado y teclado/touch nativos.
- `ERP.calendar(el, {mode:'single'|'range',value,value2,min,max,onChange})` → `{get,set,destroy}`; `ERP.datePicker(input, opts)` y `ERP.dateRange(from,to,opts)`.
- `ERP.accordion(el, {items,single,onChange})`, `ERP.tabs(el, {items,active,onChange})`, `ERP.paginator(el, {total,page,pageSize,onChange})`.
- `ERP.fileDrop(el, {accept,multiple,max,onChange})` → `{get,clear,destroy}` (revoca object URLs).
- `ERP.createColorPicker(el, {value,alpha,swatches,onChange})` → `{get,detail,set,reset,destroy}`.
- `ERP.dataTable(el, {rows,columns,rowKey,selectable,pageSize,onBulk,rowActions,emptyText,loadingMs})` → `{getSelected,getRows,setRows,setLoading,refresh,destroy}`. La tabla 606 no se reemplaza.
- Todas las fábricas devuelven `destroy`/limpieza cuando aplica; el frame del laboratorio limpia listeners, capas y URLs al cambiar de componente o suspender la vista (`erp:viewhide`).

## 8. Accesibilidad, responsive y calidad

- **Overlays:** foco inicial dentro del diálogo/modal; `Tab`/`Shift+Tab` atrapados dentro del panel modal; Escape cierra solo la capa superior; clic exterior según configuración (`outside`) y solo en la capa superior; retorno de foco al elemento que abrió; `aria-modal="false"` explícito en paneles no modales; bloqueo de scroll solo con modal abierto.
- **Semántica:** labels visibles, `aria-invalid` + mensaje asociado, `role=status/alert`, `aria-expanded`, `aria-current`, `aria-selected`, `aria-valuenow`, roles `dialog/tablist/tabpanel/combobox/listbox/menu/menuitem`, nombres accesibles en botones de icono.
- **Teclado:** menús con ↑/↓/Home/End, combobox con ↑/↓/Enter/Escape, tabs con flechas/Home/End, calendario con flechas por día, sliders con rango nativo (flechas/PageUp/Home/End), foco visible global.
- **Estados no dependen solo del color:** badge/estado llevan texto e icono; errores incluyen mensaje; success textual.
- **Reduced motion:** `prefers-reduced-motion` reduce duraciones a `.01s`, desactiva animaciones no esenciales y mantiene spinners a velocidad reducida.
- **Responsive:** probado en 320/360/390/430/768/1024/1280/1440; el laboratorio no tiene scroll horizontal y las 40 demos no desbordan a 320/390/768 (scroll interno de tablas dentro de `.tbl-wrap`). El iframe permite media queries reales.
- **SPA:** `design-tokens.css` es compartido entre vistas; scripts de página se cargan en orden; el laboratorio se suspende al ocultar la vista y cierra vista ampliada; no quedan listeners duplicados al navegar.

## 9. Cómo crear/usar componentes en módulos nuevos

1. Copia `modules/_template/` (ya enlaza tokens v2, kit.css v13, kit.js v18, kit-ds.js v1, spa.js v16) y renombra carpeta/`id`.
2. Enlaza en tu `index.html`: `design-tokens.css`, `topbar.css`, `tabbar.css`, `kit.css` (misma `?v=` vigente en todos) y tu `style.css` solo con reglas específicas; carga `kit.js` **antes** de `kit-ds.js` y `spa.js` al final.
3. Usa los componentes compartidos: `.wrap`/`.wrap--wide` (no redefinir), `.btn-*`, `.item`, `.tbl`, `.seg`+`ERP.initModuleTabs`, sheets del kit, `ERP.modal/ERP.menu/ERP.toast` y los nuevos `ERP.*`; no dupliques botones, tarjetas, formularios, modales ni colores fuera de tokens.
4. Para comportamiento interactivo nuevo, usa o amplía `app/kit-ds.js` manteniendo compatibilidad; si es específico de dominio, vive en el módulo.
5. Declara icono propio en `module.json` y deja el archivo en `app/` (propio, semántico, no reutilizado).
6. Prueba a 320/360/390/430/768/1024/1440 sin scroll horizontal accidental, con foco visible, teclado y estado disabled/loading.
7. Lo reutilizable se documenta y añade al laboratorio `/ui-kit` en el mismo cambio (componente en `ui-kit/demos.js` o `patterns.js` + registro), y se añaden comprobaciones en `tests/design_system.py`/`tests/ui_kit_browser.py` si aplica.

## 10. Pruebas y evidencia

- **Suites Python existentes:** `smoke`, `rbac_matrix`, `schema_migrations`, `core_contracts`, `backup_restore`, `organization`, `contacts`, `design_system`, `products`, `inventory`, `impuestos606`, `tenant_isolation`, `vacation_fifo` — todas en CI (`smoke`), más las suites de navegador `ui_kit_browser`, `contacts_browser`, `products_browser` e `inventory_browser` en el job `ui-kit-browser` (ver `docs/UI_KIT_TEST_REPORT.md`).
- **Pruebas de navegador (Playwright, copia aislada del ERP):** matriz de 205 comprobaciones en `docs/ui-kit-evidence/matriz-205-pruebas.json` (205 PASS, 0 FAIL, 0 errores de consola); 40/40 componentes montan; responsive sin desbordes en 40×3 anchos; reduced-motion verificado; permisos anónimo/miembro/admin y Cuenta→UI Kit por SPA. Script reutilizable: `tests/ui_kit_browser.py` (incluye accesibilidad clara/oscura, teclado y pasada WebKit/Safari si está disponible; se omite limpiamente si Playwright no está instalado).
- **Evidencias visuales:** `docs/ui-kit-evidence/antes/` (referencia del SHA base) y `docs/ui-kit-evidence/despues/` (laboratorio y pantallas reales tras los cambios), más la comparación de estilos computados que confirma identidad intacta en Home/Cuenta/Gastos/606/Nómina.
- **CI (`.github/workflows/ci.yml`):** job `smoke` con sintaxis de `kit-ds.js`, `kit.js`, `spa.js`, los JS del laboratorio y todas las suites Python; **job separado `ui-kit-browser`** con Playwright fijado (`playwright==1.49.1`) y Chromium controlado (`python -m playwright install --with-deps chromium`) que ejecuta `tests/ui_kit_browser.py`. WebKit/Safari se ejecuta localmente cuando está instalado y se omite sin fallo si no está en el runner.
- **Auditoría final:** ver `docs/UI_KIT_FINAL_AUDIT.md` (arquitectura, APIs, accesibilidad, adopción y cobertura del CI).

## 11. Limitaciones conocidas y pendientes

- **Datos y APIs de dominio:** el laboratorio usa fixtures locales; no escribe en la API de Gastos/Impuestos/Contactos/Productos ni sustituye sus pruebas de dominio. La rama `foundation/contacts-domain` ya está fusionada a `development`.
- **Contactos:** fusionado a `development` (merge `d5f3670`); su módulo **adopta el Design System** (orden normativo de assets, tokens v2, `kit.css` v14, `kit-ds.js` con paginador/menú/modal, icono propio, estados de carga/vacío/error y responsive).
- **Contactos:** el alta/roles/estado del fixture del laboratorio son locales; direcciones/personas/perfil fiscal se muestran como lectura de referencia. El módulo real fusionado adoptó tokens v2, `kit-ds.js`, paginador/menú/modal y foco/overlays; sus pruebas de navegador están en `tests/contacts_browser.py`.
- **Productos (Etapa 4):** módulo principal nuevo que consume el kit (tokens v2, `.seg`/`moduleTabbar`, `.sheet`/`openSheet` para alta/edición/detalle, `.fab` móvil para alta de producto, `ERP.modal`, `ERP.menu`, `ERP.paginator`, `.item.compact`, `.avatar`, `.badge`, `.icon-btn`, estados de carga/vacío/error) sin añadir patrones visuales nuevos; el listado de productos adopta el patrón compacto del UIKit (avatar, estado y menú desplegable de tres puntos verticales), y la imagen principal y la galería usan `<img>` nativo y estilos locales mínimos de grid/cover en `style.css?v=4`. Contrato en `docs/PRODUCTS.md`.
- **Inventario (Etapa 5 + auditoría):** módulo principal nuevo (`modules/inventario/`) que reutiliza el kit sin modificar `kit.css`: `.seg`/`moduleTabbar` con cinco secciones, listados `.item.compact` con avatar, estado y menú vertical (`ERP.menu`), filtros/consolidado por ubicación, modales de operación `ERP.modal` con errores inline y validación de dominio (incluido `count_stale`), editor dinámico de líneas de transferencia y conteo, modal de configuración admin de inventario negativo, paginador `ERP.paginator`, `ERP.setBtnLoading`, `confirmDialog`, skeletons, `.empty`, banners de error con reintento, icono propio y estilos locales mínimos en `style.css?v=2`. Probado en `tests/inventory_browser.py` a 320/390/768/1280 y en móvil (incluye transferencias multi-línea, ubicaciones, conteo stale/reconciliación y configuración). Contrato en `docs/INVENTORY.md`.
- **Ventas y facturación (Etapa 6, core v10, rama `foundation/sales-billing-domain`, corrección de auditoría):** módulo principal (`modules/ventas/`) que consume el kit sin modificar `kit.css`: navegación principal con 4 secciones + «Más» (panel `ERP.modal` con secciones secundarias completas y Secuencias solo admin), usando `.seg` en escritorio y `moduleTabbar` en móvil sin duplicar ambas barras; listados `.item.compact` con avatar/estado/menú vertical, buscadores remotos ARIA combobox/listbox con teclado/debounce/protección contra respuestas obsoletas, formulario de cotización responsive con líneas en tarjetas y modal de altura completa en móvil, creación rápida de cliente/producto con APIs oficiales, paginador, `ERP.setBtnLoading`, `confirmDialog`, skeletons, `.empty`, banners con reintento, icono propio, documentos históricos con impresión `@media print` y `style.css?v=2` mínimo (sin `.wrap` propio). Probado en `tests/sales_browser.py` a 320/360/390/430/768/1280 y permisos admin vs member. Contrato en `docs/SALES.md`.
- **Patrón de navegación con «Más» (extensión retrocompatible de `app/tabbar.js`):** un módulo con muchas secciones puede declarar en `ERP.initModuleTabs` tabs visibles principales y tabs secundarios con `{hidden:true, parent:"mas"}`; `tabbar.js` no renderiza los ocultos y marca el tab padre como activo cuando la sección activa es hija, manteniendo intacto el comportamiento de los módulos existentes. El panel «Más» se implementa como `ERP.modal` con `role="menu"`, iconos, foco inicial, flechas/Home/End/Enter, Escape, cierre al seleccionar y restauración del foco al disparador. Los tabs que abren panel declaran `ariaHaspopup:"dialog"`; `ERP.setModuleTabExpanded(id, expanded)` actualiza `aria-expanded` sobre la barra visible/activa sin tocar otras vistas SPA cacheadas.
- **Subida real de archivos:** `ERP.fileDrop` demuestra selección/drag&drop/preview/limpieza; la subida y validación de adjuntos pertenece al módulo y su backend (no se simula una API de escritura).
- **Color picker nativo:** el diálogo del sistema operativo de `<input type="color">` no se puede automatizar en headless; se probaron HEX/RGB/HSL/alpha/muestras/historial/reset y el sincronizado del input nativo.
- **Portapapeles:** en headless la copia puede depender del permiso del navegador; la UI tiene fallback que selecciona el valor/código para copiar manualmente.
- **Gestos táctiles físicos:** se probaron eventos táctiles simulados/responsive y teclado; no hubo dispositivo móvil físico para medir inercia/arrastre del sheet en iOS/Android. El arrastre del sheet conserva su implementación existente.
- **Convergencia de la Home:** `app/style.css` sigue duplicando tokens/componentes del kit; se conservó intacta para no alterar la identidad visual. Se converge de forma progresiva al tocar la Home.
- **CI remoto:** ejecución **CI #106** en verde sobre `52dd627` con los jobs `smoke` y `ui-kit-browser` (Chromium fijado). No se abrió PR ni se hizo merge.
- **Cobertura de pruebas unitarias JS:** la lógica del kit se valida con `node --check` y la suite de navegador; no se añadió un runner JS (Jest/Vitest) para no introducir dependencias no justificadas.
- **Deuda legacy de adopción:** Impuestos y Nómina conservan copias locales de `openCalendar`/`attachCalendars` y CSS heredado (chat, badges legacy) que no se rediseñaron para no romper su comportamiento; se migran al tocar cada módulo. Los módulos nuevos deben partir de `_template` limpio y del contrato §12.

## 12. Contrato de adopción para módulos futuros

Esta matriz es normativa para módulos nuevos (y para código nuevo dentro de módulos existentes). El detalle de auditoría y deuda legacy está en `docs/UI_KIT_FINAL_AUDIT.md`.

| Ámbito | Obligatorio (usar del núcleo) | Especialización permitida (conservar) | Prohibido en módulos nuevos |
|---|---|---|---|
| Carga de assets | Orden: `design-tokens.css?v=2`, `topbar.css`, `tabbar.css`, `kit.css?v=16`, `style.css` propio mínimo, `kit.js?v=20`, `kit-ds.js?v=3`, `spa.js?v=16` | `style.css` propio solo con reglas de dominio justificadas | Copiar tokens, `.wrap`, botones, formularios, sheets, diálogos, calendarios, tablas, badges, toasts o CSS del chat IA |
| Layout y navegación | `.wrap` / `.wrap--wide`, topbar/tabbar del núcleo, `ERP.initModuleTabs`, `.seg`, `.item`, `.card`, `.empty` | Home (`app/`) y el grid de iconos; layout específico de un documento fiscal si no sustituye contenedores compartidos | Redefinir `.wrap`, topbar/tabbar o crear navegación paralela |
| Formularios | `label` + inputs, `.row-2`, `.check-row`, `.switch`, `.input-group`, `.field-help/.field-error/.field-success`, `aria-invalid`, `ERP.combobox`, `ERP.decimalInput`, `ERP.datePicker/dateRange/calendar`, `ERP.fileDrop` | Reglas de máscara/validación de dominio en JS; campos especializados del 606/nómina existentes | Copiar calendarios (`openCalendar`), switches, checkboxes o validación visual ad hoc |
| Botones y acciones | `.btn-primary/.btn-secondary/.btn-ghost/.btn-danger/.btn-danger-ghost/.btn-success/.btn-warning/.btn-sm/.btn-lg/.btn-mini/.icon-btn`, `ERP.setBtnLoading`, `confirmDialog`, `undoableDelete` | Botones de barra de herramientas propios del módulo solo si reutilizan tokens y variantes del kit | Inventar colores/clases de botón o duplicar confirmaciones |
| Overlays | `openSheet/closeSheet` (arrastre/expansión incluidos), `ERP.modal`, `ERP.drawer`, `ERP.menu`, `ERP.popover`, `ERP.commandPalette`, `ERP.recordPicker` | Hojas de detalle de dominio (p. ej. gasto, factura 606) manteniendo el markup `.sheet` y `ERP._layers` | Crear otro gestor de modales/foco/Escape o z-index paralelo |
| Datos y tablas | `.tbl-wrap > .tbl`, `ERP.dataTable` (orden/filtro/paginación/selección/columnas), `.pager-row`, `.summary/.sum-card` | Tabla fiscal 606 (`.inv-table` y sus exportaciones), tarjetas de Gastos (`.expense-item`, `.report-card`), tarjetas/listados de Nómina | Sustituir la 606 o las tarjetas de Gastos por genéricos; inventar paginadores propios |
| Feedback y carga | `toast`, `.banner.*`, `.skel*`, `.spinner`, `.progress`, `ERP.setBtnLoading`, `loadingStart/loadingEnd` | Mensajes de negocio del módulo, siempre con texto/icono además de color | Toasts/alertas duplicadas o loaders como imágenes |
| Estados y motion | Tokens v2 (`--state-*`, `--dur*`, `--ease-*`, `--focus-ring`), `.badge.success/warning/error/info/.badge-neutral`, `.anim-*`, `prefers-reduced-motion` | Badges legacy de Gastos/606/Nómina solo mientras no se toque ese módulo | Duraciones/easing ad-hoc o estados comunicados solo por color |
| Calidad | Nombres accesibles, foco visible, teclado, `aria-*`, objetivo táctil `--tap`, responsive 320–1440 y pruebas en `/ui-kit` | Fixtures de dominio documentados | Dejar el laboratorio desactualizado o añadir componentes sin demo/prueba |

**Regla de migración:** un módulo existente no se reescribe completo para adoptar el kit; al tocar una pantalla se sustituyen sus copias por la API compartida manteniendo el comportamiento y se verifica que las pruebas del módulo sigan verdes. `modules/_template/` es el ejemplo canónico limpio (sin CSS duplicado ni calendario local).
