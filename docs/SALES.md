# Ventas, Facturación, Finanzas y Contabilidad — contrato core v11

- **Rama:** `foundation/sales-billing-domain` (pendiente de auditoría/aprobación; no se fusiona en `development` ni `main`).
- **Implementación:** esquema, API y permisos en el núcleo (`server.py`, migración **core v11** aditiva sobre v10, rutas `/api/sales/*` y `/api/prefs`); la UI se separa en cuatro módulos independientes: `modules/ventas/`, `modules/facturacion/`, `modules/finanzas/` y `modules/contabilidad/`, con utilidades y representación canónica compartidas en `app/sales-shared.js`.
- **Sin duplicar entidades:** Contactos, Productos e Inventario siguen siendo la fuente única; las tablas y la API existentes de Ventas/Facturación se mantienen compatibles. No se crean BDs adicionales ni tablas duplicadas.
- **Alcance fiscal:** estados y comprobantes preparados para integración/auditoría; **no** se simula aceptación DGII, firma electrónica, e-CF ni envío real de correo/WhatsApp. Contabilidad es un shell con puntos de integración; la contabilidad avanzada queda fuera de alcance.

## 1. Separación funcional por módulo

| Módulo | Navegación principal | Responsabilidad |
|---|---|---|
| **Ventas** (`order 24`) | Resumen, Cotizaciones, Pedidos, Seguimiento, Más → Devoluciones | Cotizaciones, pedidos, seguimiento/conversión, cantidades pendientes, despachos y devoluciones comerciales. Las vistas/acciones legacy de facturas, notas, cobros, cartera, secuencias y por facturar redirigen a Facturación o Finanzas sin duplicar operaciones. |
| **Facturación** (`order 25`) | Resumen, Facturas, Por facturar, Más → Notas de crédito / Documentos fiscales; FAB | Facturas (editor en una pantalla), orígenes directo/pedido/entrega, plantillas Clásica/Moderna/Minimal y personalización empresarial, representación histórica congelada, PDF/impresión/correo/WhatsApp preparados, estados documental/fiscal/financiero, notas de crédito y secuencias/documentos fiscales. |
| **Finanzas** (`order 26`) | Resumen, Cobros, Cartera, Anticipos, Caja y bancos, Más → Movimientos / Reversiones / Aplicaciones / Cuentas por pagar | Cobros, aplicaciones, anticipos, cuentas por cobrar, cuentas por pagar como integración pendiente, cuentas de caja/banco, movimientos y reversiones auditadas. El estado financiero de una factura se consulta desde Finanzas y se deriva de asignaciones/notas, no de campos aislados de Facturación. |
| **Contabilidad** (`order 27`) | Puntos de integración | Shell informativo con puntos preparados (Facturación, Finanzas, Ventas y Compras/CxP). No consume ni escribe operaciones, no crea asientos ni diarios y no duplica tablas de Ventas/Finanzas. |

## 2. Entidades y tablas

Se conservan las tablas v10 y se amplían de forma aditiva en **core v11**:

| Entidad | Tabla(s) | Reglas principales |
|---|---|---|
| `SalesQuote` / `SalesQuoteLine` | `sales_quotes`, `sales_quote_lines` | Borrador editable; `draft→sent→accepted→converted` (o `rejected/expired/cancelled`); snapshots y totales en backend; conversión única. |
| `SalesOrder` / `SalesOrderLine` | `sales_orders`, `sales_order_lines` | `draft→confirmed→partially_fulfilled/fulfilled→partially_invoiced/invoiced` o `cancelled`; confirmar no despacha ni factura; reserva opcional vía Inventario; `invoiced_quantity` evita sobre-facturación. |
| `Dispatch` / `DispatchLine` | `sales_dispatches`, `sales_dispatch_lines`, `sales_order_reservations` | Salida física explícita e idempotente por Inventario; `sales_dispatch_lines.invoiced_quantity` y `sales_invoice_lines.sales_dispatch_line_id` enlazan entrega y factura. |
| `Invoice` / `InvoiceLine` | `sales_invoices`, `sales_invoice_lines` | Borrador editable/eliminable; al emitir queda inmutable y congela `representation_snapshot` (`erp.invoice.representation.v1`). Separa `document_status` (`draft/issued/voided`), `fiscal_status` (`not_applicable/pending/in_process/accepted/rejected/attention/cancelled`) y estado financiero derivado. `base_discount_amount_cents` preserva el descuento de línea original y `discount_amount_cents` incluye el prorrateo global. |
| `CreditNote` / `CreditNoteLine` | `sales_credit_notes`, `sales_credit_note_lines` | Corrige una factura emitida; `fiscal_status` propio; reduce `credited_total`/`balance_due`; emitida inmutable/idempotente; no repone stock. |
| `SalesReturn` / `SalesReturnLine` | `sales_returns`, `sales_return_lines` | Devolución comercial `draft→approved→received` (o `rejected/cancelled`); solo la recepción física `restock` mueve Inventario; aprobar no modifica el crédito financiero ni crea nota de crédito. |
| `Payment` / `PaymentAllocation` | `sales_payments`, `sales_payment_allocations` | Borrador o contabilizado (`post:true` o `/post`); crea exactamente una `FinancialTransaction` 1:1; `account_id` apunta a una cuenta financiera; aplicaciones posteriores vía `/payment-allocations`; no se permite sobrepago (aplicación > saldo de factura o > importe disponible del cobro); anulación auditada revierte asignaciones y marca la transacción `voided`. |
| Cuentas financieras | `finance_accounts` | Semilla idempotente `fa_cash` (Caja general) y `fa_bank` (Banco general); `type` cash/bank, moneda, activo; alta/consulta vía `/api/sales/finance/accounts`. |
| Secuencias fiscales | `fiscal_document_sequences` | Configurables por tipo/rango/vigencia, asignación atómica sin reuso; numeración comercial separada de la fiscal. |
| Permisos granulares | `sales_permission_grants` | Overrides por usuario (`allowed` 0/1) auditados; admin/super mantiene bypass total; `member` conserva defaults compatibles. |
| Preferencias UI | `user_prefs` (central) | `GET/PATCH/POST/PUT /api/prefs` por usuario/empresa; GET expone solo claves `ui.*`; Facturación recuerda tarjetas/tabla. |

## 3. Representación canónica e historial congelado

- Esquema `erp.invoice.representation.v1`, generado en servidor e incluido en el detalle/snapshot de la factura. Contiene plantilla, personalización (color, logo, pie, contacto), emisor, cliente, datos de factura/comprobante, líneas, totales, estado fiscal y resumen financiero.
- Facturas `issued`/`voided` conservan el snapshot JSON creado al emitir. Cambios posteriores de plantilla, logo, color, pie o contacto no alteran la representación histórica; los borradores usan la configuración vigente y admiten `?template=` para vista previa.
- `app/sales-shared.js` (`SalesShared.repHtml`) renderiza la misma representación para vista previa en vivo, detalle, impresión, correo y WhatsApp. El endpoint `GET /api/sales/invoices/{id}/pdf` genera el PDF backend desde la misma representación (`application/pdf`, `Cache-Control: no-store`, auditoría `sales.invoice_download`).
- Correo y WhatsApp preparan el mensaje localmente (`Copiar mensaje`, `mailto:` opcional en correo) y avisan que el ERP no envía automáticamente; no simulan integración.

## 4. Estados y Finanzas

- **Documental:** `draft`, `issued`, `voided`.
- **Fiscal:** `not_applicable`, `pending`, `in_process`, `accepted`, `rejected`, `attention`, `cancelled`. `POST /api/sales/invoices/{id}/fiscal-status` es un punto de integración/auditoría con permiso `sales.invoices.fiscal_status`; una factura anulada sin actividad pasa fiscal a `cancelled`.
- **Financiero:** `not_applicable`, `unpaid`, `partially_paid`, `paid`, `overdue`, `credit_balance`, `voided`; se deriva de `sales_payment_allocations` vigentes de cobros contabilizados, notas de crédito emitidas y vencimiento. Factura anulada devuelve saldo 0 y estado `voided`.
- **Resumen/Cartera:** `GET /api/sales/finance/summary` expone cartera, vencidos, pendientes fiscales (`pending/in_process/attention`), anticipos disponibles, cuentas y `payables_integration: purchases_pending`. Cartera: `/api/sales/finance/receivables`; anticipos: `/api/sales/finance/advances`; cuentas: `/api/sales/finance/accounts`; movimientos: `/api/sales/finance/transactions`; reversiones: `/api/sales/finance/reversals`.
- **Cobro precargado:** Facturación navega a Finanzas con `?accion=cobro&invoice_id=...&contact_id=...&amount=...` (importe decimal); Finanzas valida monto/saldo y método antes de enviar y el backend sigue siendo la autoridad.

## 5. Permisos granulares y auditoría

- Catálogo `SALES_PERMISSION_CATALOG` con permisos independientes por módulo: aplicar descuentos de línea (`sales.invoices.discount.apply`), autorizar descuentos globales/especiales (`sales.invoices.discount.special`), emitir/autorizar notas de crédito, gestionar/consultar secuencias fiscales, descargar/imprimir documentos (`sales.invoices.download`), consultar historial (`sales.history.view`), configurar plantillas, gestionar caja/bancos, contabilizar/aplicar/anular cobros, administrar overrides (`sales.permissions.manage`), entre otros.
- `member` conserva los defaults compatibles v10 (sin permisos especiales como descuento global, anulación de factura/cobro, estado fiscal, secuencias, cuentas financieras u overrides). Los overrides por usuario se gestionan en `/api/sales/permissions` y `/api/sales/permissions/{user_id}`; cada cambio y denegación registra auditoría (`sales.permissions_update`, `sales.permission_denied`).
- La autorización por ruta se centraliza en `route_permission(method, path)` dentro de `_sales_route`; la UI oculta acciones no permitidas, pero el backend siempre decide.
- Otras acciones auditadas: creación/emisión/anulación de documentos, cobros/aplicaciones/reversiones, cambios de configuración de facturación, descargas PDF, actualizaciones de estado fiscal y overrides.

## 6. Migración core v11 (v10 → v11)

- Aditiva e idempotente, ejecutada dentro de la transacción controlada de `_init_tenant`; registra `schema_versions(scope='core', version=11)`.
- Agrega `finance_accounts` y `sales_permission_grants`; columnas de estados, snapshot de representación, plantilla, descuento global, campos comerciales, vínculo factura-entrega y `account_id` en pagos/transacciones; backfill de transacciones y cobros existentes a `fa_cash`/`fa_bank` según método de pago, de `base_discount_amount_cents`, de estados documentales/fiscales y de snapshots de representación para facturas ya emitidas.
- **Datos preservados:** facturas, líneas, cobros, movimientos, notas de crédito y devoluciones existentes mantienen números e importes. Probada en `tests/sales_contract.py` con upgrade real v10→v11 sobre datos existentes, reejecución idempotente y `PRAGMA foreign_key_check` limpio; `tests/schema_migrations.py` verifica la versión core vigente 11.

## 7. API ampliada relevante

Se mantienen las rutas `/api/sales/*` de v10 y se agregan/amplían:

| Recurso | Endpoints / campos |
|---|---|
| Preferencias UI | `GET/PATCH/POST/PUT /api/prefs` |
| Permisos | `GET /api/sales/me/permissions`; `GET /api/sales/permissions`; `PATCH/PUT /api/sales/permissions/{user_id}` |
| Configuración de facturación | `GET/PATCH/PUT /api/sales/billing-settings` (incluye `issuer` para vista previa) |
| Representación/PDF | `GET /api/sales/invoices/{id}/representation?template=`; `GET /api/sales/invoices/{id}/pdf` |
| Estado fiscal | `POST /api/sales/invoices/{id}/fiscal-status` |
| Por facturar | `GET /api/sales/pending-billing?source=order|delivery` (incluye `quantity_pending` por línea) |
| Factura desde entrega | `POST /api/sales/invoices` con `sales_dispatch_id` y/o líneas `dispatch_line_id`; enlaza `sales_dispatch_line_id` y valida pendientes de entrega/pedido |
| Descuentos | `global_discount`/`global_discount_cents` en factura; prorrateo determinista sobre base imponible; `base_discount_amount_cents` conservado |
| Finanzas | `GET /api/sales/finance/summary|receivables|payables|advances|accounts|transactions|reversals`; `POST/PATCH /api/sales/finance/accounts` |
| Pagos | `account_id` opcional (o cuenta por defecto según método); aplicaciones validadas contra saldo/importe disponible; anulación con permiso `sales.payments.void` |
| Catálogo de líneas | `GET /api/sales/variants?q=&limit=&offset=` se mantiene para buscadores remotos |

Detalles de contrato existentes de v10 que se conservan: importes en centavos enteros, cantidades decimales exactas en texto, `tax_rate` como fracción decimal, snapshots de cliente/emisor/líneas, idempotencia en confirmación/despacho/emisión/pago, aislamiento tenant y alcance por sucursal/almacén.

## 8. Pruebas y CI

- `tests/sales.py`: suite de dominio/API v11 (compatibilidad v10, flujos comerciales, facturación, pagos, notas, devoluciones, permisos, aislamiento, auditoría y migración base).
- `tests/sales_contract.py`: suite nueva del contrato v11: módulos independientes, migración v10→v11 con datos, permisos/overrides/auditoría, descuentos y prorrateo, representación congelada/PDF, estados separados, finanzas/cuentas/anticipos/sobrepago/reversiones, prefs, orígenes pedido/entrega, devolución comercial y shell contable.
- `tests/sales_browser.py`: Chromium real sobre copia aislada; Home con cuatro módulos, Ventas comercial y redirecciones, Facturación (editor responsive, alta rápida, plantillas, congelamiento, PDF/impresión/correo/WhatsApp, estado fiscal, nota de crédito, prefs, por facturar/origen entrega), Finanzas (cobro precargado, sobrepago UI, cobro parcial, anticipo/aplicación, cartera, caja/bancos, movimientos, reversión), Contabilidad y permisos member.
- `tests/schema_migrations.py` y el resto de regresiones (núcleo, RBAC, organización, contactos, productos, inventario, UI Kit y navegadores) se ejecutan en CI sobre el SHA de la rama; `tests/sales_browser.py` se omite con código 0 si Playwright no está instalado fuera de CI.

## 9. Límites de esta entrega

- Sin DGII/firma electrónica/e-CF real ni envío automático de correo/WhatsApp.
- Sin contabilidad avanzada (plan de cuentas completo, diarios, estados financieros ni conciliación); Contabilidad solo expone puntos de integración.
- Sin módulo de Compras: cuentas por pagar queda como integración pendiente en Finanzas.
- Sin compras, inventario valorizado, costos, lotes/series en ventas, multidivisa (moneda única del tenant), promociones, e-commerce ni facturación recurrente.

## 10. Correcciones UX integrales (Ventas y Facturación)

- **Ventas — apertura y lookups:** `ensureLookups()` consulta únicamente las cinco fuentes necesarias (contactos cliente, sucursales, almacenes, ubicaciones y variantes); se eliminó la referencia obsoleta a `payment_methods`/`calls[5]` que provocaba `undefined is not an object (evaluating 'calls[i].status')`. Cada respuesta se valida por estructura y las consultas opcionales (almacenes/ubicaciones) degradan sin bloquear la apertura; un fallo o estructura inesperada en una consulta indispensable muestra un banner comprensible con **Reintentar** y sin excepciones no controladas. Ventas ya no consulta `payment-methods` (pertenece a Finanzas).
- **Ventas — navegación y FAB:** la barra inferior mantiene Resumen/Cotizaciones/Pedidos/Seguimiento/Más; Seguimiento usa el icono `truck` del kit (`app/kit.js` v21) y el atajo del manifiesto se actualizó. Se retiraron los botones rápidos individuales del resumen; la creación se centraliza en el FAB compartido (`ERP.setFab` + `.fab`), que abre un menú contextual con Nueva cotización, Nuevo pedido y Nueva devolución filtrado por `sales.quotes.manage`, `sales.orders.manage` y `sales.returns.manage`. Los accesos de creación de cada sección se conservan y respetan los mismos permisos. En móvil el contenido deja espacio para que ningún botón quede bajo el FAB ni bajo el Tab bar.
- **Facturación — tabla de detalle:** la representación canónica (`repHtml`) usa `<colgroup>` y columnas explícitas; `.rep-table` emplea `table-layout:fixed` con ancho mínimo de 680 px, prioridad para Descripción y columnas numéricas acotadas (54–100 px). En móvil la tabla se desplaza horizontalmente dentro de `.rep-table-wrap` sin desbordar la página; las descripciones usan salto natural (`word-break:normal`, `overflow-wrap:break-word`, sin guionado automático) y SKU/unidades permanecen completos. El PDF backend (`_sales_representation_pdf`) envuelve la descripción completa y conserva el SKU en lugar de truncarla a 46 caracteres.
- **Facturación — detalle de factura:** las acciones se agrupan en dos dropdowns accesibles, **Acciones** (Editar/Emitir/Eliminar borrador, Cobrar en Finanzas, Crear nota de crédito, Consultar estado fiscal, Anular factura según estado y permisos) y **Exportar** (Descargar PDF, Imprimir, Preparar correo, Preparar WhatsApp según estado y permisos). Usan `ERP.menu` con `aria-haspopup`, `aria-expanded`, `role=menu/menuitem`, flechas/Home/End, Escape, cierre por clic exterior, retorno de foco y objetivos táctiles de 44 px. `ERP.menu` ahora admite `onClose` opcional y sincroniza `aria-expanded` del disparador.
- **Tarjetas de facturas en móvil:** en `<=720px` el bloque principal conserva número/cliente con ancho amplio, el importe se muestra legible y los tres estados van en una sección inferior independiente que puede envolver etiquetas completas sin `nowrap`/ellipsis. Las listas de Ventas con cliente largo e importe alto adoptan el mismo criterio de fila principal amplia y metadatos/acciones en fila inferior. Las vistas Tabla no se alteraron.
- **Iconos de módulos:** cada módulo de esta rama tiene identidad propia en `icon-512.png` y `icon-192.png` (Ventas: cotización con flecha de crecimiento; Facturación: comprobante con sello; Finanzas: billetera con moneda; Contabilidad: libro contable), con la misma familia visual (fondo redondeado degradado, glifo blanco y acento) pero contenido binario distinto. `module.json` declara `icons` 192/512 y el Home/Favicon usan el archivo de cada módulo.
- **Auditoría visual:** `tests/sales_browser.py` recorre Ventas y Facturación en 320/360/390/430/768/1024/1280 px, verificando que no exista scroll horizontal de página, elementos fuera del viewport, contenido interactivo bajo FAB/Tab bar, modales fuera de pantalla ni dropdowns recortados; también mide las columnas reales de la tabla y las tarjetas de facturas. Evidencia visual en `docs/sales-evidence/`.
- **Pruebas nuevas:** apertura normal/fallida/vacía/estructura inesperada de lookups con reintento; icono `truck` renderizado; FAB y permisos; dropdowns Acciones/Exportar por estado y permisos con teclado/Escape/foco; tabla con descripción corta/larga, SKU, unidad y múltiples filas en escritorio y móvil; regresión de PDF/impresión; iconos 192/512 diferenciados.
