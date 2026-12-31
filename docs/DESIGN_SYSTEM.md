# Design System del ERP — UI/UX Kit del núcleo

Sistema de diseño **propio del ERP, centralizado en el Core**, construido sobre la identidad visual existente (paleta verde/teal, tarjetas, topbar/tabbar, sheets del kit). No es una librería externa ni un tema nuevo: systematiza lo que el ERP ya usa y le da laboratorio interactivo para probarlo.

> **Estado:** kit en construcción y revisión (no presentado como terminado ni como estándar obligatorio hasta su aprobación). El catálogo es interno (`/ui-kit`, solo administradores) y no aparece en la navegación de clientes.

## 1. Arquitectura (capas A–E)

```
A. Tokens        app/design-tokens.css   ← :root único (color, tipo, espacio, radios,
                                            sombras, superficies, motion, z-index, foco)
B. Componentes   app/kit.css             ← CSS compartido (botones, items, tablas,
   CSS                                     paginación, banners, drawer, popover...)
C. Componentes   app/kit.js              ← JS compartido (sheets, diálogos, toast,
   JS                                      popover/menús, paleta, color picker, rangos)
D. Patrones      cada módulo             ← composiciones sobre A–C (tarjetas de
                                            Gastos, tabla 606, listas de registros)
E. Catálogo      ui-kit/index.html      ← laboratorio solo-admin que usa A–C reales
```

- Toda página enlaza, en este orden: `design-tokens.css`, `topbar.css`, `tabbar.css`, `kit.css` (misma `?v=` en todas) y su `style.css` específico.
- Los módulos conservan solo sus reglas especializadas (p. ej. la tabla 606 o las tarjetas de gasto), construidas **sobre los tokens**. Nunca redefinen `.wrap`, botones, sheets ni colores sueltos.
- La Home (`app/style.css`) aún duplica tokens/componentes del kit: es la deuda de convergencia registrada (§3, IMPROVE progresivo); no bloquea al resto porque su hoja carga después con valores idénticos.

## 2. Tokens (`app/design-tokens.css`, fuente única)

| Grupo | Tokens |
|---|---|
| Color semántico | `--bg --card --ink --ink-soft --line --brand --brand-dark --brand-soft --amber(+bg) --green(+bg) --red(+bg) --grey-bg` |
| Estados | `--success(+bg) --warning(+bg) --error(+bg) --info(+bg)` (toasts `.success/.warning/.info`, banners, validación) |
| Tipografía | `--fs-display` 1.45rem · `--fs-title` 1.25rem · `--fs-h3` 1.05rem · `--fs-body` 1rem · `--fs-small` .9rem · `--fs-meta` .83rem |
| Espaciado | `--space-xs` .35 · `--space-sm` .6 · `--space-md` 1 · `--space-lg` 1.5rem |
| Radios / sombras / bordes | `--radius` 16 · `--radius-sm` 10 · `--radius-lg` 24 · `--shadow`, `--shadow-btn`, `--specular` · `--border`, `--border-strong` |
| Superficies | `--surface` (=card) · `--surface-2` (=grey-bg) · `--glass-line` |
| Contenedores | `--container` 620 · `--container-md` 720 (≥760px) · `--container-wide` 1100 (≥1024px) |
| Motion | `--dur-fast` .15s · `--dur` .25s · `--dur-slow` .45s · `--ease-out`, `--ease-in-out` (con `prefers-reduced-motion` se anulan) |
| Z-index | nav 40 · tabbar 45 · fab 46 · sheet 50 · dialog 60 · popover/menú 70 · tooltip 80 · toast 90 · loader 100 |
| Interacción | `--tap` 44px · `--focus-ring` + `:focus-visible` global del kit |

**Breakpoints de convención** (documentados, no variables CSS): 480 compacto · **760** tablet/escritorio (segmentado desktop, `.wrap` a 720) · 1024 ancho · 1440 máximo de lectura.

## 3. Inventario auditado y decisiones (Fase A, sobre el código real)

| Patrón | Evidencia | Decisión |
|---|---|---|
| Tokens `:root` | kit (ahora `design-tokens.css`) + copia en `app/style.css` | **KEEP** kit/tokens como fuente; Home converge progresivamente |
| `.wrap` (+media 760) | duplicado textual en cada módulo | **REPLACE** → único en kit (copias retiradas; overrides de escritorio por módulo conservados como especialización) |
| `.btn-primary/ghost/danger/mini/icon-btn` (+`.btn-success`) | kit | **KEEP**; `--tap` 44px y mini 40px |
| `.seg` + `initModuleTabs` | kit/tabbar.js | **KEEP** |
| `.item*` (listas de registros) | kit; Impuestos añade sombra | **KEEP** (sombra = especialización) |
| Tarjetas de gasto (estados, selección, importes, acciones, reportes) | gastos | **KEEP** especializado sobre tokens; jamás sustituir por tabla |
| Tabla de facturas 606 (columnas fiscales, selección, exportación) | impuestos | **KEEP** especializado; evoluciona sobre tokens/` .tbl` solo si no pierde nada |
| `.tbl` genérica (nueva) | kit | **REPLACE** para tablas nuevas |
| `.badge` base | kit | **KEEP**; variantes por estado son de módulo/Home |
| `.card`, `.empty`, `.skel*` | kit | **KEEP** |
| Sheets / diálogos / prompt / toast | kit.js | **KEEP** + tipos de toast (success/warning/info, persistente con `ms:0`) |
| Paginación | no existía (cada módulo la suya) | **REPLACE** → `.pager-row/.pager-info` en kit |
| Banners/alertas persistentes | nuevo en kit | **ADD** (`.banner.success/warning/error/info`) |
| Drawer lateral, popover, menús, tooltip, command palette | nuevos en kit (CSS+JS) | **ADD** — el catálogo los ejercita; adopción progresiva en módulos |
| Color picker, rangos, loading de botón | nuevos en kit.js | **ADD** (`ERP.colorPicker`, `ERP.bindRange`, `ERP.setBtnLoading`) |
| Icono de módulo | `icon-512.png` por módulo (`module.json`) | **IMPROVE**: regla §6 (propio, presente, nunca reutilizado). Contactos estrena el suyo al integrar su rama |
| `.user-row` (gestión en Home/Cuenta) | `app/style.css` | **KEEP** solo para filas administrativas de Cuenta; las listas de dominio usan `.item` |
| Motion | duraciones ad-hoc por componente | **IMPROVE** → tokens `--dur*`/`--ease-*` + `prefers-reduced-motion` (ya aplicado en tokens; adopción por componente al tocarlo) |

Nada existente se elimina por simplificar. La convergencia de la Home al kit es **progresiva y comprobada** (su hoja carga tras el kit; retirar duplicados al tocarla, verificando visualmente), no una migración masiva de una vez.

## 4. Catálogo visual interno (`/ui-kit`)

- Ruta del núcleo **`GET /erp/ui-kit`**, solo **administradores** (rol admin del tenant o `is_super`): anónimo 401, miembro **403** (auditado `ui_kit_denied`). **No es un módulo**: no se registra en `REGISTRY` ni aparece en el Home; se accede por la ruta directa. Vive en `ui-kit/index.html` fuera de `app/` para que ningún estático lo sirva sin la guardia.
- Es un **laboratorio**, no una galería: sidebar por categorías, **buscador** de componentes, **selector de viewport** (320/360/390/430/768/1024/1440/100% sobre el escenario de tablas/listas/patrones), botones **copiar código**, y cada demo ejecuta el componente real (diálogos, sheets, drawers, popover/menús, paleta, toasts, sliders sincronizados, color picker, tabla ordenable/seleccionable/paginada, patrón crear-en-sheet con validación).
- Categorías: 1 Fundamentos · 2 Botones · 3 Formularios · 4 Color · 5 Sliders · 6 Overlays · 7 Loaders · 8 Notificaciones · 9 Tablas · 10 Listas/tarjetas · 11 Navegación · 12 Animaciones · 13 Patrones completos. Cada bloque muestra variante/estado real, snippet de uso y etiqueta de madurez/decisión.
- Las demos son **autocontenidas** (datos locales en la página): ninguna muta datos de tenants.

## 5. APIs compartidas (resumen)

**CSS (kit.css):** `.btn-primary/.btn-success/.btn-ghost/.btn-danger(-ghost)/.btn-sm/.btn-big/.btn-mini(.danger)/.icon-btn`, `.btn-loading+.btn-spin`, `.seg`, `.item*`, `.card`, `.badge`, `.tbl-wrap>.tbl(.num, th[data-sort].sorted-*)`, `.pager-row/.pager-info`, `.banner.*`, `.empty`, `.skel*`, `.spinner(.sm/.lg/.inline)`, `.progress(.success/.warning/.error)>span`, `.drawer-backdrop>.drawer.left/.right`, `.popover>.menu-item`, `[data-tooltip]`, `.switch`, `.input-group(.ig-pre/.ig-suf)`, `.stepper`, `.range-wrap/.range-out`, `.avatar(.lg)`, `.anim-fade/.anim-scale/.anim-slide-up`, `.cmdk*`, `.cp-*` (color picker).

**JS (kit.js, `ERP.*`):**
- `openSheet(id)/closeSheet(id)`, `confirmDialog({title,message,confirmText,cancelText,danger})`, `promptDialog({title,label,value,password,required})`, `toast(msg, true | {type,ms:0|n,onAction,actionLabel})`, `loadingStart()/loadingEnd()` (loader de página real, overlay a los 900ms).
- `ERP.setBtnLoading(btn, loading, label?)` — spinner + disabled reales, restaura el HTML previo.
- `ERP.popover(anchor, html)` / `ERP.closePopover()` — flotante no modal (clic fuera/Escape).
- `ERP.menu(anchor, [{label, danger, onClick}])` — menú .popover con foco inicial.
- `ERP.openDrawer(id)/closeDrawer(id)` — drawer lateral (`data-drawer-close` y clic en backdrop cierran; Escape incluido).
- `ERP.commandPalette([{label, sub, onSelect}])` — buscador con ↑/↓/Enter/Escape.
- `ERP.bindRange(input, output, fmt?)` → función de limpieza (desuscribe el listener).
- `ERP.colorPicker(el, {value, swatches, onChange})` → `{get(), set(hex)}` (nativo + HEX/RGB/HSL + muestras + copiar + restablecer).

## 6. Iconografía

- Cada módulo declara `"icon"` en `module.json` y el archivo vive en su `app/`: **propio, semántico y distinto** de cualquier otro módulo. Prohibido reutilizar el icono genérico de la app o el de otro módulo (caso a corregir al integrar Contactos: estrenar icono de contactos, p. ej. silueta de persona/agenda, en vez de la copia genérica actual de su rama).
- Los iconos de interfaz son SVG inline de trazo uniforme (stroke 2, esquinas redondas), como los que ya usan Gastos/kit; el catálogo muestra el conjunto vigente.

## 7. Cómo crear un módulo nuevo con el Design System

1. Copia `modules/_template/` (ya usa tokens+kit, layout `.wrap` del núcleo y el contrato completo) y renombra carpeta/`id`.
2. Enlaza en tu `index.html`: `design-tokens.css`, `topbar.css`, `tabbar.css`, `kit.css` (misma `?v=` vigente en todos los módulos) y tu `style.css` **solo** con reglas específicas.
3. Usa `<main class="wrap">` (o `.wrap--wide` para tablas), `.seg`+`ERP.initModuleTabs` para tus vistas, `.item` para listas, `.tbl` para tablas nuevas, sheets del kit para altas/detalles, y el paginador compartido.
4. Declara tu icono propio en `module.json` y deja el archivo en tu `app/`.
5. Prueba a 320/360/390/430/768/1024/1440: sin scroll horizontal accidental, acciones sin comprimir el contenido, foco visible y teclado usable; no escondas funcionalidades para «resolver» el móvil.
6. Si creas algo reutilizable, súbelo al kit (CSS/JS compartido) y documéntalo en el catálogo `/ui-kit` en el mismo cambio.

## 8. Limitaciones conocidas

- **Convergencia de la Home:** `app/style.css` aún redefine tokens/componentes del kit; se retira por partes al tocar la Home (riesgo visual sin navegador emparejado en esta pasada).
- **Sin validación visual por capturas:** la extensión de navegador no estaba emparejada durante esta revisión; lo responsive se verificó por reglas (media queries, `overflow-wrap`, anchos del kit) y debe confirmarse visualmente antes de declarar adopción obligatoria.
- **Contactos:** su módulo vive en su rama; al integrarse debe adoptar `.wrap` del kit (ya lo usa), el paginador compartido y su icono propio — el trabajo de base ya está hecho aquí.
- **Patrones especializados:** tarjetas de Gastos y tabla 606 se conservan tal cual (no migran a genéricos); solo consumen tokens.
