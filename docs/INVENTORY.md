# Inventario centralizado por almacén (Etapa 5)

Dominio central del tenant para **existencias por producto/variante y almacén**, con movimientos inmutables como fuente de verdad, saldos como proyección transaccional, transferencias atómicas, reservas de disponibilidad y conteos físicos con ajuste. No incluye documentos comerciales (compras, ventas, facturación) ni finanzas (ver §7).

- **Rama:** `foundation/inventory-domain` (pendiente de auditoría independiente y fusión a `development`).
- **Propiedad:** el inventario vive en la **BD del tenant** (`tenants/<id>.db`) y se controla por **variante × almacén**. Los almacenes, sucursales, ubicaciones y accesos provienen de la fundación organizacional (Etapa 2, core v3); el catálogo proviene de Productos (Etapa 4, core v6/v7).
- **Implementación:** esquema y API en el núcleo (`server.py`, migración core **v8**, rutas `/api/inventory/*`); módulo principal `modules/inventario/` solo aporta manifiesto, icono propio, página, Home y buscador. No hay tablas duplicadas en el módulo ni almacenamiento externo.

## 1. Entidades y esquema (core v8)

| Tabla | Campos clave | Reglas y restricciones |
|---|---|---|
| `stock_movements` | `id`, `variant_id`, `product_id`, `warehouse_id`, `location_id`, `movement_type`, `quantity` TEXT con signo, `reason`, `source_type`, `source_id`, `lot_code`, `serial_code`, `created_by`, `created_at` | **Fuente de verdad inmutable.** Cada hecho físico es una fila: tipos `in`, `out`, `adjustment`, `return`, `transfer_out`, `transfer_in`, `count_adjustment`, `reservation_out`. `quantity` es un decimal exacto canónico con signo (nunca `float`; p. ej. `"10.5"`, `"-2.5"`), distinto de cero. FKs `RESTRICT` a variante/producto/almacén/ubicación. `lot_code`/`serial_code` quedan preparadas para lotes/series. Triggers SQLite `trg_stock_movements_no_update`/`_no_delete` prohíben modificar o borrar historial: una corrección es un contramovimiento. |
| `stock_balances` | `variant_id`, `warehouse_id`, `quantity` TEXT, `lot_code`, `serial_code`, `updated_at`; PK `(variant_id, warehouse_id)` | **Proyección** de existencias físicas = Σ movimientos. La mantiene transaccionalmente la función única `_inv_apply_movement` con cada movimiento; nunca queda negativa. Reconstruible desde `stock_movements` (verificación/reparación administrativa). `lot_code`/`serial_code` preparadas. |
| `stock_reservations` | `id`, `variant_id`, `warehouse_id`, `quantity`, `status` (`active`/`released`/`consumed`), `source_type`, `source_id`, `reason`, `created_by`, `created_at`, `updated_at`, `released_at`, `consumed_at`, `consumed_movement_id` | Apartado de stock: **no es salida física ni altera `stock_balances.quantity`**; reduce solo lo disponible (`existencia − reservas activas`). No se crea por encima de lo disponible. Se libera (sin movimiento) o se consume (salida física `reservation_out` con enlace al movimiento). No se edita ni elimina; estados finales no se reutilizan. |
| `stock_transfers` | `id`, `variant_id`, `origin_warehouse_id`, `destination_warehouse_id`, `origin_location_id`, `destination_location_id`, `quantity`, `reason`, `note`, `status` (`completed`), `out_movement_id`, `in_movement_id`, `created_by`, `created_at`; CHECK origen ≠ destino | Traslado **atómico** entre almacenes: genera en una sola transacción `transfer_out` en origen y `transfer_in` en destino enlazados por `source_type='transfer'`/`source_id`. Si cualquiera falla no queda ninguna pata ni cambio de saldo. Inmutable (triggers bloquean UPDATE/DELETE). |
| `stock_counts` | `id`, `warehouse_id`, `status` (`draft`/`closed`/`cancelled`), `note`, `reason`, `created_by`, `created_at`, `updated_at`, `closed_by`, `closed_at`, `cancelled_by`, `cancelled_at` | Cabecera de conteo físico. Borrador editable; al cerrar exige motivo y genera movimientos `count_adjustment` solo por las líneas con diferencia; cancelado no genera movimientos y no se elimina físicamente. Cerrado/cancelado no admite más cambios. |
| `stock_count_lines` | `id`, `count_id` FK `ON DELETE CASCADE`, `variant_id`, `counted_quantity`, `expected_quantity`, `difference_quantity`, timestamps; UNIQUE `(count_id, variant_id)` | Líneas contadas (decimal no negativo, cero válido). En borrador la API calcula esperado/diferencia contra el saldo actual; al cerrar guarda el esperado/diferencia usados para el ajuste. No se permiten variantes duplicadas ni servicios. |

Convenciones: IDs de texto con prefijo (`stmov_`, `sres_`, `strf_`, `scnt_`, `scln_`), timestamps ISO UTC con microsegundos en operaciones de inventario, cantidades exactas en texto decimal canónico sin notación científica. No existe columna `tenant_id` (aislamiento físico por archivo).

## 2. Migración core v8

- Paso secuencial **v8** en `_init_tenant` (`BEGIN` explícito, rollback completo si falla, registro de versión solo al completar; sin `commit()` internos).
- Crea las seis tablas (`stock_movements`, `stock_balances`, `stock_reservations`, `stock_transfers`, `stock_counts`, `stock_count_lines`), sus índices y triggers de inmutabilidad. No crea tablas de documentos comerciales ni toca datos existentes; es idempotente/reanudable (`CREATE TABLE/INDEX/TRIGGER IF NOT EXISTS`).
- No modifica el esquema del catálogo (`products` sigue sin columnas de stock). Los servicios (`type=service`) no generan movimientos.
- Pruebas (`tests/inventory.py` + `tests/schema_migrations.py`): instalación desde BD vacía (core 8), actualización v7→v8 conservando contactos/productos/variantes, reejecución idempotente, interrupción/reanudación y rollback ante fallo en v8, con `PRAGMA foreign_key_check` limpio.

## 3. Reglas de dominio y concurrencia

- **Movimientos como única fuente de verdad:** todo cambio de existencia pasa por `_inv_apply_movement`, que valida el signo por tipo, rechaza cualquier resultado negativo (`409 insufficient_stock`), actualiza `stock_balances` en la misma transacción e inserta la fila inmutable. No existe endpoint para escribir saldos directamente.
- **Ajustes manuales:** tipo `adjustment` con cantidad decimal positiva o negativa distinta de cero y **motivo obligatorio**; queda `created_by` y auditoría `inventory.movement_create`. Las salidas manuales (`out`) y entradas/devoluciones usan cantidad positiva en la API y se almacenan con signo.
- **Exactitud decimal:** cantidades con `Decimal`/texto, sin operaciones con `float`; escala/precisión acotadas (hasta 10 decimales y 20 dígitos) rechazando `NaN`, infinitos, booleanos y valores no numéricos. Ejemplo de saldo exacto: `0.1 + 0.2 = 0.3`.
- **Productos y variantes:** solo productos físicos (`type=product`) activos con variante activa aceptan movimientos, reservas, transferencias y líneas de conteo nuevas. Un servicio o entidad inactiva se rechaza con 400. El cierre de un conteo puede ajustar una línea preexistente aunque el producto se haya desactivado después, para poder corregir existencia física.
- **Inmutabilidad:** no hay `PATCH`/`DELETE` de movimientos ni transferencias (409 `code:"immutable"`) y triggers SQLite bloquean también `UPDATE`/`DELETE` directos. Los ajustes por conteo y consumos de reserva crean filas nuevas enlazadas por `source_type`/`source_id`.
- **Disponible y reservas:** `disponible = existencia física − Σ reservas activas`. Crear reserva exige cantidad positiva y no supera lo disponible (`409 insufficient_available`), sin tocar la existencia. Liberar no mueve stock. Consumir exige la reserva activa, registra un movimiento `reservation_out` por el total reservado y marca la reserva `consumed` en la misma transacción; la existencia y las reservas activas bajan en la misma cantidad, conservando el disponible.
- **Transferencias:** origen y destino deben ser distintos, ambos activos y accesibles operativamente; cantidad positiva; se valida ubicación opcional del almacén correspondiente. Las dos patas usan el mismo `source_id` de transferencia; un fallo en BD revierte movimientos y saldos (probado).
- **Conteos:** el alta admite `lines` o se agregan/editan/eliminan en borrador. Cerrar exige al menos una línea y `reason` no vacío; por cada línea `diferencia = contado − saldo actual`, se crea `count_adjustment` solo si la diferencia es distinta de cero y se guarda el esperado/diferencia. Cancelar solo en borrador. No hay borrado físico del conteo.
- **Concurrencia:** todas las mutaciones usan `BEGIN IMMEDIATE` (con `busy_timeout` de SQLite); las carreras de transferencias opuestas, sobregiros, reservas y vigencias se serializan sin saldos negativos ni inconsistencias. La reconstrucción de saldos es una recuperación administrativa explícita (`GET /api/inventory/balances/verify` y `POST /api/inventory/balances/rebuild`, solo admin, auditada `inventory.balances_rebuild`).
- **Lotes/series:** `lot_code`/`serial_code` existen en movimientos y saldos y se aceptan opcionalmente en movimientos/transferencias; su exigencia selectiva por producto/almacén queda preparada para una etapa posterior, sin bloquear a los negocios que no los usan.
- **Acceso operativo por almacén (siempre backend):** admin/super opera todos los almacenes activos; un miembro solo ve y opera almacenes activos con asignación de sucursal y almacén (`user_branch_access` + `user_warehouse_access`, con membresía activa revalidada). Los listados filtran por almacenes visibles; un filtro o mutación sobre almacén existente no asignado responde 403 (`code:"warehouse_denied"`); IDs de otro tenant responden 404. Un almacén inactivo o de sucursal inactiva no es operativo.
- **Auditoría:** cada mutación registra acciones durables `inventory.movement_create`, `inventory.transfer_create`, `inventory.reservation_create`, `inventory.reservation_release`, `inventory.reservation_consume`, `inventory.count_create`, `inventory.count_update`, `inventory.count_line_add`, `inventory.count_line_update`, `inventory.count_line_delete`, `inventory.count_close`, `inventory.count_cancel` e `inventory.balances_rebuild`.

## 4. API del núcleo (`/api/inventory/*`)

Autorización: cualquier sesión autenticada del tenant para lectura (filtrada por almacenes accesibles); las mutaciones requieren acceso operativo al almacén afectado (admin/super o miembro asignado a la sucursal+almacén y activo). Errores `{"error": "...", "code": "..."}` (code en casos estables como `warehouse_denied`, `insufficient_stock`, `insufficient_available`, `immutable`, `busy`). Todo se resuelve dentro de la BD del tenant. Paginación uniforme `limit` 1..200 (defecto 100), `offset >= 0`, meta `total/limit/offset/has_more`.

| Método y ruta | Descripción |
|---|---|
| `GET /api/inventory/warehouses` | Almacenes activos accesibles (`branch_name`/`branch_code`). Miembro sin asignación obtiene `[]`. |
| `GET /api/inventory/variants?q=` | Lookup de variantes inventariables activas (producto físico activo + variante activa) con unidad y SKU (máx. 500), para selectores de la UI. |
| `GET /api/inventory/balances?warehouse_id=&variant_id=&product_id=&q=&limit=&offset=` | Existencias paginadas con `quantity`/`on_hand`, `reserved`/`reserved_quantity`, `available`/`available_quantity`, producto/variante/almacén/unidad. `warehouse_id` de almacén no accesible → 403. |
| `GET /api/inventory/balances/verify` | Solo admin: reconstruye desde movimientos y compara con saldos guardados; devuelve `ok`, `discrepancies[]`, conteos. |
| `POST /api/inventory/balances/rebuild` | Solo admin: reconstruye `stock_balances` desde `stock_movements` en transacción inmediata; devuelve discrepancias reparadas y audita. |
| `GET /api/inventory/movements?warehouse_id=&variant_id=&product_id=&movement_type=&type=&from=&to=&q=&limit=&offset=` | Historial paginado, más reciente primero. `type` es alias de `movement_type`; fechas `AAAA-MM-DD` inválidas → 400. |
| `POST /api/inventory/movements` | Movimiento manual: `{variant_id, warehouse_id, movement_type: "in"\|"out"\|"adjustment"\|"return", quantity, reason?, location_id?, lot_code?, serial_code?}`. Devuelve 201 `{movement, balance}`. En `adjustment` la cantidad puede ser negativa y el motivo es obligatorio; en los demás tipos debe ser positiva. |
| `GET /api/inventory/movements/{id}` | Detalle del movimiento (404/403 según aislamiento/acceso). |
| `PATCH/DELETE /api/inventory/movements/{id}` | 409 `immutable`: el historial no se edita ni borra; corrección = contramovimiento. |
| `GET /api/inventory/reservations?warehouse_id=&status=&variant_id=&q=&limit=&offset=` | Reservas visibles (activas primero); `status=active\|released\|consumed`. |
| `POST /api/inventory/reservations` | Crea reserva `{variant_id, warehouse_id, quantity, reason?, source_type?, source_id?}`; 201 `{reservation, balance}`; no altera existencia física. |
| `GET /api/inventory/reservations/{id}` | Detalle de reserva + saldo actual del almacén. |
| `POST /api/inventory/reservations/{id}/release` | Libera reserva activa sin movimiento; 409 si ya no está activa. |
| `POST /api/inventory/reservations/{id}/consume` | Consume reserva activa en transacción: crea `reservation_out`, marca `consumed` y enlaza `consumed_movement_id`; devuelve `{reservation, movement, balance}`. |
| `PATCH/DELETE /api/inventory/reservations/{id}` | 409 `immutable`: se libera o consume. |
| `GET /api/inventory/transfers?warehouse_id=&variant_id=&q=&limit=&offset=` | Transferencias visibles cuando ambos almacenes son accesibles (admin ve todas las activas). |
| `POST /api/inventory/transfers` | Crea transferencia atómica `{variant_id, origin_warehouse_id, destination_warehouse_id, quantity, reason?, note?, origin_location_id?, destination_location_id?, lot_code?, serial_code?}`; 201 `{transfer, origin_balance, destination_balance}`. Alias de entrada `from_warehouse_id`/`to_warehouse_id`. |
| `GET /api/inventory/transfers/{id}` | Detalle con movimientos `out_movement`/`in_movement` enlazados. |
| `PATCH/DELETE /api/inventory/transfers/{id}` | 409 `immutable`: se corrige con transferencia inversa. |
| `GET /api/inventory/counts?warehouse_id=&status=&q=&limit=&offset=` | Conteos paginados con `lines_count`. |
| `POST /api/inventory/counts` | Crea borrador `{warehouse_id, note?, lines?: [{variant_id, counted_quantity}]}`; 201 `{count}` con líneas y esperado/diferencia calculados. |
| `GET /api/inventory/counts/{id}` | Detalle con líneas y diferencias. |
| `PATCH /api/inventory/counts/{id}` | Edita `note` y/o reemplaza `lines` solo en borrador (409 si cerrado/cancelado). |
| `DELETE /api/inventory/counts/{id}` | 409: no se elimina; se cancela en borrador. |
| `POST /api/inventory/counts/{id}/lines` | Agrega línea a borrador `{variant_id, counted_quantity}`; 201 `{line, count}`. Duplicado → 409. |
| `PATCH /api/inventory/counts/{id}/lines/{lid}` | Cambia cantidad contada de una línea en borrador. |
| `DELETE /api/inventory/counts/{id}/lines/{lid}` | Elimina línea de un borrador. |
| `POST /api/inventory/counts/{id}/close` | Cierra borrador con `{reason}` obligatorio; genera movimientos `count_adjustment` solo por diferencias; devuelve `{count, movements, adjustments}`. |
| `POST /api/inventory/counts/{id}/cancel` | Cancela borrador `{reason?}` sin generar movimientos; 409 si ya cerró/canceló. |

## 5. Módulo e interfaz (`modules/inventario/`)

- **Navegación:** módulo principal independiente en el Home (orden 22, icono propio `icon-512.png`: almacén con cajas), pestañas (`.seg` escritorio + `moduleTabbar` móvil): **Existencias · Movimientos · Transferencias · Reservas · Conteos**. Atajos del manifiesto abren la vista/modal correspondiente.
- **Design System:** mismo orden normativo de assets que el núcleo (`design-tokens.css?v=2`, `topbar.css`, `tabbar.css`, `kit.css?v=14`, `style.css` propio `?v=1`; `kit.js?v=20`, `kit-ds.js?v=2`, `spa.js?v=16`, script propio `?v=1`). Usa `.wrap`, `.seg`+`ERP.initModuleTabs`, `.item.compact`, `.avatar`, `.badge`, `.icon-btn`, `.card`, `.sheet`/modales, `ERP.modal`, `ERP.menu`, `ERP.paginator`, `ERP.setBtnLoading`, `confirmDialog`, `toast`, `.empty`, `.skel`, `.banner`. Sin cambios en `kit.css`.
- **Listados compactos:** todas las secciones usan cards `.item.compact.iv-item` con avatar circular (iniciales o icono), título/metadatos, estado/importe con signo y menú contextual `ERP.menu` con icono vertical `moreVertical`. Existencias muestra cantidad, reservado y disponible; movimientos/transferencias/reservas/conteos muestran tipo/estado y acciones contextuales (entrada/salida/ajuste/reservar, liberar/consumir, editar/cerrar/cancelar conteo). Toda card abre un detalle en `ERP.modal`.
- **Operaciones:** alta de movimiento (entrada/salida/ajuste/devolución con lote/serie opcionales), transferencia entre almacenes, reserva con referencia externa, conteo con editor dinámico de líneas, cierre con motivo obligatorio y cancelación. Los errores de validación/stock insuficiente se muestran inline en el modal sin cerrarlo.
- **Verificación admin:** botón «Verificar saldos» en Existencias (solo admin) consulta `balances/verify`; si hay discrepancias pide confirmación y reconstruye vía `balances/rebuild`.
- **Permisos UI:** miembro con acceso a almacén ve y opera esos almacenes (sin «Verificar saldos» ni reconstrucción); miembro sin almacenes ve estado vacío explicativo y sin botones operativos. El backend rechaza igualmente fuera de la UI.
- **Estados y responsive:** skeletons en carga inicial, `.empty` en vacío/sin resultados/sin acceso, banner de error con «Reintentar», modales con foco inicial/Escape/gestor de capas; probado 320/390/768/1280 sin desbordamiento y tabbar móvil.

## 6. Pruebas

- **Dominio (`tests/inventory.py`, en CI job smoke):** migración v8 (fresco, v7→v8 conservando datos, idempotente, interrumpida, rollback, FK), autorización y filtrado por almacén (admin/miembro con y sin acceso), aislamiento entre tenants, movimientos (entradas/salidas/ajustes/devoluciones, motivo obligatorio en ajuste, servicios/inactivos, stock insuficiente sin negativos, decimales exactos, lotes/series, inmutabilidad HTTP+triggers), paginación/filtros/fechas, transferencias atómicas con rollback ante fallo de BD, concurrencia de transferencias opuestas y sobregiros, reservas (no alteran físico, disponible, sobre-reserva, liberación, consumo con salida enlazada, concurrencia), conteos (borrador, líneas, cierre con ajustes solo por diferencia y motivo, cancelación, bloqueo tras cerrar), reconstrucción propiedad-de-secuencia aleatoria = saldos guardados, `verify`/`rebuild` detectando y reparando manipulación, y auditoría durable `inventory.*`.
- **Navegador (`tests/inventory_browser.py`, Playwright/Chromium, en CI job `ui-kit-browser`):** carga sin errores JS, icono propio, cards compactas con avatar/estado/menú vertical, búsqueda/filtros/vacío, verificación de saldos admin, movimientos con foco/Escape y errores inline (stock insuficiente, motivo de ajuste), transferencias y detalle enlazado, reservas (crear, liberar, consumir con confirmación y efecto en disponible), conteos (borrador, cerrar con motivo y ajuste de saldo, cancelar), responsive 320/390/768/1280, tabbar móvil de 5 secciones, estado error/reintento, y permisos admin vs miembro con y sin acceso a almacén.
- **CI:** `tests/inventory.py` y `tests/inventory_browser.py` añadidos a `.github/workflows/ci.yml`; sintaxis `server.py`, `modules/inventario/module.py` y `script.js` incluida. Sin dependencias nuevas: se reutilizan biblioteca estándar (`decimal`, `sqlite3`) y las ya fijadas.

## 7. Decisiones tomadas no explícitas en el contrato

1. **Cantidades en texto decimal exacto con signo:** coherente con `factor_to_base`/conversiones de Productos y sin `float`; la API expone `quantity` (con signo), `on_hand`, `reserved`, `available` como cadenas canónicas y el UI las muestra tal cual.
2. **Permisos operativos por almacén:** admin/super todo; miembro asignado a sucursal y almacén puede operar entradas/salidas/ajustes/transferencias/reservas/conteos de sus almacenes, siempre con auditoría. No se restringe la operación a solo-admin para no volver inútil la asignación de almacenes de la Etapa 2.
3. **Saldos con historial y proyección:** `_inv_apply_movement` es la única función de aplicación; `stock_balances` no se expone para escritura directa. `verify`/`rebuild` son herramientas admin explícitas para auditar/reparar la proyección sin editar movimientos.
4. **Conteo con cabecera + líneas:** se añadió `stock_count_lines` además de `stock_counts` para modelar el conteo físico real (el plan menciona cabecera + líneas); en borrador las líneas se reemplazan/editan y al cerrar quedan inmutables con esperado/diferencia.
5. **Transferencias sin borrador:** se crean ya completadas y atómicas; la corrección es una transferencia inversa, no editar/borrar historial.
6. **Reservas de cantidad total:** consumir una reserva descuenta todo su saldo reservado; no hay consumo parcial en esta etapa. `source_type`/`source_id` quedan libres para enlazar pedidos/ventas futuros sin crear FK a documentos inexistentes.
7. **Lotes/series preparados:** columnas y persistencia opcional en movimientos/transferencias; no se exige todavía ni se activa por producto/almacén hasta que exista la configuración de esa política.
8. **Ubicación opcional:** la API acepta `location_id`/ubicaciones de transferencia validando pertenencia y actividad; la UI de esta etapa opera por almacén (sin selector de ubicación) para mantener el flujo simple.
9. **Sin almacenamiento externo ni jobs:** todo en SQLite de cada tenant; no hay colas, archivos ni procesos en segundo plano.
10. **Módulo sin tablas propias:** al igual que Contactos/Productos, el módulo `inventario` es la interfaz/Home/buscador; el esquema pertenece al núcleo (core v8) para que compras/ventas futuros compartan las mismas entidades.

## 8. Fuera de alcance (etapas posteriores)

- **Compras y Ventas/Facturación:** órdenes, recepciones que alimenten inventario, facturas, devoluciones documentales, reservas automáticas al confirmar pedidos, consumo al facturar/despachar. La API de reservas/consumo y los campos `source_type`/`source_id` quedan preparados.
- **Lotes/series operativos:** exigencia/activación por producto o almacén, trazabilidad por lote/serie y vencimientos.
- **Valorización de inventario:** costos, promedio ponderado/PEPS, asientos contables; esta etapa controla cantidades físicas y disponibilidad, no valores.
- **Conteos cíclicos/parciales avanzados, picking, ubicaciones operativas en UI**, reportes de kardex valorado y multi-moneda: posteriores.
- **Sucursal/almacén en módulos legados:** Gastos, Nómina, Impuestos y Contactos no se integran retroactivamente; el alcance por almacén aplica al nuevo dominio Inventario y a los módulos que lo consuman.
