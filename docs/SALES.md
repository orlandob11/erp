# Ventas y facturación — Etapa 6 (contrato implementado)

- **Rama:** `foundation/sales-billing-domain` (pendiente de revisión/fusión; no se modificaron `development` ni `main`).
- **Base:** `development` @ `330ca1a732ecb7493cef6723a35036ea57dc11ca`.
- **Implementación:** esquema y API en el núcleo (`server.py`, migración **core v10**, rutas `/api/sales/*`); módulo principal `modules/ventas/` solo aporta manifiesto, icono propio, página, Home y buscador. Sin microservicios, sin BD adicionales y sin tablas duplicadas de Contactos/Productos/Inventario.
- **Alcance fiscal:** prepara NCF/e-CF configurables y snapshots; **no** integra DGII, firma electrónica, certificados, envío/recepción e-CF, libros ni declaraciones.

## 1. Entidades y tablas (core v10)

| Entidad | Tabla(s) | Reglas principales |
|---|---|---|
| `SalesQuote` / `SalesQuoteLine` | `sales_quotes`, `sales_quote_lines` | Borrador editable; `draft→sent→accepted→converted` (o `rejected/expired/cancelled`); snapshots de descripción/SKU/precio/impuesto; totales calculados en backend en centavos enteros; una cotización solo se convierte una vez (índice único en `sales_orders.quote_id`). |
| `SalesOrder` / `SalesOrderLine` | `sales_orders`, `sales_order_lines` | Pedido comercial; `draft→confirmed→partially_fulfilled/fulfilled→partially_invoiced/invoiced` o `cancelled`; **confirmar no despacha ni factura**. Reserva opcional al confirmar (`reserve_stock`+`warehouse_id`) usando el servicio de Inventario. |
| `Dispatch` / `DispatchLine` (despacho explícito) | `sales_dispatches`, `sales_dispatch_lines`, `sales_order_reservations` | Salida física **solo** por despacho explícito; usa el servicio de Inventario (nunca escribe saldos); libera/consume reservas y recrea el remanente en la misma transacción; soporta parciales e idempotencia (`idempotency_key`). |
| `Invoice` / `InvoiceLine` | `sales_invoices`, `sales_invoice_lines` | Borrador editable/eliminable; al emitir congela snapshots de cliente y emisor, asigna número fiscal si se indica secuencia y queda **inmutable** (PATCH/DELETE rechazados). Factura total/parcial desde pedido o directa (bienes/servicios). `returned_quantity` y `credited_quantity` controlan disponibilidad de devolución/crédito. |
| `CreditNote` / `CreditNoteLine` | `sales_credit_notes`, `sales_credit_note_lines` | Corrige una factura emitida parcial/totalmente; referencia `invoice_line_id`; reduce `credited_total`/`balance_due`; emitida inmutable e idempotente; no repone stock por sí sola. |
| `SalesReturn` / `SalesReturnLine` | `sales_returns`, `sales_return_lines` | Devolución `draft→approved→received` (o `rejected/cancelled`); reserva cantidades en la línea de factura desde borrador y las libera al rechazar/cancelar; **aprobar no mueve stock**; solo la recepción física con disposición `restock` genera movimiento de entrada `return` vía Inventario, idempotente. Otras disposiciones (`discard`, `quarantine`, …) no ingresan stock. |
| `Payment` / `PaymentAllocation` | `sales_payments`, `sales_payment_allocations` | Borrador o contabilizado (`post:true` o `POST /payments/{id}/post`); un pago contabilizado crea **exactamente una** `FinancialTransaction` 1:1 (`source_type='sales_payment'`, unique `(source_type, source_id)`), y aplica asignaciones a facturas del mismo cliente/moneda en la misma transacción. Pago anticipado permitido sin asignaciones; aplicaciones posteriores vía `/payment-allocations`. Anulación admin revierte asignaciones y marca la transacción `voided` (sin borrar historial). |
| `FiscalDocumentSequence` | `fiscal_document_sequences` | Configurable por tenant y tipo (`document_type`), prefijo, rango `[range_start, range_end]`, `next_number`, vigencia `valid_from`/`valid_until` y estado `active/inactive/expired/exhausted`. Asignación atómica bajo `BEGIN IMMEDIATE`; nunca reutiliza números; unicidad `(document_type, prefix, range_start)` y número fiscal único en facturas. Numeración comercial (`COT-`, `PED-`, `FAC-`, `NC-`, `DEV-`, `PAG-`, `DIS-`) separada de la fiscal. |
| Integración financiera mínima | `payment_methods`, `financial_transactions` | Capa mínima en core v10 porque `PaymentMethod`/`FinancialTransaction` no existían antes de esta etapa. Semillas `pm_cash`, `pm_transfer`, `pm_card`, `pm_check`. No implementa cuentas de caja/banco, contabilidad, asientos ni conciliación; Finanzas reutilizará estos hechos por `source_type/source_id`. |

### 1.1 Decisiones de dominio

- **Dinero:** todos los importes de almacenamiento/API son enteros de centavos (`*_cents`; alias `subtotal`, `unit_price`, etc. también en centavos). Los flujos monetarios internos usan `Decimal` y redondeo `ROUND_HALF_UP`; el `float` no se usa para cálculo ni almacenamiento.
- **Cantidades:** `TEXT` decimal exacto con `Decimal` (sin float), validado en la frontera; admite fracciones hasta 4 decimales en la captura de líneas comerciales.
- **Impuestos:** `tax_rate` es una fracción decimal exacta en texto (`0.18` = 18 %), almacenada en cada línea; importes de impuesto calculados en backend por línea y totalizados. El cliente no puede imponer totales.
- **Snapshots históricos:** líneas guardan `description_snapshot`/`sku_snapshot` y precios/impuestos; facturas emitidas guardan `customer_snapshot` e `issuer_snapshot` (perfil fiscal). Cambios posteriores en catálogo/contactos no alteran el documento emitido.
- **Contactos:** se reutiliza `contacts` del dominio Contactos; el cliente debe existir, estar activo y tener rol `cliente`. **Productos:** se reutiliza `products`/`product_variants` del catálogo (bienes y servicios). **Inventario:** reservas, salidas y entradas de devolución pasan por los servicios/helpers de Inventario (`_inventory_service_reserve`, `_inventory_service_release_reservation`, `_inventory_service_outbound`, `_inventory_service_return_in`); nunca se escriben saldos directamente. Se respeta la política `allow_negative_inventory` y la protección de reservas activas.
- **Concurrencia e idempotencia:** escrituras bajo `BEGIN IMMEDIATE`; conflicto optimista opcional con `base_updated_at` en borradores de cotización/pedido/factura; claves de idempotencia únicas para confirmar pedido, despacho, emisión de factura/nota, recepción de devolución y creación/contabilización de pago. Reutilizar una clave con otro contenido/objeto devuelve `409 idempotency_conflict`.
- **Permisos:** operaciones comerciales para usuarios autenticados, respetando acceso a sucursal (pedidos, facturas, devoluciones, cobros) y almacén (reservas/despachos/recepción). Secuencias fiscales, anulación de factura y anulación de pago son solo `admin` (`401/403` + auditoría `sales.admin_denied`). Convertir cotización vencida exige `authorize_expired:true` de administrador.
- **Aislamiento:** todas las tablas viven en la BD SQLite del tenant; no hay FK entre tenants. Los IDs de otro tenant responden `404`/`400`.
- **Auditoría:** acciones durables `sales.*` (cotización, pedido, despacho, factura, nota de crédito, devolución, cobro, asignación, secuencia y denegaciones).
- **Finanzas/contabilidad fuera:** no se crean `JournalEntry`, `CashAccount`, `BankAccount`, conciliación ni declaraciones. La única escritura financiera es la `FinancialTransaction` 1:1 del pago contabilizado vía helpers públicos `_finance_create_transaction`/`_finance_void_transaction`.

## 2. Migración core v10 (v9 → v10)

- Ejecutada por `_init_tenant` en transacción controlada con rollback; registra `schema_versions(scope='core', version=10)` solo si todo el paso termina.
- Crea las tablas e índices de Ventas, secuencias fiscales, reservas de pedido, despachos y la capa financiera mínima; siembra idempotente de métodos de pago con `INSERT OR IGNORE`.
- **No destructiva:** conserva Contactos, Productos, Inventario, Organización y datos de módulos existentes. Probada en `tests/sales.py` sobre BD vacía, upgrade v9→v10 con datos previos, reejecución idempotente, rollback ante fallo (vista `sales_quotes` obstructora, sin tablas a medias) y `PRAGMA foreign_key_check` limpio. Las suites previas (`tests/contacts.py`, `organization.py`, `products.py`, `inventory.py`, `schema_migrations.py`) se actualizaron a la versión core vigente 10.

## 3. API `/api/sales/*`

Todas las rutas exigen sesión, CSRF (cabecera `X-ERP-Request: 1` u otra señal válida), aislamiento tenant y devuelven JSON con errores `{error, code?, details?}`. Listados paginados (`limit` 1–200, `offset`), búsqueda `q` y filtros de estado/fechas/cliente.

| Recurso | Endpoints |
|---|---|
| Catálogo de líneas | `GET /api/sales/variants?q=` (productos y servicios activos para líneas) |
| Métodos de pago | `GET /api/sales/payment-methods` |
| Secuencias fiscales (admin) | `GET/POST /api/sales/fiscal-sequences`; `GET/PATCH/DELETE /api/sales/fiscal-sequences/{id}` (no se elimina si tiene documentos emitidos) |
| Cotizaciones | `GET/POST /api/sales/quotes`; `GET/PATCH/DELETE /api/sales/quotes/{id}`; `POST /api/sales/quotes/{id}/status`; `POST /api/sales/quotes/{id}/convert` |
| Pedidos | `GET/POST /api/sales/orders`; `GET/PATCH/DELETE /api/sales/orders/{id}`; `POST /api/sales/orders/{id}/confirm`; `POST /api/sales/orders/{id}/cancel`; `POST /api/sales/orders/{id}/dispatch` |
| Despachos | `GET/POST /api/sales/dispatches`; `GET /api/sales/dispatches/{id}` |
| Facturas | `GET/POST /api/sales/invoices`; `GET/PATCH/DELETE /api/sales/invoices/{id}`; `POST /api/sales/invoices/{id}/issue`; `POST /api/sales/invoices/{id}/void` (admin) |
| Notas de crédito | `GET/POST /api/sales/credit-notes`; `GET/PATCH/DELETE /api/sales/credit-notes/{id}`; `POST /api/sales/credit-notes/{id}/issue`; `POST /api/sales/credit-notes/{id}/void` |
| Devoluciones | `GET/POST /api/sales/returns`; `GET/PATCH/DELETE /api/sales/returns/{id}`; `POST /api/sales/returns/{id}/approve|reject|cancel|receive` |
| Cobros | `GET/POST /api/sales/payments`; `GET/PATCH/DELETE /api/sales/payments/{id}`; `POST /api/sales/payments/{id}/post`; `POST /api/sales/payments/{id}/void` (admin) |
| Aplicaciones | `GET/POST /api/sales/payment-allocations` |
| Saldos e historial | `GET /api/sales/balances?contact_id=`; `GET /api/sales/customers/{contact_id}/history` |

Detalles relevantes de contrato:
- `POST /api/sales/payments` acepta `amount` (centavos) y `post:true`; `allocations:[{invoice_id, amount}]` se aplican atómicamente. `POST /payments/{id}/post` permite contabilizar un borrador (con `allocations` opcionales). `POST /payment-allocations` agrega una aplicación a un pago contabilizado.
- `POST /api/sales/invoices` con `sales_order_id` y sin `lines` factura todas las cantidades pendientes; con `lines:[{order_line_id, quantity}]` permite facturación parcial. Sin pedido exige `contact_id` y `lines` con producto/variante (o datos manuales permitidos).
- `POST /api/sales/dispatches` o `/orders/{id}/dispatch`: `warehouse_id` obligatorio de la sucursal, `lines` opcionales (sin `lines` despacha todo lo pendiente), `location_id` opcional, `idempotency_key` opcional.
- `POST /api/sales/returns/{id}/receive`: `warehouse_id` obligatorio, `location_id` opcional, `idempotency_key` opcional; solo `disposition='restock'` ingresa stock.
- Emitir factura/nota sin `fiscal_sequence_id` ni `fiscal_document_type` asigna solo número comercial; con tipo y/o secuencia asigna número fiscal atómico y valida tipo coincidente, rango y vigencia. Códigos de bloqueo: `fiscal_sequence_expired`, `fiscal_sequence_not_yet_valid`, `fiscal_sequence_exhausted`, `fiscal_sequence_unavailable`, `no_fiscal_sequence`.

## 4. Módulo y UI `modules/ventas/`

- Módulo principal en Home con icono propio (`modules/ventas/app/icon-512.png`), manifiesto y aporte de dashboard/buscador; sin tablas propias (`init_db` vacío).
- Secciones: **Resumen, Cotizaciones, Pedidos, Facturas, Notas de crédito, Devoluciones, Cobros, Secuencias fiscales** (esta última solo admin con aviso para miembros).
- Design System obligatorio: tokens v2, `kit.css?v=14`, `kit-ds.js?v=2`, `spa.js?v=16`, `ERP.initModuleTabs`, `ERP.modal`, `ERP.menu`, `ERP.paginator`, `ERP.setBtnLoading`, cards compactas `.item.compact` con avatar/estado/menú vertical, skeletos, estados vacío/error con reintento, confirmaciones, formularios con errores inline, foco/Escape del kit. CSS local mínimo `style.css?v=1` (sin `.wrap` propio).
- Flujos UI: alta de cotización con líneas dinámicas; detalle/transiciones; conversión a pedido; confirmación con reserva opcional; despacho explícito; factura desde pedido o directa y emisión con secuencia; candado de documentos emitidos con botón Imprimir; cobro con aplicación a factura; nota de crédito; devolución con aprobación y recepción; secuencias admin; búsqueda/filtros/empty; responsive 320/390/768/1280.
- Los documentos emitidos se muestran históricos/no editables; no se exponen acciones de edición/borrado y la impresión usa `@media print` local.

## 5. Pruebas

- `tests/sales.py`: dominio y migración (fresco, upgrade v9→v10, idempotencia, rollback, FK), CRUD/estados, conversión única y concurrente, reservas/despacho parcial/total/concurrente, facturación parcial/total, inmutabilidad y snapshots, secuencias agotadas/vencidas/configurables/concurrentes, notas de crédito parciales/totales/concurrentes, devoluciones/restock/no-restock/rechazo/idempotencia, pagos/anticipados/aplicaciones/anulación/concurrencia, 1:1 `FinancialTransaction`, búsqueda/filtros/saldos/historial, permisos admin/member/sucursal/almacén, aislamiento tenant y auditoría.
- `tests/sales_browser.py`: flujo real Playwright/Chromium sobre copia aislada (UI completa, Design System, icono, permisos member, Escape, responsive) — omitido con código 0 si Playwright no está instalado.
- Ambas suites se ejecutan en CI junto con las suites de regresión actualizadas a core v10.

## 6. Limitaciones y fuera de alcance

- Sin integración DGII/e-CF real, firma, certificados, envío/recepción, libros fiscales ni declaraciones: solo preparación configurable y snapshots.
- Capa financiera mínima (`payment_methods` + `financial_transactions`) hasta la Etapa de Finanzas; sin cuentas de caja/banco, conciliación, asientos contables, periodos fiscales ni saldos financieros derivados.
- Sin compras, inventario valorizado, costos, lotes/series en ventas, multidivisa (moneda única del tenant), promociones, e-commerce ni facturación recurrente.
- La numeración fiscal no asume secuencia independiente por sucursal; se configura por tenant/tipo con prefijo y rango según la norma aplicable.
