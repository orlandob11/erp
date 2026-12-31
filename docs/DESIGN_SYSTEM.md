# Design System del ERP

Sistema de diseño **centralizado en el Core**: tokens, layout y componentes compartidos que usan el Home y todos los módulos. Este documento es el inventario auditado (Fase A), las decisiones por patrón y la guía para construir módulos nuevos. El catálogo visual vivo está en `/ui-kit` (solo plataforma, ver §4).

## 1. Arquitectura

```
app/design tokens + componentes
├── app/kit.css        ← tokens (:root), layout (.wrap), componentes compartidos
├── app/topbar.css/js  ← barra superior del núcleo
└── app/tabbar.css/js  ← navegación inferior / segmentos por módulo
```

- Toda página de módulo enlaza `topbar.css`, `tabbar.css`, `kit.css` (misma versión `?v=` en todas) y **su** `style.css` solo para reglas específicas del módulo.
- `app/style.css` es la hoja de la **Home/Cuenta**: redefine localmente algunos tokens/componentes del kit (deuda de convergencia registrada como IMPROVE en §3; no bloquea porque la Home no monta módulos).

### Tokens (`:root` en `kit.css`, fuente única)

| Grupo | Tokens |
|---|---|
| Color semántico | `--bg`, `--card`, `--ink`, `--ink-soft`, `--line`, `--brand`, `--brand-dark`, `--brand-soft`, `--amber(+bg)`, `--green(+bg)`, `--red(+bg)`, `--grey-bg` |
| Tipografía | `--fs-display` 1.45rem · `--fs-title` 1.25rem · `--fs-h3` 1.05rem · `--fs-body` 1rem · `--fs-small` .9rem · `--fs-meta` .83rem (base: stack system en `body`) |
| Espaciado | `--space-xs/sm/md/lg` (.35/.6/1/1.5rem) |
| Radios y sombras | `--radius` 16px · `--radius-sm` 10px · `--radius-lg` 24px · `--shadow`, `--shadow-btn`, `--specular` |
| Contenedores | `--container` 620px · `--container-md` 720px (≥760px) · `--container-wide` 1100px (≥1024px, `.wrap--wide`) |
| Interacción | `--tap` 44px (objetivo táctil) · `--focus-ring` · `:focus-visible` global del kit |

**Breakpoints de convención** (no son variables CSS): 480 compacto · **760** tablet/escritorio (segmentado de escritorio, `.wrap` a 720) · 1024 ancho · 1440 máximo de lectura. Modo oscuro: bloques `prefers-color-scheme` del kit redefinen los semánticos por componente; los módulos no inventan colores fuera de los tokens.

## 2. Layout compartido

- **`.wrap` único en `kit.css`** (antes duplicado textual en cada módulo — retirado al centralizar). Los módulos **no** definen su propio `.wrap` ni resuelven márgenes laterales por su cuenta.
- `.wrap--wide` para tablas/catálogos anchos. Fondo con gradientes del kit (`body::before`), topbar fija del núcleo (`--nav-h`).
- Encabezados de página: `.topbar` del núcleo + `h2/h3` del kit; acciones de página en `.section-head`/`.search-row` dentro del `.wrap`.

## 3. Inventario auditado y decisiones (Fase A)

| Patrón / componente | Dónde vive hoy | Decisión |
|---|---|---|
| Tokens `:root` | kit (:root) y copia en `app/style.css` (Home) | **KEEP** kit como fuente; Home converge a kit cuando se toque (IMPROVE diferido) |
| `.wrap` (+media 760) | kit (único desde DS) — antes duplicado en gastos/nómima/impuestos/template | **REPLACE** → centralizado en kit; copias retiradas |
| `.btn-primary/ghost/danger/mini/icon-btn` | kit (Home redefine algunas en su hoja) | **KEEP** kit; alturas táctiles ya ≥40px (`--tap` 44 en principales) |
| `.seg` + `initModuleTabs` | kit/tabbar | **KEEP** (mismo patrón en gastos/contactos) |
| `.item/.item-main/.item-title/.item-meta/.item-side` | kit | **KEEP**; la sombra extra de Impuestos es especialización legítima |
| Tarjetas de gasto (`.expense-item`, estados, selección, importes) | gastos | **KEEP** especializado sobre tokens; no sustituir por tabla |
| Tabla de facturas 606 (columnas fiscales, selección, exportación) | impuestos | **KEEP** especializado; **IMPROVE** responsive solo vía envoltura/scroll si hiciera falta, sin perder columnas ni acciones |
| `.tbl-wrap/.tbl` genérico | kit (nuevo) | **REPLACE** para tablas nuevas; las especializadas conservan la suya |
| `.badge` base | kit | **KEEP**; variantes por estado (pagada/aging…) son de módulo/Home, no del kit |
| `.card`, `.empty`, `.skel*` | kit | **KEEP** |
| Sheets, diálogos, prompt, toast, menús | kit.js | **KEEP** (patrón único de modales en todo el ERP) |
| `.sc-*` escáner QR | kit | **KEEP** |
| Paginación | antes inexistente (cada módulo la suya; contactos llegó a tenerla local) | **REPLACE** → `.pager-row/.pager-info` compartidos en kit |
| Búsqueda (`.search-row/.search-box`) | kit | **KEEP** |
| Formularios (`label>input/select/textarea`) | kit | **KEEP**; `.check-row` puede ser local del módulo si el kit no lo cubre |
| Iconografía de interfaz | SVG inline por módulo (mismo trazo) | **IMPROVE**: reglas §5 (sin librería nueva; se conserva el trazo actual) |
| Icono de módulo (tile Home) | `icon-512.png` por módulo (`module.json`) | **IMPROVE**: regla de declaración en §5; Contactos debe estrenar icono propio al integrarse (hoy su rama trae el genérico de la app) |
| Duplicados de componentes del kit en `app/style.css` (Home) | Home | **IMPROVE** diferido: converger Home a kit.css cuando se toque su hoja (no migración masiva) |
| Listas tipo `.user-row` de administración (Home/Cuenta) | Home | **KEEP** para filas de gestión de Cuenta; las listas de registros de dominio usan `.item` |

Nada de lo existente se elimina por simplificar: toda fila marcada REMOVE exigiría justificación y no hay ninguna en esta pasada.

## 4. Catálogo visual interno (`/ui-kit`)

- Ruta del núcleo **`GET /erp/ui-kit`**, servida solo a **administradores** (rol admin del tenant o `is_super` de plataforma): anónimo 401, miembro sin rol admin **403** (auditado). **No es un módulo**: no se registra en `REGISTRY` ni aparece como tile en el Home; se accede por la ruta directa.
- Organizado en las 12 categorías (tokens, layout, navegación, botones, formularios, tablas, listas/tarjetas, estados/badges, diálogos, notificaciones/paginación, iconografía, patrones completos) con vista previa **real** (mismos componentes del kit), variantes y estados, snippet de uso y decisión KEEP/IMPROVE/REPLACE.
- Los patrones vivos de Gastos/606/Nómina se enlazan, no se copian: el catálogo no contiene demostraciones desconectadas de la implementación.

## 5. Reglas para módulos nuevos (obligatorias)

1. Enlaza `topbar.css`, `tabbar.css`, `kit.css` (misma `?v=` vigente) y tu `style.css` **solo** con reglas específicas. Nada de redefinir `.wrap`, tokens, botones, sheets, badges, `.seg` ni paginación.
2. Usa el layout compartido (`.wrap`, `.wrap--wide` para tablas) y el espaciado/tipografía de tokens; colores solo semánticos del kit (nada de hex sueltos salvo identidad de módulo justificada).
3. Declara tu icono en `module.json` (`icon` + archivo en tu `app/`): semántico, distinto de cualquier otro módulo y **nunca** el genérico de la app ni el avatar de Cuenta. Contactos (en su rama) debe sustituir el icono genérico heredado por uno propio de contactos al integrarse.
4. Listas de registros con `.item`; tablas nuevas con `.tbl-wrap>.tbl`; acciones destructivas/altas en sheets del kit; estados vacíos/carga con `.empty`/`.skel`.
5. Prueba tu interfaz a 320/360/390/430/768/1024/1440: sin scroll horizontal accidental, acciones sin comprimir contenido, focos visibles y teclado usable. No ocultes información ni elimines operaciones para «resolver» el móvil.
6. Si tu componente es reutilizable, incorpóralo al kit **y** al catálogo `/ui-kit` en el mismo cambio. Los componentes especializados se construyen sobre los tokens, no sobre un sistema paralelo.
7. Funcionalidad existente se preserva durante cualquier mejora visual: nada de reescribir pantallas «de paso».

## 6. Limitaciones conocidas

- La Home (`app/style.css`) aún duplica tokens/componentes del kit: convergencia planificada como IMPROVE progresivo, sin migración masiva en esta etapa.
- No hay validación visual automatizada (capturas): la verificación responsive de esta pasada es por código (media queries, `overflow-wrap`, anchos del kit) y debe confirmarse en navegador emparejado.
- El icono propio de Contactos se aplica al integrar su rama (archivo preparado allí); en esta rama la regla queda fijada y el catálogo muestra la convención.
