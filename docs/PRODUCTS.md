# Catálogo de Productos y Servicios (Etapa 4)

Dominio central del tenant para **productos, servicios, categorías, unidades de medida, listas de precios y precios por variante**. No incluye inventario ni documentos comerciales (ver §7).

- **Rama:** `foundation/products-domain` (pendiente de auditoría independiente y fusión a `development`).
- **Propiedad:** el catálogo pertenece **al tenant** (BD `tenants/<id>.db`), no a una sucursal ni a un almacén. No hay tabla `companies` duplicada ni columnas de sede.
- **Implementación:** esquema/API en el núcleo (`server.py`, migración core **v6**, rutas `/api/products/*`); módulo principal `modules/productos/` solo aporta manifiesto, icono propio, página, Home y buscador.

## 1. Entidades y esquema (core v6)

| Tabla | Campos clave | Reglas y restricciones |
|---|---|---|
| `product_categories` | `id`, `name`, `description`, `parent_id`, `active`, `created_by`, `created_at`, `updated_at` | Árbol jerárquico con FK `parent_id -> product_categories(id) ON DELETE RESTRICT`. Sin ciclos (ni autopadre): validado en backend recorriendo ancestros. Nombre único por nivel (case-insensitive). No se elimina si tiene subcategorías o productos; se desactiva. |
| `units_of_measure` | `id`, `code` UNIQUE, `name`, `dimension`, `factor_to_base` TEXT, `active`, … | `factor_to_base` es un **decimal exacto almacenado como texto** (`factor_to_base = cuántas unidades base hay en 1 unidad de esta fila`). `codigo` se normaliza a mayúsculas y es único. **Dimensión y factor son inmutables** después de crear (evita cambios retroactivos); si se necesita otra equivalencia se crea otra unidad. Semillas idempotentes: UND/PZ (cantidad, base UND=1), CJ/PQ (empaque, base CJ=1), KG=1000/G=1 (masa), L=1000/ML=1 (volumen), M=1 (longitud). `empaque` es una dimensión propia: no se convierte automáticamente a `cantidad` (la equivalencia caja↔unidad depende del empaque del producto, Etapa 5). |
| `price_lists` | `id`, `name`, `description`, `active`, `is_default`, … | Nombre único (case-insensitive). Índice parcial único `is_default=1`: una sola predeterminada; siempre debe existir una lista predeterminada activa (no se desactiva ni elimina sin designar otra). Semilla: `Minorista` (predeterminada). Sin restricciones por sucursal ni multidivisa. |
| `products` | `id`, `name`, `description`, `code`, `type` (`product`/`service`), `category_id`, `unit_id`, `active`, `created_by`, `created_at`, `updated_at` | `name` obligatorio; `code` opcional único por tenant (case-insensitive) cuando no está vacío (índice parcial). `unit_id` obligatorio (unidad base; debe estar activa al crear/cambiar). `category_id` opcional (activa al crear/cambiar; FK `RESTRICT`). **Sin campos de stock/sucursal/almacén.** `type` se distingue en el modelo; un servicio no genera movimientos de inventario en etapas futuras. `DELETE` físico prohibido: se desactiva. |
| `product_variants` | `id`, `product_id`, `name`, `sku`, `barcode`, `attributes_json`, `is_default`, `active`, … | Al crear un producto se crea automáticamente una **variante predeterminada interna** (`name="Predeterminada"`, `attributes_json="{}"`, `is_default=1`) para que un producto simple no exija gestionar variantes. `sku` y `barcode` opcionales, únicos por tenant (case-insensitive) cuando existen (índices parciales). `attributes_json` es un **objeto JSON plano clave→texto** (1..12 claves no vacías) normalizado con claves ordenadas; único por producto (`UNIQUE(product_id, attributes_json)`) para evitar variantes duplicadas por nombre libre. Las variantes agregadas por API requieren atributos no vacíos; la predeterminada no lleva atributos y no puede desactivarse ni moverse a otro producto. `DELETE` físico prohibido. |
| `product_prices` | `id`, `variant_id`, `price_list_id`, `price_cents` INTEGER CHECK >= 0, `valid_from`, `valid_to`, `active`, … | Precio **por variante y lista** (nunca directo al producto), en centavos enteros (API rechaza float/string/bool/negativos). Vigencia **semiabierta `[valid_from, valid_to)`**: vacío = abierto; fechas ISO `YYYY-MM-DD`; `valid_from < valid_to` si ambas. No se permiten vigencias solapadas entre precios **activos** de la misma variante+lista; la comprobación + inserción/actualización ocurre dentro de `BEGIN IMMEDIATE` para protegerse de concurrencia. Historial: no hay borrado físico; se desactiva. |

Convenciones: IDs de texto con prefijo (`pcat_`, `uom_`, `pl_`, `prd_`, `pvr_`, `ppr_`), timestamps ISO UTC. En las rutas del catálogo el `updated_at` incluye **microsegundos** para que el control optimista detecte ediciones seguidas dentro del mismo segundo.

## 2. Migración core v6

- Paso **v6** en `_init_tenant` (`BEGIN` explícito, rollback completo si falla, registro de versión solo al completar; sin `commit()` internos).
- Crea las seis tablas con FKs (`ON DELETE RESTRICT`), índices de código/SKU/barcode/atributos/por defecto/categoría/unidad y CHECKs de tipo y precio; siembra 9 unidades y `Minorista` con `INSERT OR IGNORE` (idempotente/reanudable).
- No toca tablas ni datos existentes; **no crea tablas de inventario** ni modifica la BD central.
- Pruebas (`tests/products.py` + `tests/schema_migrations.py`): instalación desde BD vacía, actualización desde v5 con datos existentes, reejecución idempotente, interrupción/reanudación, rollback ante fallo y `PRAGMA foreign_key_check` limpio.

## 3. API del núcleo (`/api/products/*`)

Autorización: **lectura** cualquier sesión autenticada del tenant; **mutaciones** solo administradores (`require_admin`: rol admin de la membresía activa o `is_super`), con auditoría durable `products.*` (incluye `products.admin_denied` en intentos rechazados). Todo se resuelve en la BD del tenant: un ID de otro tenant devuelve 404. Los errores usan `{"error": "..."}` con 400/401/403/404/409.

| Método y ruta | Descripción |
|---|---|
| `GET /api/products?limit=&offset=&q=&type=&category_id=&active=` | Listado paginado real (`limit` 1..200, defecto 100; `offset>=0`; meta `total/limit/offset/has_more`). `q` busca por nombre, código interno o SKU/barcode/nombre de variante. `type=product|service`, `active=true|false`, `category_id` incluye **descendientes** de la categoría. Cada fila trae `category_name`, `unit_name/code`, `variants_count` y `default_variant`. |
| `POST /api/products` | Crea producto/servicio + variante predeterminada. Campos: `name`*, `description`, `code`, `type`, `category_id`, `unit_id`*, `active` (bool estricto). |
| `GET /api/products/{id}` | Detalle con categoría, unidad y variantes (cada una con sus precios y nombre de lista). |
| `PATCH /api/products/{id}` | Edita `name/description/code/type/category_id/unit_id/active`; `base_updated_at` opcional → 409 `code:"conflict"` si cambió. |
| `DELETE /api/products/{id}` | 409: el producto se conserva por historial (desactivar). |
| `POST /api/products/{id}/variants` | Crea variante regular: `name`, `sku`, `barcode`, `attributes`* (objeto clave→texto no vacío), `active`. Rechaza producto inactivo, atributos vacíos/duplicados, SKU/barcode duplicados. |
| `PATCH /api/products/{id}/variants/{vid}` | Edita variante del producto (404 si no pertenece). `product_id` distinto → 400. `is_default` no se modifica. Snapshot `base_updated_at` opcional. |
| `DELETE /api/products/{id}/variants/{vid}` | 409: se desactiva. |
| `GET /api/products/categories` · `POST` · `PATCH /{id}` · `DELETE /{id}` | CRUD jerárquico; `POST/PATCH` validan padre existente/activo, sin ciclos y nombre único por nivel. `base_updated_at` soportado. `DELETE` solo si no tiene hijas ni productos (409). |
| `GET /api/products/units?dimension=` · `POST` · `PATCH /{id}` · `DELETE /{id}` | CRUD de unidades. `POST`: `code`, `name`, `dimension`, `factor_to_base` (decimal exacto >0). `PATCH`: nombre/código/activo; factor y dimensión inmutables (400 si cambian). `DELETE` solo sin productos (409). |
| `POST /api/products/units/convert` (y `GET` con query) | `{from, to, quantity}` (acepta id o código). Solo misma dimensión (si no, 400). Resultado decimal exacto como texto; si la división no es finita se redondea a 12 decimales (half-up). |
| `GET /api/products/price-lists` · `POST` · `PATCH /{id}` · `DELETE /{id}` | CRUD de listas; predeterminada única (al marcar otra se desmarca la anterior), no se desactiva/elimina la predeterminada sin designar otra; `DELETE` solo sin precios (409). |
| `GET /api/products/prices?variant_id=&price_list_id=` | Precios con nombre/estado de la lista. |
| `POST /api/products/prices` | `variant_id`, `price_list_id`, `price_cents` (entero >=0), `valid_from`, `valid_to`, `active`. Valida variante/producto/lista activos al crear activo, fechas y solapamiento (409). `BEGIN IMMEDIATE`. |
| `PATCH /api/products/prices/{id}` | `price_cents`, `valid_from`, `valid_to`, `active`, `base_updated_at`. Al activar revalida variante/lista activas y solapamiento. |
| `DELETE /api/products/prices/{id}` | 409: historial, se desactiva. |

No existen endpoints de stock, movimientos, reservas ni transferencias.

## 4. Módulo e interfaz (`modules/productos/`)

- **Navegación:** módulo principal independiente en el Home (orden 20, icono propio `icon-512.png`: caja isométrica blanca con insignia ámbar de etiqueta de precio), no dentro de Cuenta. Pestañas (`.seg` escritorio + `moduleTabbar` móvil): **Productos · Categorías · Unidades · Listas**; ambas navegaciones cambian el panel activo y el FAB contextual.
- **Design System:** orden normativo de assets (`design-tokens.css?v=2`, `topbar.css`, `tabbar.css`, `kit.css?v=14`, `style.css` propio mínimo; `kit.js?v=20`, `kit-ds.js?v=2`, `spa.js?v=16`, script del módulo) y componentes compartidos: `.wrap`, `.seg`+`ERP.initModuleTabs`, `.item`, `.card`, `.sheet`/`openSheet`, `.fab`, `ERP.modal`, `ERP.menu`, `ERP.paginator`, `ERP.setBtnLoading`, `.empty`, `.skel`, `.banner`, `confirmDialog`, `toast`.
- **Productos:** buscador + filtros (tipo, categoría, activo), listado paginado, detalle en sheet con variantes/atributos/precios/vigencias, **alta/edición en bottom sheet del kit** (`#prodFormSheet`, reutilizado para crear y editar; en móvil se ancla al borde inferior y en escritorio se centra como `.sheet`), menú de acciones, desactivar/activar con confirmación. En móvil (<900 px) el alta rápida se ofrece mediante **FAB** (`#btnFabProduct`) solo para administradores en la pestaña Productos, ocultando el botón de cabecera duplicado; en escritorio se usa el botón de cabecera. Variantes, precios, categorías, unidades y listas conservan `ERP.modal`.
- **Categorías:** árbol con sangría, alta/edición con padre, borrado protegido con aviso.
- **Unidades:** listado con dimensión/factor, alta/edición (factor/dimensión bloqueados al editar), borrado protegido y **conversor** funcional.
- **Listas de precios:** CRUD con predeterminada única.
- **Estados:** skeletons en la carga inicial, `.empty` en vacío/sin resultados, banner de error con «Reintentar», errores de validación dentro del sheet/modal.
- **Permisos:** un miembro ve catálogo y detalle en solo lectura (sin botones ni menús de administración); el backend rechaza mutaciones con 403 y el intento queda auditado.

## 5. Decisiones tomadas no explícitas en el contrato

1. **Mutaciones solo admin:** el contrato pedía probar admin/miembro sin fijar política; se eligió lectura para miembros y escritura exclusiva de administradores (coherente con precios/ajustes y fácil de ampliar por permisos finos).
2. **Variante predeterminada siempre creada** al alta de producto/servicio (nombre «Predeterminada», sin atributos). Un producto con variantes conserva esa variante interna además de las comerciales; no puede desactivarse ni eliminarse.
3. **Semillas:** unidades base listadas en el contrato + lista `Minorista` predeterminada. `empaque` separado de `cantidad` para no inventar equivalencias caja↔unidad.
4. **Factor/dimensión inmutables** en unidades para evitar cambios retroactivos.
5. **Vigencia semiabierta `[desde, hasta)`**, solapamiento solo entre precios activos, comprobado bajo `BEGIN IMMEDIATE`; precios no se borran (se desactivan).
6. **Atributos de variante** como objeto JSON plano clave→texto (no sistema genérico de atributos con tipos/tablas), normalizado y único por producto.
7. **`updated_at` con microsegundos** en el catálogo para el control de concurrencia (`base_updated_at` opcional).
8. **Sin impuestos por defecto todavía:** no se implementó motor fiscal; la relación con impuestos queda para Ventas/Facturación (las líneas de documentos congelarán precio e impuestos en la etapa siguiente). No se añadió campo fiscal al producto.
9. **UI de precios** acepta importe decimal con hasta 2 decimales y lo convierte exactamente a `price_cents`; la API solo acepta enteros en centavos.

## 6. Pruebas

- **Dominio (`tests/products.py`, en CI job smoke):** migración v6 (fresco/v5→v6/idempotente/interrumpida/rollback/fk), servicios vs productos, variante predeterminada, múltiples variantes con atributos/SKU/barcode únicos y edición, categorías jerárquicas sin ciclos y borrado protegido, unidades compatibles/incompatibles y conversiones exactas Decimal, inmutabilidad de factor, listas con predeterminada única, precios en centavos con vigencias/solapamientos y concurrencia real, paginación/búsqueda/filtros, permisos admin/miembro, aislamiento entre tenants, auditoría durable y ausencia de inventario.
- **Navegador (`tests/products_browser.py`, Playwright/Chromium, en CI job `ui-kit-browser`):** acceso y carga sin errores JS, icono propio PNG, listado/búsqueda/filtros, alta/edición en bottom sheet (incluido anclaje inferior móvil y foco inicial), FAB móvil solo admin en pestaña Productos y oculto en escritorio/otras pestañas, cambio de pestañas en `moduleTabbar`, variantes con atributos, precios con formato y error de solapamiento, menú contextual, categorías, unidades + conversor, listas de precios, estados vacío/error/reintento, responsive 320/390/768/1280 sin desbordamiento, teclado/foco/Escape y permisos admin/miembro.

## 7. Fuera de alcance (etapas posteriores)

- **Inventario (Etapa 5):** existencias, stock inicial, movimientos, saldos, reservas, conteos, transferencias, lotes/series operativos. El catálogo no guarda cantidades ni crea tablas de stock.
- **Ventas/Facturación/Compras/Finanzas (etapas posteriores):** documentos, líneas con precio congelado, impuestos, NCF/secuencias, notas de crédito, pagos, contabilidad, promociones, e-commerce/marketplace e integraciones de catálogo.
- **Moneda:** única por tenant pendiente de decisión M3; el catálogo no soporta multidivisa.
- **Sucursal/almacén:** el catálogo es del tenant completo; la adopción de alcance por sede o de productos por sucursal no se introduce aquí.
