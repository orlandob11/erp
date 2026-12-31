# UI Kit — Informe de pruebas, cobertura y evidencias

Fecha de validación: 2026-12-31 · Rama: `foundation/erp-design-system`.

**Referencias de revisión:**

- **SHA base del contrato:** `1b379d1bacaf20609b518c6d6422155afb1af88c` (inicio de la etapa, 7 commits ahead de `development` `b1b5df8c`).
- **SHA de la auditoría funcional inicial:** `0c777919cd1d0d35080b532659ce3229b9be9330` (matriz de 205 comprobaciones, evidencias visuales `antes/despues` y correcciones de Safari/móvil/sheets en los commits `9ad3bd7`, `a63ea09` y `69e41aa`).
- **SHA de cierre auditado y validado en CI remoto:** `52dd627ae024c6a1b3cb79094ae013b518497437` — **GitHub Actions CI #106 exitoso** (jobs `smoke` y `ui-kit-browser` con Chromium fijado).
- Esta actualización posterior es **solo documental**, sin cambios de código funcional.

Todo se ejecutó sobre **copias aisladas** del repositorio con tenant y datos de demostración (nunca sobre producción ni sobre la BD real). Los datos de fixtures son locales; ninguna prueba escribe en módulos reales salvo las suites propias del ERP.

## 1. Resultado general

| Gate | Resultado |
|---|---|
| CI remoto GitHub Actions **#106** sobre `52dd627` | **En verde** (`smoke` + `ui-kit-browser`) |
| Suites Python existentes (10) | **10/10 en verde** |
| `tests/design_system.py` (estático + HTTP + permisos/CSP) | **100% PASS**, 0 fallos |
| `tests/ui_kit_browser.py` (Playwright Chromium + WebKit/Safari) | **57/57 PASS**, 0 fallos, 0 errores de consola |
| Auditoría de accesibilidad automatizada (claro + oscuro, 40 demos + shell) | **0 hallazgos** (nombres, IDs, ARIA, contraste WCAG AA) |
| Matriz funcional amplia de navegador | **205/205 PASS**, 0 errores de consola |
| Montaje de los 40 componentes | **40/40** en frame aislado |
| Responsive de las 40 demos a 320/390/768 | **0 desbordamientos horizontales** |
| Responsive del laboratorio 320–1440 | **0 desbordamientos** |
| `prefers-reduced-motion` | duración de transición 0s; spinner reducido a 2.4s |
| Identidad visual (estilos computados antes/después) | Home, Gastos, Nómina, Impuestos 606 y Cuenta sin cambios de estilo (solo renombre de clase en checkboxes de organización con estilo computado idéntico) |

Registro completo de la matriz funcional: [`docs/ui-kit-evidence/matriz-205-pruebas.json`](ui-kit-evidence/matriz-205-pruebas.json). Salida del test de navegador reutilizable: [`docs/ui-kit-evidence/pruebas-navegador.txt`](ui-kit-evidence/pruebas-navegador.txt).

### Suites Python ejecutadas

```text
smoke            FALLOS: ninguno (RC=0)
rbac_matrix      FALLOS: ninguno (RC=0)
schema_migrations FALLOS: ninguno (RC=0)
core_contracts   FALLOS: ninguno (RC=0)
backup_restore   FALLOS: ninguno (RC=0)
organization     FALLOS: ninguno (RC=0)
design_system    FALLOS: ninguno (RC=0)
impuestos606     0 fallo(s) (RC=0)
tenant_isolation FALLOS: ninguno (RC=0)
vacation_fifo    0 fallo(s) (RC=0)
```

### Navegador

Motor: Chromium headless (Playwright 1.49.1, contenedor aislado), viewports 1440×1000 y 390×844, esquema claro y oscuro, `reduced_motion=reduce` en la pasada responsive. Se bloquearon los Service Workers en las pruebas para evitar caché de assets entre iteraciones. No se registraron errores de consola ni `pageerror` en el laboratorio ni en las regresiones de Gastos/Impuestos/Nómina/Cuenta.

## 2. Inventario de pruebas interactivas (resumen por grupo)

La matriz completa (205 entradas con componente, acción, resultado esperado, resultado real, estado) está en `matriz-205-pruebas.json`. Resumen de los grupos principales:

| Grupo / componente | Acciones verificadas | Resultado |
|---|---|---|
| Fundamentos | tokens inspeccionados/copiables, tipografía configurable, grid/flex, iconos/avatares, estados forzados | PASS |
| Button Playground | variante, texto, icono, tamaño, disabled, loading real, acción y toast | PASS |
| Acciones | split menu, dropdown, menú contextual, confirmación, retorno de foco | PASS |
| Formularios texto | validación email requerida/exitosa, búsqueda en vivo, mostrar/ocultar clave, readonly/disabled | PASS |
| Select/Combobox/Multiselect | filtrado, teclado (`Enter`), selección múltiple, valor libre | PASS |
| Checkbox/Radio/Toggle/Segmented | sincronización de estado y salida de demostración | PASS |
| Moneda/Porcentaje/Teléfono/Stepper | límites, formato decimal al salir, máscara de teléfono, stepper | PASS |
| Fechas/Calendario | date picker anclado, rango normalizado, rango inicial visible, navegación y estados disabled | PASS |
| Archivos | input local, drag & drop, preview de imagen, quitar y limpiar object URLs | PASS |
| Color Picker | HEX, RGB, HSL, alpha, muestras, historial temporal, reset, HEX inválido `aria-invalid` | PASS |
| Sliders | slider simple, número sincronizado, marcas, doble rango sin cruce, disabled | PASS |
| Modal | abrir, focus trap, `Tab`, Escape, retorno de foco, formulario con validación, grande, fullscreen, scroll, destructivo, `escape=false`, `outside=false` | PASS |
| Sheets/Drawers | bottom sheet, arrastrar arriba amplía, arrastrar abajo cierra, expandir/contraer, Escape, drawer izquierdo no modal, drawer derecho modal con bloqueo, panel no modal `aria-modal=false` (Chromium y WebKit/Safari) | PASS |
| Popover/Menús/Tooltip | apertura, re-anclaje del mismo ancla, flechas con `disabled`, Escape, acción interna | PASS |
| Command palette / Record picker | filtrado, Enter, acción ejecutada, búsqueda y selección de registro | PASS |
| Loaders | spinner, button loader real, section loader, page loader, loading overlay, transición success/error, reintento | PASS |
| Progreso | lineal y circular, `aria-valuenow`, estado final | PASS |
| Skeletons | texto/tarjeta/formulario/imagen/tabla/lista, carga prolongada, error recuperable | PASS |
| Toasts | success/error/warning/info, acción, persistente, descartar | PASS |
| Alertas y estados | banner/alert/inline, empty, no results, offline, permiso, error/success con acciones | PASS |
| Motion | fade/slide/scale/backdrop, modal/drawer/sheet/popover/toast, list enter/exit, expand/collapse, loading transition; duración, easing, dirección, intensidad, reduced-motion | PASS |
| Data Table | paginación, orden, filtro, selección y acción masiva, columnas configurables, densidad, columna fijada, loading, empty, acciones por fila | PASS |
| Tabla 606 | resumen fiscal, columnas, selección, exento con recálculo local, barra masiva, acciones por fila, datos 606 en modal, paginación, estados | PASS |
| Tarjetas y listas | summary/financial/selectable/action/expense/contact, detalle en modal/drawer, grid cards, menú contextual | PASS |
| Navegación | topbar, sidebar secundaria, tabbar/tabs, breadcrumbs, contadores, menú de usuario, búsqueda | PASS |
| Accordion/Collapsible | modo single, aria-expanded, panel independiente | PASS |
| Chips/tags/steps/tabs/paginador | filtros reales, tags removibles, avance de pasos, tabs con teclado, paginación | PASS |
| Patrón Gastos | resumen, filtros, búsqueda, selección, creación de reporte local con cambio de estado | PASS |
| Patrón 606 | resumen, selección, exentos, acciones, exportación CSV local, paginación | PASS |
| Patrón Contactos | lista, filtros por rol, alta con validación, detalle, roles, activar/desactivar | PASS |
| Shell del laboratorio | búsqueda, categorías, favoritos, recientes, viewports 320–1440 reales, densidad, comparar, código, reset, ampliar/Escape, ocultar configuración, móvil | PASS |
| Cuenta y permisos | tarjeta visible admin / oculta miembro, anónimo 401, miembro 403 (HTML/JS/CSS/frame), admin 200, SPA Cuenta→UI Kit, tokens tras SPA | PASS |
| Regresiones ERP | Home→Gastos por SPA conserva `--brand`; sheet de Gastos atrapa foco y lo devuelve; 606 con filas y tokens; Nómina carga | PASS |

### Matriz de desbordamiento responsive (demos)

Se recorrieron los 40 componentes en el frame aislado a **320, 390 y 768 px**: `document.scrollWidth - window.innerWidth = 0` en todos los casos. Las tablas anchas hacen scroll dentro de `.table-wrap`/`.tbl-wrap` como en el módulo real.

## 3. Evidencias visuales

Directorio `docs/ui-kit-evidence/`:

| Archivo | Contenido |
|---|---|
| `antes/home-desktop.png` | Home del SHA base |
| `antes/cuenta-desktop.png` | Cuenta del SHA base (con tarjeta UI Kit) |
| `antes/gastos-desktop.png`, `antes/gastos-form-movil.png` | Gastos y formulario en móvil, referencia |
| `antes/impuestos-606-desktop.png` | Tabla y resumen 606 reales |
| `antes/nomina-empleados-movil.png` | Nómina móvil |
| `antes/uikit-oscuro.png` | Catálogo anterior en modo oscuro (referencia del problema CSP/estático) |
| `despues/*` | Mismas pantallas reales tras los cambios + laboratorio: `lab-button-desktop`, `lab-table-desktop`, `lab-modal-open`, `lab-table-dark`, `lab-button-390`, `lab-table-320`, `lab-mobile`, `lab-mobile-webkit` (Safari/WebKit), `cuenta-a-uikit`, `regresion-gastos-spa`, `regresion-606` |
| `matriz-205-pruebas.json` | Inventario completo de 205 comprobaciones con resultado |
| `pruebas-navegador.txt` | Salida final de `tests/ui_kit_browser.py` (57/57 PASS, incluye accesibilidad y WebKit) |
| `auditoria-accesibilidad.json` | Resultado de la auditoría de accesibilidad claro/oscuro (0 hallazgos) |

La comparación de estilos computados (capturada con el mismo script antes y después sobre datos idénticos) quedó sin diferencias visuales en Home, Gastos, Nómina e Impuestos 606; en Cuenta solo difiere el nombre de la clase de los checkboxes de organización (`check-row` → `org-check`) manteniendo exactamente el mismo estilo computado, para no alterar Cuenta al introducir `.check-row` compartido.

## 3.1 Auditoría final incorporada tras revisión

- `tests/ui_kit_browser.py` valida ahora: accesibilidad clara de 40 componentes, accesibilidad oscura de familias con estado/color, teclado de date picker/tabs/menú tras Escape, arrastre de bottom sheet, y pasada WebKit/Safari local.
- `.github/workflows/ci.yml` añade el job separado **`ui-kit-browser`** con `playwright==1.49.1` y Chromium fijado; el job `smoke` mantiene todas las suites Python y añade sintaxis de los JS del kit/laboratorio.
- Contraste y limpieza de capas corregidos: ver `docs/UI_KIT_FINAL_AUDIT.md`. La auditoría final de accesibilidad sobre shell + 40 demos en claro y oscuro da 0 hallazgos en nombres, IDs duplicados, ARIA y contraste para estados por defecto.
- La plantilla `modules/_template/` quedó limpia de CSS/JS duplicado y usa `ERP.datePicker`; el patrón de Contactos muestra un aviso explícito de que es una referencia visual y no `/api/contacts` (rama `foundation/contacts-domain` sigue separada).
- Detalle completo en `docs/UI_KIT_FINAL_AUDIT.md`.

## 4. Pruebas no ejecutadas o limitadas (pendientes honestas)

| Ítem | Motivo / estado |
|---|---|
| Diálogo nativo del sistema de `<input type="color">` | No automatizable en headless; se validó el sincronizado programático y todos los campos HEX/RGB/HSL/alpha. **Limitación de plataforma**. |
| Lectura del portapapeles tras «Copiar» | Depende de permisos del navegador; se verificó el botón y existe fallback de selección. **Pendiente de prueba manual en navegador real con permiso**. |
| Arrastre físico del sheet y gestos multitáctiles en iOS/Android | Se probaron eventos de puntero/teclado y el gesto existente del kit; no hubo dispositivo físico. **Pendiente en dispositivo real**. |
| Subida real de archivos | `ERP.fileDrop` es local por diseño; la subida pertenece al módulo y su backend. **Fuera de alcance del laboratorio**. |
| Integración de la rama Contactos | No fusionada por contrato; patrón visual tomado como referencia y probado con fixtures. **Pendiente al integrar la rama**. |
| CI remoto/GitHub Actions | **Resuelto:** ejecución remota **CI #106** exitosa sobre el SHA de cierre `52dd627`, con `smoke` y `ui-kit-browser` (Playwright/Chromium fijado). Sin PR/merge por instrucción. |
| Accesibilidad con lector de pantalla real (VoiceOver/TalkBack) | Auditoría automatizada y teclado/foco verificados; no hubo sesión con lector de pantalla físico. **Pendiente manual**. |
| Pruebas de carga/estrés del laboratorio | No requeridas; el frame se limpia al cambiar de componente y al ocultar la vista. **No ejecutado**. |
