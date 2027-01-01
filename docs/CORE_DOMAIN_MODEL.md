# Modelo de dominio del Core

- **Estado:** aprobado y fusionado a `main` (merge `505f887`) — **implementación por etapas**: la fundación organizacional (`Branch`/`Warehouse`/`WarehouseLocation` y accesos) existe en la BD del tenant (core v3, Etapa 2); los contactos compartidos con su perfil fiscal externo y el `CompanyFiscalProfile` de la propia empresa existen (core v4/v5, Etapa 3, fusionada a `development`); el **catálogo de productos y servicios** existe en core v7/Etapa 4 (`products`, `product_variants`, `product_categories`, `units_of_measure`, `price_lists`, `product_prices`, `product_images`; ver `PRODUCTS.md`); el **inventario centralizado por almacén y ubicación** existe en core v9/Etapa 5 (`stock_movements`, `stock_balances`, `stock_reservations`, `stock_transfers`, `stock_transfer_lines`, `stock_counts`, `stock_count_lines`; ver `INVENTORY.md`, fusionada a `development` en `029f95a`); y **Ventas y facturación** está implementada en la rama `foundation/sales-billing-domain` sobre **core v10** (`sales_quotes/orders/invoices/credit_notes/returns/payments` y líneas, `sales_order_reservations`, `sales_dispatches`, `fiscal_document_sequences`, más capa financiera mínima `payment_methods` y `financial_transactions`; contrato en `docs/SALES.md`, pendiente de revisión/fusión). Compras y el resto de Finanzas llegan en sus etapas según `MIGRATION_PLAN.md`.
- **Origen:** rama `docs/core-domain-model` (ya fusionada); base de diseño `main` @ `cffa174` (histórico). El estado vigente del sistema está en `development` (Etapas 1–5 fusionadas; ver `ARCHITECTURE.md`).
- **Contexto:** monolito modular Python + SQLite central del Core SaaS + SQLite independiente por tenant (ver `ARCHITECTURE.md` §2). Este documento define las entidades compartidas que los módulos presentes y futuros deben reutilizar en vez de duplicar.

## 1. Principios del modelo

1. **Una entidad, un dueño, una tabla.** Cada concepto compartido (contacto, producto, sucursal, almacén) se define una sola vez en el dominio central del tenant; los módulos referencian, no redefinen.
2. **La Company vive en el Core.** No existe una segunda empresa dentro del tenant: la BD del tenant *es* la base operativa de esa Company y `company_id` (central) es la referencia lógica cuando algo sale de la BD (auditoría, super-panel).
3. **Aislamiento físico entre tenants** (un archivo por empresa); dentro del tenant, el alcance por sucursal/almacén se controla por relaciones de acceso con chequeo en backend.
4. **Dinero en enteros de unidades menores** (`*_cents INTEGER`); nunca `float` almacenado. Conversión de entrada con `Decimal` half-up en la frontera; los floats quedan para presentación o magnitudes no monetarias (horas, días).
5. **El historial manda**: los hechos (movimientos de inventario, transacciones, asientos) son la fuente de verdad; los saldos son proyecciones consistentes y reconstruibles.
6. **Documentos con ciclo de vida explícito**: borrador → confirmado/emitido → anulado/corregido. La corrección de algo emitido se hace con documentos nuevos autorizados, no editando el pasado.
7. **Trazabilidad**: toda operación sensible registra actor, momento y motivo cuando aplica (auditoría central del Core, `audit_events`).
8. **Compatibilidad**: entidades diseñadas para que una empresa pequeña arranque con 1 sucursal, 1 almacén, catálogos mínimos y continúe igual cuando crezca.

Estados de cada entidad: **[EXISTE]** hoy en código · **[PARCIAL]** existe con otra forma · **[DISEÑO]** solo modelada aquí, sin implementar.

## 2. Organización: Company → Branch → Warehouse → WarehouseLocation

```mermaid
erDiagram
    COMPANY ||--|| TENANT_DB : "CORE_SAAS: 1 archivo SQLite por empresa"
    COMPANY ||--o{ BRANCH : opera_en
    BRANCH ||--o{ WAREHOUSE : contiene
    WAREHOUSE ||--o{ WAREHOUSE_LOCATION : subdivide
    USER ||--o{ USER_BRANCH_ACCESS : "acceso (opcional)"
    USER ||--o{ USER_WAREHOUSE_ACCESS : "acceso (opcional)"
    BRANCH ||--o{ USER_BRANCH_ACCESS : limita
    WAREHOUSE ||--o{ USER_WAREHOUSE_ACCESS : limita
```

| Entidad | Estado | Responsabilidad y reglas |
|---|---|---|
| `branches` | [EXISTE · core v3] | Sucursal de la empresa en el tenant. Una empresa puede tener muchas; se siembra una por defecto (`Casa Matriz`) al crear el tenant para que nadie esté obligado a usarlas. |
| `warehouses` | [EXISTE · core v3] | Almacén de **una sola** sucursal (FK obligatoria). Es la unidad de control de inventario (§5). |
| `warehouse_locations` | [EXISTE · core v3] | Ubicación física dentro del almacén (pasillo/estante/zona). Opcional en operación diaria; existe en el modelo desde el día uno para no migrar después. |
| `user_branch_access` | [EXISTE · core v3] | Qué sucursales puede operar un usuario. **Sin fila = sin acceso** a esa sucursal (excepción: admin/super de empresa, según regla §9). |
| `user_warehouse_access` | [EXISTE · core v3] | Qué almacenes puede operar un usuario; se evalúa junto a la sucursal contenedora. El inventario de un almacén sin acceso no es visible ni operable, ni siquiera en listados. |

#### Referencias a usuarios del Core desde la BD del tenant (cross-DB)

Los usuarios viven en la **BD central** (`users` + `memberships`); `user_branch_access` y `user_warehouse_access` viven en la **BD del tenant**. SQLite **no puede** declarar FKs entre archivos de BD distintas, así que la integridad referencial es **de aplicación, verificada en backend**:

- **Al escribir** una fila de acceso, el backend comprueba primero en la central que el usuario existe, está activo y tiene **membresía activa en esta empresa**; si no, la operación se rechaza (no se inserta nada "por si acaso").
- **Al autorizar** (cada petición), la pertenencia se revalidada contra la membresía vigente resuelta por la sesión del Core: una fila en el tenant **nunca basta por sí sola** para conceder acceso (defensa ante filas huérfanas).
- **Revocación en cascada (aplicación):** al desactivar/eliminar una membresía o desactivar al usuario globalmente, la misma operación del Core borra sus filas en `user_branch_access`/`user_warehouse_access` de **ese** tenant (y las sesiones ya se revocan como hoy). Cambiar de empresa no toca las filas: siguen inertes hasta perder membresía.
- **Reconciliación:** cualquier fila cuyo usuario ya no tenga membresía activa se trata como **denegada** siempre, y puede limpiarse en una pasada de mantenimiento auditada (nunca al revés: una fila huérfana jamás otorga acceso).
- La misma regla aplica a referencias históricas tipo `created_by` (texto con el `users.id` central): se resuelven contra la central al mostrar; si el usuario ya no existe, se muestra un fallback ("Usuario eliminado") sin romper el documento.

Relaciones con lo existente (actualizado): la organización **ya está implementada** en la BD del tenant (core v3, Etapa 2: `branches`/`warehouses`/`warehouse_locations` y accesos, con siembra idempotente «Casa Matriz»/«Almacén principal» y API `/api/org/*`); la revocación de membresía deniega en tiempo real por revalidación contra el Core y la poda de filas obsoletas es idempotente y auditada (`org.access_pruned`). Los módulos funcionales existentes (gastos, nómina, 606) aún **no** filtran por sede: su integración es una etapa posterior explícita; las entidades operativas nuevas nacerán ya con `branch_id`/`warehouse_id` según aplique.

## 3. Contactos (clientes y proveedores son la misma entidad)

```mermaid
erDiagram
    CONTACT ||--o{ CONTACT_ROLE : "es (cliente/proveedor/empleado...)"
    CONTACT ||--o{ CONTACT_ADDRESS : tiene
    CONTACT ||--o{ CONTACT_PERSON : representa_a
    CONTACT ||--o{ CONTACT_TAX_PROFILE : "perfil fiscal RD"
```

| Entidad | Responsabilidad y reglas |
|---|---|
| `Contact` | Persona o empresa contraparte: nombre/razón social, `type` (`person`/`company`), documentos de identidad textuales (RNC/cédula/pasaporte según tipo, validados por dígito verificador al capturar), estado activo. **[EXISTE · core v4/v5, fusionado a development]** `contacts` + roles N:M + direcciones/personas/perfiles; Gastos enlaza `exp_expenses.contact_id` (FK real, rol proveedor) y los históricos de Gastos/606 conservan su snapshot de texto/RNC sin reescritura. |
| `ContactRole` | Rol del contacto: `cliente`, `proveedor`, `empleado`, `otro` (relación N:M vía esta tabla). Un mismo contacto **puede ser cliente y proveedor a la vez**; prohibido modelar tablas separadas de clientes y proveedores para la misma persona/empresa. |
| `ContactAddress` | Direcciones (facturación, entrega, física) con tipo y banderas de uso. |
| `ContactPerson` | Persona de contacto dentro de una empresa-contacto (nombre, cargo, teléfono, correo). `is_primary`: máximo una **activa** por contacto, garantizado también por índice parcial único en BD. |
| `ContactTaxProfile` | Perfil fiscal RD **de contactos externos** (clientes/proveedores): tipo de contribuyente, RNC/cédula validado (9/11 dígitos), régimen (consumidor final / crédito fiscal…). Es la fuente de los datos que hoy Impuestos guarda como texto en cada factura. **Nunca** representa a la propia empresa (ver §2.1). |

### 2.1 Perfil fiscal de la propia empresa (separado de los contactos)

| Entidad | Estado | Responsabilidad y reglas |
|---|---|---|
| `CompanyFiscalProfile` | [EXISTE · core v4] | **Una sola fila por tenant** con la identidad fiscal de la propia empresa: razón/nombre legal, RNC, régimen tributario y datos fiscales de emisión. Vive en la BD del tenant (configuración de la empresa), **no** como un `Contact` más: la empresa que usa el ERP no es un contacto externo que le compra o le vende. De aquí salen el RNC emisor/comprador por defecto y los datos del emisor en documentos fiscales. Absorbe el `settings.company` y el `f606_tax_id` actuales (fuente única, ver §9); la fila orgánica central (`companies`: nombre visible, slug, activo) no desaparece: es el registro SaaS, no el perfil fiscal operativo. |

Reglas:

- La identidad fiscal se normaliza (solo dígitos) igual que hoy hace el 606; la unicidad buscada es por documento dentro del tenant (con tolerancia a homónimos por rol).
- Los documentos históricos guardan **snapshot** de nombre/RNC al momento de emisión (ver Facturación), aunque el contacto cambie después.
- **Empleados**: la ficha de persona de Nómina (`pay_employees`) convergerá a un `Contact` con rol `empleado` + datos laborales propios de Nómina (salario, cuenta, contrato se quedan en Nómina). En esta fase no se migra nada; queda registrado como dirección de convergencia.

## 4. Productos y servicios

```mermaid
erDiagram
    PRODUCT ||--o{ PRODUCT_VARIANT : tiene
    PRODUCT_CATEGORY ||--o{ PRODUCT : clasifica
    UNIT_OF_MEASURE ||--o{ PRODUCT : mide
    PRICE_LIST ||--o{ PRODUCT_PRICE : contiene
    PRODUCT_VARIANT ||--o{ PRODUCT_PRICE : precio_en
```

| Entidad | Responsabilidad y reglas |
|---|---|
| `Product` | [EXISTE · core v6] Ítem vendible/comparable: `code` opcional único, `name`, `description`, `type` (`product`/`service`), `category_id` opcional, `unit_id` obligatorio (unidad base), `active`. Catálogo **de la empresa**, sin sucursal/almacén y **sin saldos ni cantidades**. Sin campo de impuestos todavía (integración futura en Ventas/Facturación). |
| `ProductVariant` | [EXISTE · core v6] Variante (talla, color, presentación…): `name`, `sku`/`barcode` opcionales únicos por tenant, `attributes_json` (objeto JSON clave→texto normalizado y único por producto), `is_default`, `active`. Todo producto/servicio nace con una variante predeterminada interna; los precios se asignan a variantes y el inventario (core v9, §5) se controla por variante, almacén y ubicación. |
| `ProductCategory` | [EXISTE · core v6] Árbol de categorías (padre/hijo) sin ciclos, nombre único por nivel; no se elimina si está en uso (se desactiva). |
| `UnitOfMeasure` | [EXISTE · core v6] `code` único, `dimension`, `factor_to_base` decimal exacto como texto (inmutable), `active`; semillas UND/PZ/CJ/PQ/KG/G/L/ML/M. Conversiones exactas solo dentro de la misma dimensión (`POST /api/products/units/convert`) con aritmética racional (`Fraction`/`Decimal`): decimal exacto si es finito o fracción reducida exacta si es periódico, sin redondeo ni float; cero válido, negativas rechazadas. |
| `PriceList` | [EXISTE · core v6] Lista nombrada (Minorista sembrada como predeterminada), `active`, `is_default` única; sin restricciones por sucursal ni multidivisa. |
| `ProductPrice` | [EXISTE · core v6] Precio por variante y lista, `price_cents` INTEGER >= 0, vigencia semiabierta `[valid_from, valid_to)` sin solapamientos entre precios activos (comprobado en transacción inmediata), `active`. El precio de un documento futuro se congelará en sus líneas al emitirse. |
| `ProductImage` | [EXISTE · core v7] Imagen principal/galería de un producto: `mime` JPG/PNG/WebP validado decodificando el contenido con Pillow (no se confía en MIME/nombre del navegador; límites 12 000 px/lado y 40 MP), `size_bytes` (máx. 4 MB), `original_name` saneado, `sort_order`, `is_primary` (una sola principal por producto vía índice parcial único), archivo en `uploads/<company_id>/products/` y metadatos en la BD del tenant. La primera imagen es principal; al eliminar la principal se promueve la siguiente; máximo 10 por producto; sin SVG. No es historial comercial: eliminar una imagen borra metadatos y archivo con integridad archivo→BD, rollback/restauración ante fallos y limpieza de huérfanos no referenciados del tenant. |

**Implementado en Etapa 4** (`foundation/products-domain`, core v7; contrato y API en `docs/PRODUCTS.md`). Servicios comparten las mismas entidades con `type=service` — nunca tablas paralelas. **Fuera de alcance del catálogo:** documentos de ventas/compras/facturación, impuestos por defecto, promociones, e-commerce y multidivisa. El inventario se implementó aparte en la Etapa 5 (core v9 tras correcciones de auditoría, §5 y `docs/INVENTORY.md`) reutilizando `products`/`product_variants` y los almacenes de la Etapa 2, sin añadir columnas de stock al catálogo. Decisiones de implementación: mutaciones solo administradores (lectura para miembros), variante predeterminada automática, factor/dimensión de unidades inmutables, `empaque` como dimensión separada de `cantidad`, imagen principal marcada dentro de la galería (`product_images`) con archivos aislados por tenant y sin SVG.

## 5. Inventario (por almacén y ubicación)

**Implementado en Etapa 5** (fusionado a `development` en `029f95a`, core v9 con correcciones de auditoría; contrato y API en `docs/INVENTORY.md`). El inventario es del tenant y se controla por **variante × almacén × ubicación** (los almacenes, ubicaciones y accesos operativos provienen de la Etapa 2, core v3). No duplica el catálogo ni crea tablas en el módulo `modules/inventario/`: el módulo solo presenta la UI.

```mermaid
erDiagram
    WAREHOUSE ||--o{ WAREHOUSE_LOCATION : ubica
    WAREHOUSE ||--o{ STOCK_MOVEMENT : registra
    WAREHOUSE_LOCATION ||--o{ STOCK_MOVEMENT : refina
    PRODUCT_VARIANT ||--o{ STOCK_MOVEMENT : mueve
    STOCK_MOVEMENT }o--|| STOCK_BALANCE : "proyecta a (variante x almacen x ubicacion)"
    STOCK_MOVEMENT ||--o{ STOCK_RESERVATION : reserva_origen
    STOCK_TRANSFER ||--o{ STOCK_TRANSFER_LINE : contiene
    STOCK_TRANSFER_LINE ||--o{ STOCK_MOVEMENT : "salida + entrada enlazadas"
    STOCK_COUNT ||--o{ STOCK_COUNT_LINE : "cuenta"
    STOCK_COUNT_LINE ||--o{ STOCK_MOVEMENT : "ajuste final"
```

| Entidad | Estado | Responsabilidad y reglas |
|---|---|---|
| `StockMovement` (`stock_movements`) | [EXISTE · core v9] | **Fuente de verdad.** Cada hecho físico (entrada, salida, ajuste, devolución, transferencia, conteo, consumo de reserva) es una fila inmutable: variante, producto, almacén, ubicación opcional (`NULL` = sin ubicación), `movement_type`, `quantity` TEXT decimal exacto **con signo**, motivo, `source_type`/`source_id`, lote/serie preparados, usuario y fecha-hora. Triggers SQLite bloquean UPDATE/DELETE; corrección = contramovimiento. Un movimiento con ubicación modifica solo el saldo de esa ubicación. Ajustes manuales exigen motivo y auditoría. |
| `StockBalance` (`stock_balances`) | [EXISTE · core v9] | **Proyección por bucket variante × almacén × ubicación** (PK incluye `location_id`; `''` = sin ubicación). Existencia = Σ movimientos del bucket; el saldo agregado del almacén es la suma exacta de sus ubicaciones. La mantiene la única función transaccional de aplicación de movimientos; reconstruible por ubicación (`verify`/`rebuild` admin, auditado). |
| `StockReservation` (`stock_reservations`) | [EXISTE · core v9] | Apartado por pedido/venta futura (`source_type`/`source_id`) opcionalmente asociado a una ubicación: **no es salida física** ni disminuye la existencia; disminuye solo lo *disponible* del bucket (`existencia − reservas activas`). Se libera sin movimiento o se consume generando `reservation_out` en el mismo bucket y enlazado (`consumed_movement_id`) en la misma transacción. |
| `StockTransfer` (`stock_transfers`) + `StockTransferLine` (`stock_transfer_lines`) | [EXISTE · core v9] | Cabecera con estado **DRAFT / CONFIRMED / CANCELLED** (`draft`/`confirmed`/`cancelled`) y varias líneas (variante, cantidad, ubicaciones origen/destino opcionales que heredan la cabecera). En borrador se editan cabecera/líneas; confirmar valida todas las líneas y genera `transfer_out` + `transfer_in` de todas en una sola transacción, con rollback total ante fallo; doble confirmación rechazada. Confirmada/cancelada inmutable (triggers condicionales); corrección = transferencia inversa. Admite ubicaciones distintas dentro del mismo almacén y traslados entre almacenes. |
| `StockCount` (`stock_counts`) | [EXISTE · core v9] | Conteo físico (cabecera) en borrador; al cerrar exige motivo obligatorio, valida integridad temporal de cada línea, calcula diferencias y genera `count_adjustment` solo donde hay diferencia en una única transacción; bloquea doble cierre (también concurrente). Cancelado no genera movimientos; cerrado/cancelado no se modifica ni se elimina físicamente. |
| `StockCountLine` (`stock_count_lines`) | [EXISTE · core v9] | Líneas contadas por variante + ubicación opcional con evidencia temporal: `counted_quantity`, `reference_balance`, `reference_movement_rowid`, `reference_at`, `expected_quantity`, `difference_quantity`, `subsequent_movements_json`, `adjustment_movement_id`, `final_balance`. Si existen movimientos posteriores en el bucket desde la referencia, el cierre se **rechaza** (`409 count_stale`) y exige reconciliar (recapturar referencia) para no comparar silenciosamente un conteo viejo con el saldo actual. |

Reglas de oro (implementadas y probadas en `tests/inventory.py`):

- Ningún proceso escribe saldos directamente: todo pasa por `_inv_apply_movement`; nunca updates ad-hoc de `StockBalance` desde pantallas. `rebuild` es una recuperación administrativa explícita que reconstruye cada bucket desde `stock_movements`.
- Ajustes manuales exigen motivo, usuario y auditoría; nunca edición de movimientos pasados (corrección = contramovimiento).
- Cantidades decimales exactas (sin `float` de cálculo), con escala/precisión acotadas; cero no es movimiento. **Integridad salidas vs reservas:** ninguna operación que reduzca la existencia física (salida, ajuste negativo, transferencia de salida, ajuste de conteo negativo) puede dejar el bucket por debajo de sus reservas activas (`physical_after - active_reserved_after >= 0`); si ocurre se rechaza con `409 insufficient_available`. La única excepción es consumir una reserva, que reduce existencia y esa reserva en la misma transacción. Con la política `allow_negative_inventory` (setting del tenant, por defecto `false`), los movimientos que dejarían un bucket negativo se rechazan con `409`; activada (solo admin, auditada), se permiten solo si no hay reservas activas comprometidas, conservando saldos exactos, auditoría y consistencia. La política es por tenant.
- Transferencias multi-línea y consumo de reservas con `BEGIN IMMEDIATE`: concurrencia serializada sin saldos negativos inconsistentes (salvo política activa) ni dobles cierres.
- Acceso operativo por almacén siempre en backend: admin/super opera todos los almacenes activos; un miembro solo los asignados (sucursal + almacén + membresía activa). Los listados (incluido buscador global) filtran por almacenes visibles; ubicaciones y saldos de un almacén sin acceso no son visibles ni operables.
- Preparado para **lotes y series** (columnas opcionales en movimiento/saldo) sin exigirlos a todos los negocios; la activación por producto/almacén y la valorización quedan para etapas posteriores.

## 6. Ventas y facturación

> **Implementado en la rama `foundation/sales-billing-domain` (Etapa 6, core v10; contrato y API en `docs/SALES.md`, pendiente de revisión/fusión).** Entidades: `sales_quotes`/`sales_quote_lines`, `sales_orders`/`sales_order_lines`, `sales_dispatches`/`sales_dispatch_lines`, `sales_invoices`/`sales_invoice_lines`, `sales_credit_notes`/`sales_credit_note_lines`, `sales_returns`/`sales_return_lines`, `sales_payments`/`sales_payment_allocations`, `sales_order_reservations` y `fiscal_document_sequences`. Reutiliza Contactos/Productos/Inventario mediante servicios del core, sin duplicar entidades. Dinero en centavos enteros, cantidades decimales exactas en texto, snapshots históricos, documentos emitidos inmutables, numeración comercial separada de la fiscal, secuencias configurables por tenant/tipo con asignación atómica y rangos/vigencias, despachos explícitos idempotentes, devoluciones con recepción física idempotente solo `restock`, y pagos 1:1 con `FinancialTransaction` mínima. Fuera de alcance: integración DGII, firma/certificados/e-CF, libros/declaraciones y contabilidad/conciliación.

```mermaid
flowchart LR
    Q[Cotizacion] --> O[Pedido de venta] --> F[Factura fiscal]
    O --> R[Devolucion]
    F --> CN[Nota de credito]
    P[Pago] --> PA[Asignacion de pago]
    PA --> F
    PA --> O
```

| Entidad | Responsabilidad y reglas |
|---|---|
| `SalesQuote` | Cotización comercial (no compromete stock salvo reserva explícita). |
| `SalesOrder` / `SalesOrderLine` | Pedido comercial confirmado: líneas con precio **congelado**, impuestos calculados, reservas de inventario al confirmar (según configuración). **Un pedido no es una factura.** |
| `SalesReturn` | Devolución de venta: entra mercancía (movimiento de inventario) y puede derivar en nota de crédito o reembolso según aplique. |
| `Invoice` / `InvoiceLine` | **Documento fiscal emitido** (conversión del pedido o venta directa): snapshot de contacto, líneas con impuestos DGII, numeración de `FiscalDocumentSequence`. Inmutable tras emitir (§6.1). |
| `CreditNote` | Corrección autorizada de una factura (anulación total/parcial o rebaja): referencia a la factura original y genera el movimiento inverso de inventario si hubo salida. |
| `FiscalDocumentSequence` | [EXISTE · core v10] Secuencias por tipo de documento fiscal según reglas DGII vigentes. **No se asume numeración independiente por sucursal**: la secuencia sigue lo que exija la norma fiscal aplicable (configurable por tenant y tipo, prefijo, rango, vigencia y estado; unicidad garantizada por BD y asignación atómica en transacción inmediata sin reutilizar números). |
| `Payment` / `PaymentAllocation` | [EXISTE · core v10] **`Payment` es el documento operativo del cobro** (quién pagó, cuánto, método, cuenta destino, fecha y a qué documento(s) se aplica vía `PaymentAllocation`). **No es un segundo hecho financiero**: al contabilizarse genera **exactamente un** `FinancialTransaction` (§8) que es el hecho económico de caja/banco; el saldo de cuentas se deriva de esos hechos, nunca de los `Payment`. Un pago puede repartirse entre varios documentos y uno puede recibir varios pagos. Borradores editables; contabilizado inmutable; anulación admin revierte asignaciones y marca la transacción como anulada. |

### 6.1 Inmutabilidad fiscal

- Una factura emitida no se edita ni se borra: correcciones solo vía `CreditNote` (o anulación dentro de la ventana que permita la norma, registrando motivo y auditoría).
- Toda emisión consume secuencia fiscal de forma transaccional y sin reutilizar números ante fallos posteriores a la asignación (huecos controlados según la norma).
- Los snapshots (nombre, RNC, precios, impuestos) quedan en el documento; cambios posteriores en catálogo/contacto no lo alteran.

## 7. Compras

```mermaid
flowchart LR
    PO[Orden de compra] --> GR[Recepcion de mercancia] --> SB[Factura de proveedor]
    SB --> VP[Pago al proveedor]
    GR --> INV[(Movimientos de inventario)]
```

| Entidad | Responsabilidad y reglas |
|---|---|
| `PurchaseOrder` / `PurchaseOrderLine` | Pedido al proveedor (contacto con rol proveedor), cantidades y precios pactados. |
| `GoodsReceipt` / `GoodsReceiptLine` | **Recepción física**: entra al inventario (movimientos) al recibirse, parcial o totalmente; no implica pago. |
| `SupplierBill` / `SupplierBillLine` | Factura del proveedor (registro contable/fiscal de la compra): se concilia contra recepciones (3-way match: orden ↔ recepción ↔ factura). |
| `VendorPayment` | Documento operativo del pago al proveedor: espejo de `Payment` en compras. Genera **un** `FinancialTransaction` de egreso (1:1) como hecho económico (§8); la recepción de mercancía no se marca "pagada" por recibirla, ni la factura se salda por recibirla.
| `VendorPaymentAllocation` | Equivalente a `PaymentAllocation` en compras: enlaza cada `VendorPayment` con la(s) factura(s) de proveedor saldadas y el monto aplicado a cada una (Σ asignaciones ≤ monto del pago). Es lo que define el **saldo por pagar** de cada factura de proveedor (total − Σ asignaciones vivas): un pago puede repartirse entre varias facturas y una factura puede recibir pagos parciales de varios `VendorPayment`, sin tocar jamás la recepción ni el hecho financiero (que es único por pago). |

La separación recepción/pago es obligatoria: tres momentos distintos (pedir, recibir, pagar) con sus propias líneas y estados.

## 8. Finanzas y contabilidad

```mermaid
erDiagram
    CASH_ACCOUNT ||--o{ FINANCIAL_TRANSACTION : movimientos
    BANK_ACCOUNT ||--o{ FINANCIAL_TRANSACTION : movimientos
    ACCOUNT_TRANSFER ||--|| FINANCIAL_TRANSACTION : "pata salida (origen)"
    ACCOUNT_TRANSFER ||--|| FINANCIAL_TRANSACTION : "pata entrada (destino)"
    FINANCIAL_TRANSACTION }o--o{ JOURNAL_ENTRY : "origen/contraparte de"
    JOURNAL_ENTRY ||--|{ JOURNAL_ENTRY_LINE : "partidas (suma cero)"
    FISCAL_PERIOD ||--o{ JOURNAL_ENTRY : "cierra el periodo"
    ACCOUNT ||--o{ JOURNAL_ENTRY_LINE : "clasifica"
```

| Entidad | Responsabilidad y reglas |
|---|---|
| `CashAccount` / `BankAccount` | Cuentas de efectivo y banco de la empresa (pertenencia a sucursal según configuración; saldos como proyección de movimientos, igual que inventario). |
| `PaymentMethod` | [EXISTE como capa mínima · core v10] Catálogo semilla del tenant (efectivo, transferencia, tarjeta, cheque) reutilizado por Ventas; la administración ampliada de métodos y cuentas corresponde a Finanzas. |
| `FinancialTransaction` | [EXISTE como capa mínima · core v10, unique por `(source_type, source_id)` y origen `sales_payment`] **El hecho económico único** en términos de caja/banco/cuenta (entrada/salida, monto en centavos, cuenta, método, fecha): nace de exactamente un origen — un `Payment`/`VendorPayment` (vía su documento, nunca además un registro manual gemelo), un gasto/pago operativo, una nómina pagada, una transferencia entre cuentas propias o un registro directo justificado. Es la **única** fuente de saldos de `CashAccount`/`BankAccount`; `Payment` y `VendorPayment` **no** mueven saldos por sí mismos, solo a través de su transacción enlazada. |
| `AccountTransfer` | Traslado entre **cuentas propias** (caja ↔ banco o banco ↔ banco): documento operativo que relaciona **exactamente dos** `FinancialTransaction` —la **salida** de la cuenta origen y la **entrada** a la cuenta destino— por el mismo monto. Ambas patas y el traslado se crean en **una sola operación atómica** (o las tres filas o ninguna); ninguna pata puede borrarse solas (corrección = contratransferencia enlazada con motivo). Sin esta entidad, una transferencia manual crearía hechos huérfanos sin trazabilidad mutua y los saldos de ambas cuentas cuadrarían solo por casualidad. |
| `Account` | Plan de cuentas contable (código, nombre, naturaleza). |
| `JournalEntry` / `JournalEntryLine` | Asiento de partida doble derivado de los hechos financieros/documentos: líneas deben sumar cero; el asiento referencia a su documento origen. |
| `FiscalPeriod` | Periodo contable con estados (abierto/cerrado): cerrarlo impide asientos/fechas dentro de él salvo reapertura auditada (o asiento de ajuste en el periodo siguiente, según política que se fije al implementar). |

Relaciones obligatorias y anti-duplicación:

- `Payment` **1:1** `FinancialTransaction` (tipo cobro); `VendorPayment` **1:1** `FinancialTransaction` (tipo egreso). La generación es parte de la misma operación transaccional que registra el pago: o se crean ambos o ninguno; jamás un pago sin su hecho ni un hecho "cobro de factura" sin su pago.
- `PaymentAllocation` (ventas) y `VendorPaymentAllocation` (compras) enlazan cada documento de pago con la(s) factura(s)/pedido(s) saldados, con el monto aplicado por documento (Σ asignaciones ≤ monto del pago) — es lo que define el saldo por cobrar y por pagar respectivamente, no el total del hecho financiero.
- `AccountTransfer` genera sus **dos** patas `FinancialTransaction` en una sola transacción (salida de origen + entrada a destino, mismo monto); nunca se registra una sola pata como "transferencia" ni se mueven saldos sin el documento que las enlaza.
- Todo documento con impacto monetario enlaza explícitamente con su(s) `FinancialTransaction`(es) (factura a crédito ≠ cobro: la factura nace sin hecho de caja hasta que hay `Payment`); éstas se enlazan con su asiento cuando la contabilidad esté activa para el tenant; los saldos de caja/banco se reconstruyen desde los hechos, igual que el inventario desde movimientos.
- **Sin registros financieros duplicados**: si Gastos ya registró un pago (`exp_payments`), Finanzas lo **referencia** como hecho de egreso con su origen — no lo recaptura como una segunda salida.

## 9. Integración con lo existente (convergencia, sin reescritura)

| Pieza actual | Convergencia prevista |
|---|---|
| Gastos `vendor` (texto) | `Contact` con rol proveedor (importación de valores distintos como contactos semilla, sin tocar el histórico) |
| Gastos `exp_payments`/reportes pagados | Cada pago registrado generará/enlazará su único `FinancialTransaction` de egreso (origen: pago de reporte de gastos) sin recapturar el hecho; el ciclo draft→submitted→paid se conserva |
| Nómina `pay_employees` | `Contact` rol empleado + datos laborales que permanecen en Nómina (contratos, salario, cuenta bancaria se mudan al modelo de cuenta del empleado cuando exista) |
| Nómina `pay_holidays` | Servicio/calendario laboral central del tenant (mismo contenido, dueño único) |
| Impuestos `rnc_emisor/rnc_comprador` (texto) | `ContactTaxProfile` por documento; el **snapshot fiscal** ya vive en cada factura 606 y no cambia |
| Impuestos `f606_tax_id` + `settings.company/currency` | **`CompanyFiscalProfile`** del tenant (única fuente, §2.1): absorbe el RNC que hoy vive solo en el módulo 606 y el nombre legal; **no** pasa a ser un contacto. `currency` sigue siendo configuración de presentación por tenant hasta fijar la fuente única de moneda |
| Settings de cálculo de Nómina (`dias_mes`, recargos…) | Claves propias del módulo con prefijo `nomina_*`, sin tocar funcionamiento |

Ninguna convergencia exige reescribir los módulos en esta fase: se documenta el destino y el plan de migración ordena la adopción por etapas con compatibilidad hacia atrás.

## 10. Reglas transversales

- **Tenant**: toda entidad de dominio vive en la BD del tenant; ninguna referencia cruzada entre archivos de tenant ni FKs hacia la central (la única relación lógica es `company_id` al exponer/auditar). Sin columna `tenant_id` redundant en tablas del tenant.
- **Sucursal/almacén**: lo operativo nuevo nace con su alcance (`branch_id` obligatorio donde aplique; `warehouse_id` en todo movimiento/reserva/saldo). La verificación de acceso es backend (§5.1): sin fila en `user_branch_access`/`user_warehouse_access` no hay listado, detalle ni mutación.
- **Identificadores**: texto (`<prefijo>_<hex>`) consistentes con el estilo actual; timestamps ISO UTC en texto; dinero siempre `*_cents INTEGER`.
- **Concurrencia**: patrón existente de guardarraíl `updated_at` (409) para ediciones simultáneas en documentos; emisión fiscal y transferencias con transacción inmediata que serialice la asignación de secuencia/saldo.
- **Auditoría**: crear/editar/anular/emitir/pagar/ajustar son operaciones sensibles auditables con actor y motivo cuando aplique (§7 de la auditoría técnica marca los huecos actuales a cerrar).
- **Estados**: cada documento con ciclo explícito y transiciones validadas en backend (nunca solo en la UI); borradores editables, emitidos inmutables (§6.1).

## 11. Fuera de alcance de la fase documental (ya cerrada)

> Nota de estado: esta sección describe el límite de aquella fase documental original; a la fecha ya se implementaron la organización (Etapa 2, core v3), contactos/perfil fiscal (Etapa 3, core v4/v5), el catálogo de productos (Etapa 4, core v7, incluida imagen principal/galería), el inventario centralizado por almacén y ubicación (Etapa 5, core v9, fusionado en `development`, merge `029f95a`) y Ventas y facturación (Etapa 6, core v10, en rama `foundation/sales-billing-domain`, con capa financiera mínima; pendiente de revisión/fusión). Compras y el resto de Finanzas siguen pendientes según sus etapas.

- Crear cualquier tabla de Productos/Inventario/Ventas/Compras/Finanzas o de la jerarquía de sucursales (solo diseño; la implementación va por las etapas del plan de migración).
- Marketplace y comercio electrónico (segunda etapa; el catálogo compartido los deja preparados).
- Cambiar código, migraciones o datos de los módulos existentes.
