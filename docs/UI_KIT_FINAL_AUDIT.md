# Auditoría final — Arquitectura, APIs, accesibilidad y CI

Base revisada: `foundation/erp-design-system` @ `69e41aa` (sobre el cierre funcional `0c77791`). **Commit de cierre auditado:** `52dd627ae024c6a1b3cb79094ae013b518497437`, validado en GitHub Actions **CI #106** (en verde). Esta revisión **no rediseña** lo que ya funcionaba: endurece contratos, corrige defectos de mantenimiento detectados en la auditoría y convierte las comprobaciones manuales en pruebas de CI.

## 1. Adopción real en módulos

- Se estableció la matriz normativa en `docs/DESIGN_SYSTEM.md` §12: qué es **obligatorio** para módulos nuevos, qué **especializaciones** existentes se conservan y qué está **prohibido**.
- `modules/_template/` quedó como ejemplo canónico limpio:
  - `app/style.css` vacío a propósito (solo comentario de contrato; los estilos compartidos viven en `app/kit.css`).
  - `app/script.js` ya no define `openCalendar`/`attachCalendars`/helpers duplicados: usa `ERP.datePicker` y las APIs del kit.
  - `app/index.html` usa badges semánticos del kit (`.badge.success/.warning/.error/.badge-neutral`) y `.cal-field`/`.cal-btn` compartidos (añadidos a `kit.css`).
- Deuda legacy auditada y documentada (no reescrita para no alterar dominio):
  - Impuestos y Nómina conservan su calendario local y CSS heredado (chat, badges legacy). Se migran al tocar cada módulo.
  - Gastos conserva sus tarjetas/reportes especializados; Impuestos conserva `.inv-table` 606 y sus exportaciones. Son especializaciones permitidas.
  - `app/style.css` de Home sigue con duplicaciones históricas; no se tocó su identidad visual.

## 2. API y mantenimiento (`kit.js` / `kit-ds.js`)

### Defectos encontrados y corregidos

| Hallazgo | Corrección |
|---|---|
| `ERP.popover` cerrado con Escape dejaba referencias obsoletas: el siguiente clic en el mismo ancla no reabría el menú y quedaba un listener `pointerdown` | `_dsPopCleanup` en `onClose` de la capa: limpia globals y listener; probado en Chromium y suite de navegador |
| Capas fantasma si un módulo oculta/retira un overlay fuera de la API | `_layerPrune` elimina capas desconectadas/`.hidden`, recalcula `erp-modal-open` y resuelve su `onClose` |
| Overlays de una vista SPA cacheada podían quedar como capa superior al navegar | `erp:viewhide` cierra capas y popovers anclados dentro de la vista que se oculta; los singletons del shell persisten |
| `ERP.openDrawer`/`closeDrawer` usaban `getElementById` global (IDs duplicados en vistas SPA cacheadas) | Resuelven con `sheetEl()` contra la vista activa primero |
| `DS.datePicker` no se abría por teclado, no devolvía foco al elegir/cerrar y podía dejar listener diferido | `Enter`/Espacio/`↓` abren y enfocan un día; `Escape` cierra y devuelve foco al input; timer de `pointerdown` cancelable; `aria-haspopup="dialog"` |
| `DS.calendar` llamaba `onChange` antes de re-renderizar y un `destroy` dentro del callback podía repoblar el DOM | Se renderiza antes de notificar, flag `destroyed`, pick/clear consistentes; grid ARIA con filas y `aria-selected` |
| `DS.combobox` sin `aria-activedescendant` y sin protección ante doble inicialización | IDs únicos de opciones, `aria-activedescendant`, `aria-haspopup`, guard `_erpCombobox`, `destroy` limpia atributos y listeners |
| `DS.tabs` generaba IDs tipo `tab-all` repetibles entre instancias | Prefijo único por instancia y `aria-labelledby`/`aria-controls` consistentes |
| `DS.accordion` sin `aria-controls`/`role=region` | IDs únicos, `aria-controls`, `aria-labelledby`, `role=region` |
| `DS.fileDrop` disparaba doble diálogo con Enter/Espacio (button nativo + keydown) | Eliminado el keydown redundante; el botón conserva activación nativa |
| `button` no heredaba color: `.btn-mini` quedaba negro sobre fondo oscuro | `button{color:inherit}` en `kit.css` y ajustes de contraste oscuro |
| `DS.slider` tooltip sin ocultar a lectores | `aria-hidden="true"` en el tooltip |

### Contrato de limpieza

- Fábricas con ciclo de vida devuelven `destroy`/`clear` cuando aplica: `combobox`, `decimalInput`, `slider/rangeSlider`, `calendar`, `datePicker/dateRange`, `accordion`, `tabs`, `paginator`, `fileDrop`, `colorPicker`, `dataTable`, `modal`, `drawer`.
- `ERP._layers` sigue siendo el único gestor de capas: Escape cierra solo la superior, focus trap en modales, retorno de foco al cerrable y bloqueo de scroll solo si hay modal abierto.
- Todas las APIs nuevas están documentadas en `docs/DESIGN_SYSTEM.md` §7 y se ejercitan en `/ui-kit`; la API histórica de `kit.js` se mantiene compatible.

## 3. Accesibilidad

Auditoría automatizada propia (nombres accesibles, IDs duplicados, estados ARIA y contraste WCAG AA aproximado) sobre el shell y las 40 demos en tema claro y oscuro, además de overlays abiertos (modal, sheet, menú):

- **Resultado final: 0 hallazgos** de nombre/ID/ARIA/contraste en claro y en oscuro para los estados por defecto.
- Correcciones realizadas a partir de la auditoría:
  - Contraste oscuro: `--brand-dark` oscuro (#2dd4bf), fondos semánticos oscuros (`--success-bg/--warning-bg/--error-bg/--info-bg`), botones/ghost/text/iconos, `.badge.*` semánticos, campos de error/éxito, `.lab-api`/docs y títulos; `.thumb-count` con fondo oscuro fijo.
  - `button{color:inherit}` para `.btn-mini` y controles sin color propio.
  - `.ds-tabs > button` estilizado igual que `[role="tab"]` (el segmentado de formularios se veía con fondo nativo del navegador).
  - Nombre accesible en `cp-alpha-range` y en la búsqueda del patrón Gastos.
- Teclado comprobado en navegador: modal/sheet/drawer (focus trap, Escape, retorno), menús (flechas/Home/End), combobox, date picker (Enter abre y enfoca día; Escape cierra y devuelve foco), tabs (flechas), paginador, acordeón, sliders nativos, drag del bottom sheet.
- Pendientes honestos: dispositivo táctil físico iOS/Android para inercia real; diálogo nativo de `<input type="color">`; lectura real del portapapeles según permisos. Se documentan en `docs/UI_KIT_TEST_REPORT.md`.

## 4. CI y pruebas de navegador

- **Job separado `ui-kit-browser`** en `.github/workflows/ci.yml`:
  - `playwright==1.49.1` fijado.
  - `python -m playwright install --with-deps chromium` (solo Chromium en CI).
  - Ejecuta `python tests/ui_kit_browser.py`.
- El job `smoke` mantiene todas las suites Python y añade sintaxis de todos los JS del kit/laboratorio.
- `tests/ui_kit_browser.py` incluye ahora:
  - montaje de 40 componentes y auditoría de accesibilidad clara (nombres/IDs/ARIA/contraste),
  - auditoría oscura de familias con color semántico/estado,
  - pruebas de teclado de date picker, tabs y reapertura de menú tras Escape,
  - arrastre de bottom sheet (arriba amplía, abajo cierra),
  - regresiones SPA/Gastos/606/Nómina/Cuenta y permisos,
  - pasada WebKit/Safari local cuando el motor está instalado (se omite sin fallo si el runner solo trae Chromium).
- La evidencia de la sesión local se actualiza en `docs/ui-kit-evidence/pruebas-navegador.txt`; `docs/ui-kit-evidence/matriz-205-pruebas.json` permanece como matriz funcional amplia de la etapa anterior.

## 5. Contactos

- La demo del laboratorio muestra ahora un aviso visible: **es referencia visual**, no el módulo real ni está conectada a `/api/contacts`, y la rama `foundation/contacts-domain` continúa separada (no fusionada).
- El fixture mantiene el patrón de entidad única con roles (cliente/proveedor/empleado) y el detalle en drawer/sheet, pero no importa código ni llama a la API real.
- Prueba estática en `tests/design_system.py` verifica que el laboratorio no contiene llamadas a `/api/contacts`.

## 6. Pendientes / deuda aceptada

| Ítem | Estado |
|---|---|
| Migrar calendario local de Impuestos/Nómina a `ERP.datePicker/calendar` | Deuda legacy; hacerlo al tocar cada módulo con sus pruebas verdes |
| Unificar CSS histórico del chat IA y badges legacy en módulos | Deuda legacy; no rediseñar de golpe |
| Red de pruebas unitarias JS (Jest/Vitest) | No añadida; se usa `node --check` + Playwright + estáticos |
| Pruebas en dispositivo iOS/Android físico | Pendiente manual |
| Ejecución del workflow en GitHub Actions | **Resuelto:** CI remoto **#106** en verde sobre `52dd627`; sin PR/merge por instrucción |
