# Modelo de dominio del Core

- **Estado:** diseño aprobado para revisión — **sin implementar** (esta fase es documental; no se crean tablas de Productos/Inventario todavía).
- **Rama:** `docs/core-domain-model` sobre `main` @ `cffa174`.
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
| `branches` | [DISEÑO] | Sucursal de la empresa en el tenant. Una empresa puede tener muchas; se siembra una por defecto (`Casa Matriz`) al crear el tenant para que nadie esté obligado a usarlas. |
| `warehouses` | [DISEÑO] | Almacén de **una sola** sucursal (FK obligatoria). Es la unidad de control de inventario (§5). |
| `warehouse_locations` | [DISEÑO] | Ubicación física dentro del almacén (pasillo/estante/zona). Opcional en operación diaria; existe en el modelo desde el día uno para no migrar después. |
| `user_branch_access` | [DISEÑO] | Qué sucursales puede operar un usuario. **Sin fila = sin acceso** a esa sucursal (excepción: admin/super de empresa, según regla §9). |
| `user_warehouse_access` | [DISEÑO] | Qué almacenes puede operar un usuario; se evalúa junto a la sucursal contenedora. El inventario de un almacén sin acceso no es visible ni operable, ni siquiera en listados. |

Relaciones con lo existente: hoy **no hay** sucursales ni almacenes (todo es del tenant completo) y los módulos no filtran por sede. Al implementar (§ plan de migración), las entidades operativas nuevas nacen ya con `branch_id`/`warehouse_id` según aplique; las existentes (gastos, nómina, 606) no se migran retroactivamente salvo decisión explícita por módulo.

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
| `Contact` | Persona o empresa contraparte: nombre/razón social, documentos de identidad textuales (RNC/cédula/pasaporte según tipo), estado activo. **[PARCIAL]** Hoy fragmentada: `vendor` texto libre en Gastos y `rnc_emisor/rnc_comprador` texto en Impuestos. |
| `ContactRole` | Rol del contacto: `cliente`, `proveedor`, `empleado`, `otro` (relación N:M vía esta tabla). Un mismo contacto **puede ser cliente y proveedor a la vez**; prohibido modelar tablas separadas de clientes y proveedores para la misma persona/empresa. |
| `ContactAddress` | Direcciones (facturación, entrega, física) con tipo y banderas de uso. |
| `ContactPerson` | Persona de contacto dentro de una empresa-contacto (nombre, cargo, teléfono, correo). |
| `ContactTaxProfile` | Perfil fiscal RD: tipo de contribuyente, RNC/cédula validado (9/11 dígitos), régimen (consumidor final / crédito fiscal…). Es la fuente de los datos que hoy Impuestos guarda como texto en cada factura. |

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
| `Product` | Ítem vendible/comparable: código/SKU, nombre, tipo (`producto`/`servicio`), categoría, unidad de medida base, impuestos por defecto, activo. Catálogo **de la empresa**, reutilizable por ventas, compras, inventario y el comercio electrónico futuro. |
| `ProductVariant` | Variante (talla, color, presentación…): el inventario y los precios se controlan a este nivel. Un producto simple opera con una variante por defecto invisible al usuario. |
| `ProductCategory` | Árbol de categorías (padre/hijo) para clasificar sin afectar precios ni stock. |
| `UnitOfMeasure` | Catálogo (unidad, factor de conversión a la base). Las cantidades de documentos se guardan en la unidad del documento y se convierten al registrar movimientos. |
| `PriceList` | Lista de precios nombrada (minorista, mayorista, interna…), con vigencia opcional. |
| `ProductPrice` | Precio por variante y lista, en centavos, con vigencia. El precio de un documento se **congela en sus líneas** al emitirse; cambiar la lista no reescribe documentos. |

**No implementar todavía**: el catálogo se diseña aquí y se crea por primera vez en su fase del plan de migración. Servicios (sin stock) comparten entidades con `tipo=servicio` — nunca tablas paralelas.

## 5. Inventario (por almacén)

```mermaid
erDiagram
    WAREHOUSE ||--o{ STOCK_MOVEMENT : registra
    PRODUCT_VARIANT ||--o{ STOCK_MOVEMENT : mueve
    STOCK_MOVEMENT }o--|| STOCK_BALANCE : "proyecta a (variante × almacen)"
    STOCK_MOVEMENT ||--o{ STOCK_RESERVATION : reserva_origen
    STOCK_TRANSFER ||--o{ STOCK_MOVEMENT : "salida + entrada enlazadas"
    STOCK_COUNT ||--o{ STOCK_MOVEMENT : "ajusta segun conteo"
```

| Entidad | Responsabilidad y reglas |
|---|---|
| `StockMovement` | **Fuente de verdad.** Cada hecho físico (entrada, salida, ajuste, transferencia, conteo, devolución) es una fila inmutable: variante, almacén (y ubicación si aplica), cantidad con signo, motivo, documento origen, usuario, fecha-hora. Los lote/serie son columnas opcionales preparadas desde el diseño. |
| `StockBalance` | **Proyección** por (variante × almacén): existencia actual = Σ movimientos. Se mantiene transaccionalmente con cada movimiento y es reconstruible desde el historial en cualquier momento (verificación/verdad ante discrepancias). |
| `StockReservation` | Apartado por un pedido/venta: **no es salida física** ni disminuye la existencia; disminuye solo lo *disponible* (existencia − reservas). Se libera al cancelar o se consume al facturar/despachar. |
| `StockCount` | Conteo físico (cabecera + líneas contadas en su fase de implementación): al cerrar, genera movimientos de ajuste con motivo obligatorio. |
| `StockTransfer` | Traslado entre almacenes: **atómico** — salida del origen y entrada al destino en la misma transacción; o ambas o ninguna. |

Reglas de oro:

- Ningún proceso escribe saldos directamente: todo pasa por movimientos (con su trigger transaccional o función única de aplicación; nunca updates ad-hoc de `StockBalance` desde pantallas).
- Ajustes manuales exigen motivo, usuario y auditoría; nunca edición de movimientos pasados (corrección = contramovimiento).
- Preparado para **lotes y series** (columnas opcionales en movimiento/saldo) sin exigirlos a todos los negocios: se activan por producto/almacén cuando el negocio los necesita.
- El control es por **producto/variante y almacén**; la ubicación refina dentro del almacén cuando se usa.

## 6. Ventas y facturación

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
| `FiscalDocumentSequence` | Secuencias por tipo de documento fiscal según reglas DGII vigentes. **No se asume numeración independiente por sucursal**: la secuencia sigue lo que exija la norma fiscal aplicable (configurable por tipo, con unicidad garantizada por BD y control de concurrencia). |
| `Payment` / `PaymentAllocation` | El pago es un hecho de caja/banco; su **asignación** dice qué facturas/pedidos salda. Un pago puede repartirse entre varios documentos y uno puede recibir varios pagos — sin duplicar el hecho financiero. |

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
| `VendorPayment` | Pago al proveedor: hecho financiero separado; la recepción de mercancía no se marca "pagada" por recibirla, ni la factura se salda por recibirla. |

La separación recepción/pago es obligatoria: tres momentos distintos (pedir, recibir, pagar) con sus propias líneas y estados.

## 8. Finanzas y contabilidad

```mermaid
erDiagram
    CASH_ACCOUNT ||--o{ FINANCIAL_TRANSACTION : movimientos
    BANK_ACCOUNT ||--o{ FINANCIAL_TRANSACTION : movimientos
    FINANCIAL_TRANSACTION }o--o{ JOURNAL_ENTRY : "origen/contraparte de"
    JOURNAL_ENTRY ||--|{ JOURNAL_ENTRY_LINE : "partidas (suma cero)"
    FISCAL_PERIOD ||--o{ JOURNAL_ENTRY : "cierra el periodo"
    ACCOUNT ||--o{ JOURNAL_ENTRY_LINE : "clasifica"
```

| Entidad | Responsabilidad y reglas |
|---|---|
| `CashAccount` / `BankAccount` | Cuentas de efectivo y banco de la empresa (pertenencia a sucursal según configuración; saldos como proyección de movimientos, igual que inventario). |
| `PaymentMethod` | Catálogo (efectivo, transferencia, tarjeta, cheque…): alimenta pagos y reportes. |
| `FinancialTransaction` | Hecho económico único (cobro, pago, gasto operativo, transferencia entre cuentas…): nace de un documento (factura, pago a proveedor, gasto) **o** se registra directo; nunca se duplica el mismo hecho en dos subsistemas. |
| `Account` | Plan de cuentas contable (código, nombre, naturaleza). |
| `JournalEntry` / `JournalEntryLine` | Asiento de partida doble derivado de los hechos financieros/documentos: líneas deben sumar cero; el asiento referencia a su documento origen. |
| `FiscalPeriod` | Periodo contable con estados (abierto/cerrado): cerrarlo impide asientos/fechas dentro de él salvo reapertura auditada (o asiento de ajuste en el periodo siguiente, según política que se fije al implementar). |

Relaciones obligatorias: todo cobro/pago/documento enlaza explícitamente con su(s) `FinancialTransaction`(es) y éstas con su asiento cuando la contabilidad esté activa para el tenant; los saldos de caja/banco se reconstruyen desde movimientos, igual que el inventario. **Sin registros financieros duplicados**: si Gastos ya registró un hecho (p. ej. un pago), Finanzas lo referencia — no lo recaptura.

## 9. Integración con lo existente (convergencia, sin reescritura)

| Pieza actual | Convergencia prevista |
|---|---|
| Gastos `vendor` (texto) | `Contact` con rol proveedor (importación de valores distintos como contactos semilla, sin tocar el histórico) |
| Gastos `exp_payments`/reportes pagados | Hechos que al activar Finanzas se enlazan como `FinancialTransaction` de egreso referenciando el reporte; el ciclo draft→submitted→paid se conserva |
| Nómina `pay_employees` | `Contact` rol empleado + datos laborales que permanecen en Nómina (contratos, salario, cuenta bancaria se mudan al modelo de cuenta del empleado cuando exista) |
| Nómina `pay_holidays` | Servicio/calendario laboral central del tenant (mismo contenido, dueño único) |
| Impuestos `rnc_emisor/rnc_comprador` (texto) | `ContactTaxProfile` por documento; el **snapshot fiscal** ya vive en cada factura 606 y no cambia |
| Impuestos `f606_tax_id` + `settings.company/currency` | Perfil fiscal de la **empresa** (única fuente): absorbe el RNC que hoy vive solo en el módulo 606 |
| Settings de cálculo de Nómina (`dias_mes`, recargos…) | Claves propias del módulo con prefijo `nomina_*`, sin tocar funcionamiento |

Ninguna convergencia exige reescribir los módulos en esta fase: se documenta el destino y el plan de migración ordena la adopción por etapas con compatibilidad hacia atrás.

## 10. Reglas transversales

- **Tenant**: toda entidad de dominio vive en la BD del tenant; ninguna referencia cruzada entre archivos de tenant ni FKs hacia la central (la única relación lógica es `company_id` al exponer/auditar). Sin columna `tenant_id` redundant en tablas del tenant.
- **Sucursal/almacén**: lo operativo nuevo nace con su alcance (`branch_id` obligatorio donde aplique; `warehouse_id` en todo movimiento/reserva/saldo). La verificación de acceso es backend (§5.1): sin fila en `user_branch_access`/`user_warehouse_access` no hay listado, detalle ni mutación.
- **Identificadores**: texto (`<prefijo>_<hex>`) consistentes con el estilo actual; timestamps ISO UTC en texto; dinero siempre `*_cents INTEGER`.
- **Concurrencia**: patrón existente de guardarraíl `updated_at` (409) para ediciones simultáneas en documentos; emisión fiscal y transferencias con transacción inmediata que serialice la asignación de secuencia/saldo.
- **Auditoría**: crear/editar/anular/emitir/pagar/ajustar son operaciones sensibles auditables con actor y motivo cuando aplique (§7 de la auditoría técnica marca los huecos actuales a cerrar).
- **Estados**: cada documento con ciclo explícito y transiciones validadas en backend (nunca solo en la UI); borradores editables, emitidos inmutables (§6.1).

## 11. Fuera de alcance en esta fase

- Crear cualquier tabla de Productos/Inventario/Ventas/Compras/Finanzas o de la jerarquía de sucursales (solo diseño).
- Marketplace y comercio electrónico (segunda etapa; el catálogo compartido los deja preparados).
- Cambiar código, migraciones o datos de los módulos existentes.
