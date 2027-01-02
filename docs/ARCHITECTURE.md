# Arquitectura del ERP

- **Estado:** vigente (describe el sistema real: Etapas 1–4 fusionadas en `development` y Etapa 5 auditada, aprobada y fusionada a `development` con correcciones (core v9, merge `029f95a`); la evolución Ventas/Facturación/Finanzas/Contabilidad (core v11, sobre la Etapa 6 v10) está implementada en la rama `foundation/sales-billing-domain` pendiente de auditoría/aprobación; `main` @ `8934084` sigue siendo la última versión entregable hasta la primera promoción etiquetada).
- **Modelo de dominio:** aprobado y fusionado a `main` (`505f887`); ver `CORE_DOMAIN_MODEL.md`.
- Este documento reemplaza la propuesta anterior (FastAPI/PostgreSQL como destino). La decisión de persistencia vigente es la contraria y queda cerrada en §2.

## 1. Principios

1. **Monolito modular con un solo despliegue.** El núcleo y los módulos corren en un único proceso Python; no hay microservicios ni colas externas. Redis, S3 u otros servicios solo si una necesidad medida lo justifica.
2. **Evolución incremental, sin reescrituras.** Cada capacidad nueva se integra al monolito; los módulos existentes (Gastos, Nómina, Impuestos) no se reescriben para encajar en el modelo.
3. **Datos operativos aislados por tenant en SQLite independiente** (§2), con una BD central para el Core SaaS.
4. **Los módulos son código confiable, no sandbox.** Se cargan con `importlib` en el proceso del núcleo; la frontera entre módulos es disciplina de contrato (tablas, rutas, permisos), no aislamiento de ejecución.
5. **Suscripción fail-closed.** Sin membresía activa o sin suscripción vigente (+ gracia readonly acotada) no hay acceso al tenant, salvo el super-admin de plataforma.
6. **Instalación ≠ activación.** Un módulo puede estar descubierto (código presente) y desactivado por empresa sin borrar sus datos (§6).

## 2. Decisión de persistencia (cerrada)

| Aspecto | Decisión vigente |
|---|---|
| Stack | Python 3 (stdlib: `http.server.ThreadingHTTPServer`, `sqlite3`) + JS vanilla en el navegador. Sin framework web ni ORM. |
| BD del Core SaaS | **Central compartida** `erp.db` (SQLite): empresas, usuarios globales, membresías, sesiones, planes/suscripciones, auditoría global, preferencias de usuario. |
| BD operativa | **Una SQLite independiente por tenant**: `tenants/<company_id>.db` con `settings`, `installed_modules`, `schema_versions`, datos IA del tenant y las tablas de cada módulo. |
| PostgreSQL | **No es el destino inmediato.** Podría re-evaluarse solo con evidencia medida (contención de escritura sostenida, tamaño por tenant, necesidad multi-proceso real). Hasta entonces está descartado: contradiría el aislamiento físico actual y obligaría a reescribir toda la capa de persistencia. |
| Aislamiento | **Físico por archivo**, no por columna: las tablas de módulo **no llevan `company_id`** (salvo las del core central). La empresa en contexto la fija la sesión (`_LOCAL.company_id`) y `tenant_db()` abre el archivo correspondiente. |

## 3. Arquitectura real hoy

```mermaid
flowchart LR
    subgraph Cliente["Navegador (PWA + SPA shell)"]
        SPA["Shell SPA: vistas cacheadas,\nCSS por vista, historial"]
        KIT["Kit core: topbar/tabbar,\ncomponentes, chat IA, escáner QR"]
    end
    subgraph Server["server.py — proceso unico (ThreadingHTTPServer)"]
        CORE["Nucleo: auth, empresas,\nsuscripciones, auditoria, IA"]
        REG["Registro de modulos\n(discover al arrancar)"]
        GM["Gastos"]
        NM["Nomina"]
        IM["Impuestos 606"]
        CM["Contactos"]
        PM["Productos"]
        IVM["Inventario"]
        SVM["Ventas"]
        FCM["Facturacion"]
        FNM["Finanzas"]
        CTM["Contabilidad (shell)"]
        CORE --> REG
        REG --> GM & NM & IM & CM & PM & IVM & SVM & FCM & FNM & CTM
    end
    subgraph Datos["SQLite (WAL, FK on)"]
        CDB[("erp.db\nCore SaaS")]
        T1[("tenants/&lt;co&gt;.db\ntenant A")]
        T2[("tenants/&lt;co&gt;.db\ntenant B")]
    end
    Cliente --> Server
    CORE --> CDB
    CORE --> T1 & T2
    GM & NM & IM & CM & PM & IVM & SVM & FCM & FNM & CTM --> T1 & T2
```

- **Un solo servicio Docker** (`docker-compose.yml`, repo montado en `/app`). Sin colas externas: ni siquiera hay Redis; las sesiones colaborativas (escaneo/share de Impuestos) viven en memoria del proceso — consecuencia aceptada y documentada en la auditoría técnica (A3).
- **SPA shell del core:** navegación entre Home y módulos sin recarga completa, con vistas cacheadas (LRU), CSS por vista y host único para singletons (chat/toast/diálogos). Fuera de `/erp` (landing, login clásico) el SPA no se activa; la carga directa de un módulo (MPA) sigue funcionando.
- **IA del núcleo:** proveedor/modelo/clave por tenant, chat persistido en la BD del tenant (`ai_chats`, `ai_pending`), herramientas registradas por los módulos con confirmación para las destructivas y gate de admin cuando aplica. Si la IA está desactivada en Cuenta, su interfaz desaparece (ver `docs/AGENT_DEVELOPMENT_RULES.md`).

## 4. Core SaaS central (`erp.db`)

Responsabilidades exclusivas del núcleo:

- **Usuarios globales** (`users`): identidad única por correo; la contraseña va hasheada (PBKDF2). El campo `username` es, en la práctica, el correo normalizado.
- **Empresas** (`companies`) y **membresías** (`memberships`): la membresía (rol `admin|member`, activa) por empresa es la **fuente autoritativa** de autorización dentro de cada tenant. Existen aún columnas legadas `users.company_id/role` como fallback histórico (deuda M1 en la auditoría técnica).
- **Sesiones**: token opaco en cookie `HttpOnly`, solo su hash SHA-256 en BD, con `company_id` de la sesión (empresa activa) y expiración deslizante de 30 días. Cambiar de empresa reescribe `sessions.company_id`.
- **Planes y suscripciones** (`plans`, `subscriptions`): precio en centavos enteros; estados `trial/active/past_due/canceled/expired`; si una empresa no tiene suscripción utilizable queda **bloqueada** (fail-closed), con 7 días de gracia en solo-lectura tras el vencimiento. La "vigente" es la última fila por `rowid`.
- **Auditoría global** (`audit_events`): acciones con actor, empresa, detalle JSON truncado; best-effort (nunca tumba la petición).
- **Plataforma**: panel `/super/` (solo `is_super`), registro de empresas, analítica de landing (`events`, sin retención por ahora).

Lo que **no** vive en la central (sorpresa frecuente, verificado): `settings`, `installed_modules` y `schema_versions` son tablas **de cada tenant**, no centrales.

## 5. Base de datos del tenant

El sistema visual compartido (tokens v2, layout `.wrap` único, componentes del kit en `app/kit.css`/`app/kit.js`/`app/kit-ds.js` y laboratorio interno en `ui-kit/`) se define en `docs/DESIGN_SYSTEM.md` y se consume igual desde el Home y desde cada módulo. La ruta `/erp/ui-kit` y todos sus assets (HTML/JS/CSS y el frame de vista previa) están protegidos por backend para administradores de tenant o super; el frame de vista previa es el único recurso que permite `frame-ancestors 'self'` para las media queries reales del selector de viewport. La SPA comparte `design-tokens.css` entre vistas y ordena los scripts de página al montar.

Cada empresa opera sobre su propio archivo SQLite. Contenido:

- **Configuración del tenant**: tabla `settings` (clave/valor): `currency`, `company` (del core) y claves con scope de módulo (`f606_*` en Impuestos; `nomina_*` en Nómina). La identidad fiscal de la empresa tiene fuente única en el `CompanyFiscalProfile` del tenant (modelo de dominio §2.1; absorbe `f606_tax_id`/`settings.company` en la Etapa 3 del plan); el namespace por módulo quedó aplicado en la Etapa 1 PR C (`nomina_*` en Nómina, `f606_*` en Impuestos; las claves del core `currency`/`company` solo las escribe un admin, con lectura de compatibilidad de las claves legadas de Nómina hasta su primera escritura) y la moneda única sigue como deuda M3 de la auditoría. El inventario usa además la clave de tenant `allow_negative_inventory` (false por defecto, solo admin, auditada). La fundación organizacional (Etapa 2, core del tenant v3) vive en la BD del tenant: `branches` → `warehouses` → `warehouse_locations` más `user_branch_access`/`user_warehouse_access` (referencias a usuarios del Core validadas contra membresía activa en cada chequeo, sin FK entre archivos), con siembra idempotente de «Casa Matriz»/«Almacén principal» y helpers centrales `require_branch_access`/`require_warehouse_access`/`require_location_access` definidos como controles operativos (rechazan recursos inactivos y su cadena sucursal→almacén→ubicación, incluso para administradores, que sí pueden verlos y gestionarlos vía la API administrativa); los booleanos de la API de organización (`active`/`is_default`) exigen JSON true/false reales. Los módulos funcionales actuales aún no filtran por sucursal (integración por módulo pendiente, explícita). Los **contactos compartidos** (Etapa 3, core v4) viven también en la BD del tenant: `contacts` + `contact_roles` (cliente/proveedor/empleado/otro, N:M) + `contact_addresses` + `contact_persons` + `contact_tax_profiles`, sembrados una sola vez desde los vendors de Gastos y los RNC del 606 sin reescribir históricos (los documentos guardan su snapshot de texto/RNC); y el **`company_fiscal_profile`** (una fila) es la fuente única del RNC/régimen de la propia empresa, que Impuestos lee con dual-read (`f606_tax_id` como fallback durante la transición) y Gastos resuelve contra contactos `proveedor` enlazando `contact_id` (FK real, exigiendo rol proveedor) sin cambiar su texto exportable. Contactos es además un **módulo principal propio** (`modules/contactos/`, navegable en el Home al mismo nivel que el resto de módulos), no una sección de Cuenta: el perfil fiscal de la propia empresa permanece en Cuenta/Configuración. Los documentos RNC/cédula se validan por dígito verificador (mod-11/Luhn) solo al capturar (los históricos sembrados no se revalidan), los listados de contactos paginan de verdad (`limit`/`offset`/`total`), y la exportación 606 tiene fixtures golden byte-a-byte en CI.
- **Registro local de módulos**: `installed_modules` (activado por defecto al descubrirse, flag por tenant) y `schema_versions` (scope `core` + scope por módulo).
- **Datos de módulos**: tablas con prefijo inequívoco por módulo (§7).
- **Catálogo central de productos (Etapa 4, core v7)**: `product_categories` → `products` → `product_variants` → `product_prices` ← `price_lists`, más `units_of_measure` (factor decimal exacto como texto) y `product_images` (imagen principal + galería; archivos por tenant en `uploads/<company_id>/products/`). Vive en la BD del tenant (no por sucursal/almacén), sin saldos ni movimientos de inventario; API del núcleo `/api/products/*` (lectura para miembros, mutaciones solo admin, paginación real, vigencias semiabiertas sin solapes bajo transacción inmediata, conversiones racionales exactas, imágenes validadas decodificando el contenido con Pillow —límites 12 000 px/lado y 40 MP— con borrado íntegro y limpieza de huérfanos, servidas autenticadas) y módulo principal `modules/productos/` (icono propio). Contrato en `docs/PRODUCTS.md`.
- **Inventario centralizado por almacén y ubicación (Etapa 5, core v9, fusionado a `development` en `029f95a`)**: `stock_movements` (fuente de verdad inmutable con triggers SQLite contra UPDATE/DELETE, `location_id` y `lot_code`/`serial_code` preparadas) → `stock_balances` (proyección por **variante × almacén × ubicación**, PK incluye `location_id`; agregado del almacén = suma exacta de ubicaciones), `stock_reservations` (ubicación opcional), `stock_transfers` + `stock_transfer_lines` (cabecera `draft`/`confirmed`/`cancelled` con varias líneas y ubicaciones origen/destino; confirmación atómica con rollback total; corrección por transferencia inversa) y `stock_counts` + `stock_count_lines` (evidencia temporal de saldo/rowid de referencia; cierre rechazado con `count_stale` si hay movimientos posteriores; reconciliación explícita). Cantidades decimales exactas en texto con signo (sin `float`), función única transaccional aplica movimientos; política por tenant `allow_negative_inventory` en `settings` (false por defecto; activa solo admin auditada) permite o bloquea saldos negativos, pero ninguna operación física puede reducir existencia por debajo de reservas activas del bucket (`409 insufficient_available`), salvo consumir la propia reserva en la misma transacción; ajustes con motivo; concurrencia con `BEGIN IMMEDIATE`; control operativo por almacén de la Etapa 2 (admin todo; miembro solo asignados, filtrado también en listados y buscador); API `/api/inventory/*`, auditoría durable `inventory.*`, verificación/reconstrucción admin por ubicación y módulo principal `modules/inventario/` (icono propio, cards compactas del UIKit, filtros/consolidado por ubicación, transferencias con líneas, configuración admin, sin tablas propias). Contrato en `docs/INVENTORY.md`.
- **Ventas / Facturación / Finanzas / Contabilidad (core v11 sobre Etapa 6 v10, rama `foundation/sales-billing-domain`, pendiente de auditoría/aprobación)**: se conservan `sales_quotes`/`sales_quote_lines`, `sales_orders`/`sales_order_lines`, `sales_order_reservations`, `sales_dispatches`/`sales_dispatch_lines`, `sales_invoices`/`sales_invoice_lines`, `sales_credit_notes`/`sales_credit_note_lines`, `sales_returns`/`sales_return_lines`, `sales_payments`/`sales_payment_allocations`, `fiscal_document_sequences` y `payment_methods`/`financial_transactions`, ampliados con `finance_accounts`, `sales_permission_grants`, estados documental/fiscal/financiero independientes, snapshot histórico `erp.invoice.representation.v1`, vínculo factura-entrega, descuentos de línea/global autorizados y preferencias `user_prefs` (`ui.*`). La UI se separa en cuatro módulos independientes: `modules/ventas/` (comercial), `modules/facturacion/` (facturas, plantillas, representación congelada, PDF/impresión/correo/WhatsApp local, notas y documentos fiscales), `modules/finanzas/` (cobros, aplicaciones, anticipos, cartera, caja/bancos, movimientos y reversiones) y `modules/contabilidad/` (shell con puntos de integración, contabilidad avanzada fuera de alcance). Reutiliza Contactos/Productos/Inventario; dinero en centavos, cantidades exactas en texto, emitidos inmutables, numeración comercial separada de la fiscal, descuentos con permisos granulares, cobros 1:1 con transacción financiera y cuentas, sin sobrepago, aislamiento tenant y auditoría `sales.*`. API `/api/sales/*` y `/api/prefs`. Sin DGII/firma/e-CF real ni contabilidad avanzada/conciliación. Contrato en `docs/SALES.md`.
- **Datos de trabajo del núcleo en el tenant**: conversaciones/pendientes IA, logo de empresa en `uploads/<tenant>/`.

### 5.1 Modelo organizacional (implementado en la Etapa 2, core v3)

Jerarquía obligatoria para el dominio operativo — **sin crear una segunda entidad Company dentro del tenant**: la empresa del Core es la raíz y el archivo del tenant es su base operativa.

```mermaid
erDiagram
    COMPANY ||--|| TENANT_DB : "1 archivo SQLite"
    COMPANY ||--o{ BRANCH : "tiene"
    BRANCH ||--o{ WAREHOUSE : "contiene"
    WAREHOUSE ||--o{ WAREHOUSE_LOCATION : "contiene"
    USER ||--o{ USER_BRANCH_ACCESS : "acceso opcional"
    USER ||--o{ USER_WAREHOUSE_ACCESS : "acceso opcional"
    BRANCH ||--o{ USER_BRANCH_ACCESS : "limita"
    WAREHOUSE ||--o{ USER_WAREHOUSE_ACCESS : "limita"
```

Reglas:

- Una empresa puede tener múltiples sucursales; una sucursal, múltiples almacenes; un almacén pertenece a una sola sucursal. `WarehouseLocation` (ubicación dentro del almacén) completa la jerarquía.
- Toda fila operativa pertenece al tenant por aislamiento físico (§2); las relaciones entre entidades del tenant usan el `company_id` central solo como referencia lógica cuando se expone fuera (p. ej. auditoría), nunca como columna duplicativa en cada tabla de módulo.
- Una empresa puede operar con una sucursal y un almacén (caso por defecto semilla); la multiplicidad no se exige a ningún cliente.
- **No todos los usuarios tienen acceso a todo**: `user_branch_access` / `user_warehouse_access` acotan qué sucursales/almacenes puede operar cada usuario. Sin fila de acceso = sin acceso a esa sucursal/almacén (salvo admin/super del tenant, según se defina en las reglas de autorización); la comprobación es **siempre en backend**. Esas tablas viven en la BD del tenant pero referencian usuarios del Core central: SQLite no puede declarar FKs entre archivos, así que la integridad es **de aplicación** (validar membresía activa al escribir y al autorizar — la fila residual deniega siempre sin membresía activa — y podar las filas obsoletas de forma idempotente y auditable) — detalle en `CORE_DOMAIN_MODEL.md` §2.
- **Perfil fiscal propio separado de contactos**: la identidad fiscal de la propia empresa (razón legal, RNC, régimen) es un `CompanyFiscalProfile` único del tenant, distinto de los `ContactTaxProfile` de clientes/proveedores externos (`CORE_DOMAIN_MODEL.md` §2.1).
- El inventario (implementado en la Etapa 5, core v9) se controla por producto/variante, almacén y ubicación; los almacenes sin acceso no son visibles ni operables, ni siquiera en listados.

Las tablas `branches`, `warehouses`, `warehouse_locations`, `user_branch_access` y `user_warehouse_access` **ya existen** (migración core v3 de la Etapa 2, fusionada a `development` en `a2e79cb`): siembra idempotente de Casa Matriz/CM y Almacén principal/AP, helpers operativos que rechazan inactivos y su cadena, y API administrativa `/api/org/*` con auditoría durable. El dominio **Inventario (Etapa 5, core v9)** ya aplica este alcance por almacén y ubicación en todos sus listados y mutaciones; los módulos legados (Gastos, Nómina, Impuestos, Contactos y el catálogo Productos) siguen operando por tenant completo: su integración por sede es una etapa explícita posterior.

## 6. Módulos: descubrimiento y ciclo de vida

- **Descubrimiento**: al arrancar, el núcleo escanea `modules/*` (ignora `_`/`·`), exige `module.json` con `id` igual al nombre de carpeta y entrada/`app_dir` válidos, y carga `module.py` con `importlib`. Un módulo inválido se omite (con error visible en el listado de administración) sin tumbar el sistema.
- **Activación estilo WordPress**: estar en disco ≠ estar activo. Cada tenant guarda su flag en `installed_modules`; desactivar un módulo (Cuenta → Módulos instalados) hace que su página y su API respondan 404 y desaparezca del Home, **conservando carpeta y datos**. Reactivar restaura el acceso sin tocar datos.
- **Ausencia total** (carpeta borrada): el módulo no aparece en ningún lado (ni registro, ni rutas, ni herramientas IA). Pueden quedar filas huérfanas en `installed_modules`/`schema_versions` y tablas del tenant: inertes si el módulo vuelve (se reconecta con su versión registrada), pero una purga completa es un procedimiento explícito y aparte (copia de seguridad previa incluida).
- **Contrato**: `register(ctx) -> {init_db, schema_version, migrations?, routes, dashboard?, search?, tools?}`. Las rutas reciben `h` (handler del núcleo: `db()` del tenant en sesión, `require_auth/admin`, `setting`, `audit`, `json/body/send_bytes`…). Detalle completo en `modules/_template/module.py` y en `docs/AGENT_DEVELOPMENT_RULES.md`.
- **Alcance del SPA**: el shell del core monta cada módulo como vista cacheada; los scripts de módulo se ejecutan como módulos ES aislados una sola vez, el CSS propio se activa/desactiva por vista, y el chat/toast/diálogos viven en un host único fuera de las vistas (persisten entre navegaciones).

## 7. Módulos actuales: propiedad y relaciones (estado real)

| Módulo | Propietario funcional | Tablas (prefijo) | Permisos hoy | Esquema |
|---|---|---|---|---|
| **Gastos** | Gastos reembolsables: gasto → reporte → envío → pago | `exp_reports`, `exp_expenses`, `exp_photos`, `exp_payments` | `require_admin` en pagos/estado/borrados/exports sensibles; captura ordinaria `require_auth` (Etapa 1 PR A) | v1, sin `migrations` |
| **Nómina** | Empleados, contratos, quincenas/pagos especiales, vacaciones | `pay_employees`, `pay_contracts`, `pay_special_payments`, `pay_periods`, `pay_entries`, `pay_deductions`, `pay_holidays`, `pay_vacations`, `pay_vacation_payouts` | `require_admin` en empleados/contratos/tasas/corridas/pagos especiales/deducciones/payouts/exports bancarios; captura operativa (horas, vacaciones) `require_auth` (Etapa 1 PR A) | v1, sin `migrations` (ALTERs legados en `init_db`) |
| **Impuestos (606)** | Compras DGII: reportes por periodo y facturas e-CF con datos 606 | `f606_reports`, `f606_invoices` | `require_admin` en ajustes, cambio de periodo, imports, export, bulk-edit y borrados/backup; captura ordinaria `require_auth` | v3 con migraciones formales (patrón a seguir) |
| **Contactos** | Contactos compartidos y perfil fiscal de terceros (módulo principal) | `contacts`, `contact_roles`, `contact_addresses`, `contact_persons`, `contact_tax_profiles` (+ `company_fiscal_profile` de Cuenta) | Lectura miembro; edición de contactos miembro; desactivar y perfil fiscal solo admin | core v4/v5 (sin módulo propio de esquema) |
| **Productos** | Catálogo central de productos/servicios (módulo principal) | `products`, `product_variants`, `product_categories`, `units_of_measure`, `price_lists`, `product_prices`, `product_images` (+ archivos en `uploads/<company_id>/products/`) | Lectura miembro; todas las mutaciones (incluidas imágenes) solo admin (auditadas) | core v7 (Etapa 4) |
| **Inventario** | Existencias por almacén/ubicación, movimientos, transferencias multi-línea, reservas y conteos (módulo principal) | `stock_movements`, `stock_balances`, `stock_reservations`, `stock_transfers`, `stock_transfer_lines`, `stock_counts`, `stock_count_lines` (+ setting del tenant `allow_negative_inventory`) | Lectura y operación según acceso operativo por almacén: admin/super todo; miembro solo sucursal+almacén asignados (membresía activa revalidada); configuración negativa y rebuild solo admin; mutaciones auditadas | core v9 (Etapa 5 + auditoría, fusionada a `development` en `029f95a`) |
| **Ventas** | Cotizaciones, pedidos, seguimiento, despachos y devoluciones comerciales (módulo principal) | `sales_quotes`/`lines`, `sales_orders`/`lines`/`reservations`, `sales_dispatches`/`lines`, `sales_returns`/`lines` | Permisos granulares por ruta (`sales.quotes.*`, `sales.orders.*`, `sales.deliveries.manage`, `sales.returns.*`), alcance por sucursal/almacén; overrides auditados | core v11 (sobre v10) |
| **Facturación** | Facturas, por facturar, notas de crédito, documentos fiscales, plantillas y representación histórica (módulo principal) | `sales_invoices`/`lines`, `sales_credit_notes`/`lines`, `fiscal_document_sequences` (`sales_invoices.representation_snapshot`) | Permisos granulares (`sales.invoices.*`, descuentos, descarga, estado fiscal, notas, secuencias, configuración); historial congelado; sin DGII/firma real | core v11 (sobre v10) |
| **Finanzas** | Cobros, aplicaciones, anticipos, cartera, caja/bancos, movimientos, reversiones y cuentas por pagar pendientes (módulo principal) | `sales_payments`, `sales_payment_allocations`, `finance_accounts`, `payment_methods`, `financial_transactions` | Permisos granulares (`sales.finance.*`, `sales.payments.*`); sin sobrepago; anulaciones auditadas; cartera/estado financiero derivados | core v11 (sobre v10) |
| **Contabilidad** | Shell informativo y puntos de integración contable (módulo principal) | Sin tablas propias ni asientos; consume eventos futuros por reglas de integración | Sin rutas de escritura; contabilidad avanzada/conciliación fuera de alcance | core v11 (sobre v10) |

- **Sin dependencias entre módulos**: ni FKs cruzados ni llamadas API entre sí. El pegamento es el núcleo: misma BD tenant, `settings`, sesión, logo, auditoría y registro en dashboard/buscador/IA.
- **Copias conocidas a converger** (detalle en el modelo de dominio): proveedor como texto libre en Gastos (`vendor`) y como RNC emisor en Impuestos; empleado solo en Nómina; identidad fiscal de la empresa partida entre `companies`, `settings.company` y `f606_tax_id`.

## 8. Migraciones y versionado (real y reglas)

- **Tenant**: cada módulo declara `schema_version` y `migrations {n: fn}`; el núcleo aplica, por tenant y en orden, los pasos `v > versión registrada` en `schema_versions(scope=<módulo>)`, con commit por paso. `init_db` corresponde al paso 1. Si un paso falla: rollback del paso, error visible y el tenant no se marca listo (se reintenta en la siguiente petición). Implicación: **un cambio de esquema sin subir versión ni migración numerada nunca llega a tenants existentes**.
- **Central**: sin versionado formal equivalente; `CREATE TABLE IF NOT EXISTS` + ALTERs de compatibilidad idempotentes al arrancar. Deuda a cerrar con una política explícita (ver auditoría A2).
- **Reglas obligatorias** (detalle en `AGENT_DEVELOPMENT_RULES.md`): migraciones siempre numeradas e incrementales, transaccionales donde SQLite lo permita, idempotentes cuando aplique, con copia previa para migraciones sensibles y pruebas desde BD vacía y desde la versión anterior en CI.
- **Dinero**: enteros en **unidades menores** (`*_cents INTEGER`) en todas las tablas; la conversión recibe decimal vía `Decimal` con redondeo half-up en la frontera (patrón Impuestos) y los floats quedan solo para presentación (`cents/100`) o magnitudes no monetarias (horas/días). `float` está prohibido como almacenamiento de importes. **Cantidades de inventario**: decimales exactos en `TEXT` canónico con signo, operados con `Decimal` (sin float de cálculo), en movimientos y saldos.

## 9. Seguridad y autorización (real hoy)

- **Autenticación**: correo + contraseña (PBKDF2-HMAC-SHA256, 600k iteraciones, rehash al login si la iteración guardada es menor); mínimo 8 caracteres. Sin MFA ni recuperación por token todavía (propuestos, no implementados).
- **CSRF**: toda mutación exige al menos una señal infalsificable sin redirección cross-site: `Origin` coincidente con `Host`, o `Sec-Fetch-Site: same-origin/none`, o header propio `X-ERP-Request: 1` (que envía el kit). Si el `Origin` no coincide (proxy TLS), la decisión cae a las otras dos señales, nunca a "permitir".
- **Autorización**: membresía activa por empresa (fuente autoritativa de rol) + `is_super` de plataforma. El plan limita usuarios por empresa; la suscripción bloquea en fail-closed con gracia readonly. **Autorización fina por rol/acción**: aplicada en backend desde la Etapa 1 PR A (`require_admin` en las operaciones sensibles de Gastos, Nómina e Impuestos y gate central de tools IA; auditoría A1 corregida, ver `TECHNICAL_AUDIT.md`). La autorización por sucursal/almacén quedó implementada en la Etapa 2 (helpers operativos del núcleo, §5.1) y ya se aplica en el dominio Inventario (Etapa 5, core v9) a listados, detalles y todas sus mutaciones; queda pendiente la integración de los módulos legados. La auditoría de operaciones sensibles se aplicó en PR C con entrega durable vía outbox del tenant hacia la central (limitación residual: una caída entre el commit de negocio y `audit()` puede perder el evento; ver auditoría M6). La autorización por sucursal/almacén del modelo objetivo (§5.1) se comprobará siempre en backend; ocultar UI no es autorización. En Ventas/Facturación/Finanzas se añade autorización granular por permiso (`SALES_PERMISSION_CATALOG`, overrides por usuario en `sales_permission_grants`, defaults compatibles para `member`, bypass admin/super) centralizada en `route_permission(method, path)`.
- **Adjuntos**: fotos de Gastos con sniff por magic-bytes (JPEG/PNG/WebP/GIF/PDF, máx. 8MB, 6 por gasto), servidas solo si constan en la BD del tenant que las pide; logo de empresa en `uploads/<tenant>/`; imágenes de Productos (JPG/PNG/WebP decodificadas realmente con Pillow, máx. 12 000 px/lado y 40 MP, 4 MB, 10 por producto, sin SVG; borrado íntegro con rollback/restauración y limpieza de huérfanos por tenant) en `uploads/<tenant>/products/`, servidas por endpoint autenticado y aislado por tenant. Los exports se generan en memoria y no se persisten.
- **Documentos fiscales**: el 606 exporta el TXT oficial byte-compatible con la app original (suite dorada en CI); la inmutabilidad de documentos fiscales emitidos, la representación histórica congelada y su corrección vía notas de crédito/anulación auditada quedaron implementadas en la Etapa 6/core v11 (`docs/SALES.md`; sin integración DGII/firma/e-CF).

## 10. Integración entre módulos y evolución

Los módulos legados (Gastos/Nómina/Impuestos) **no se integran entre sí**: comparten tenant, settings, sesión y registro de herramientas/buscador/dashboard. La Etapa 6 (Ventas, rama `foundation/sales-billing-domain`) ya integra en el núcleo Contactos, Productos, Inventario y la capa financiera mínima mediante servicios públicos sin duplicar entidades; la evolución core v11 separa Ventas, Facturación, Finanzas y Contabilidad conservando esas fuentes únicas (ver `docs/SALES.md`). La evolución aprobada en esta fase documental es converger sobre un **dominio central dentro del tenant** (sucursales/almacenes, contactos, productos, inventario, ventas, compras, facturación, finanzas — ver `CORE_DOMAIN_MODEL.md`), con las reglas:

- Una sola entidad por concepto compartido (contacto ≠ tablas separadas de cliente/proveedor; empleado deja de ser privado de Nómina).
- Los módulos existentes conservan sus tablas actuales dueñas (Gastos/Nómina/Impuestos no se reescriben); las integraciones futuras referencian las entidades centrales por FK al agregarlas, sin duplicarlas.
- **Inventario como fuente de verdad por movimientos**: el historial (`StockMovement`) manda; los saldos son proyección; transferencias atómicas; reservas ≠ salidas físicas; ajustes con motivo/usuario/auditoría. **Implementado en la Etapa 5 (core v9, `docs/INVENTORY.md`)**, con proyección reconstruible por ubicación, transferencias multi-línea atómicas, reservas por ubicación, integridad temporal de conteos y política negativa por tenant.
- Un pedido comercial no es una factura fiscal (§ facturación en el modelo de dominio), y la numeración fiscal respeta las reglas DGII aplicables (sin asumir secuencia independiente por sucursal).

## 11. Operación

- **Despliegue**: un servicio Docker (`docker-compose.yml`), sin estado fuera del volumen montado (BDs + `uploads/`). El servidor no hace backups por sí solo: existe `scripts/backup.py` (copia consistente de central + tenants + uploads, manifiesto sha256, cifrado opcional con passphrase, rotación) que debe programarse externamente (cron); restaurar exige detener el servicio.
- **Calidad**: CI en GitHub Actions con suites Python (`smoke`, `rbac_matrix`, `schema_migrations`, `core_contracts`, `backup_restore`, `organization`, `contacts`, `design_system`, `products`, `inventory`, `impuestos606`, `tenant_isolation`, `vacation_fifo`) + job de navegador (`ui_kit_browser`, `contacts_browser`, `products_browser`, `inventory_browser`) + sintaxis Python/JS. Las suites corren sobre copias temporales del árbol, nunca sobre las BDs vivas.
- **Observabilidad actual**: health endpoint, auditoría central (best-effort) y eventos de landing sin retención — crecerán sin purga hasta que se defina una política (auditoría M8).

## 12. Decisiones cerradas y abiertas

**Cerradas**

1. SQLite vigente: central compartida + una BD por tenant; **PostgreSQL no es el destino inmediato** (re-evaluar solo con evidencia de contención/escala medida).
2. Monolito modular Python+JS vanilla; sin microservicios ni Redis sin necesidad demostrada.
3. Company vive en el Core; el tenant no crea una segunda Company. Jerarquía `Company → Branch → Warehouse → WarehouseLocation` (§5.1) como modelo vigente e implementado (Etapa 2).
4. Suscripción fail-closed con gracia readonly; instalación ≠ activación (toggle sin borrar datos).
5. Dinero en enteros de unidades menores; historial de movimientos como fuente de verdad del inventario, implementado en la Etapa 5 (core v9).
6. Comercio electrónico como segunda etapa; **sin marketplace en esta fase**.
7. **Identidad fiscal de la empresa con dueño único**: el `CompanyFiscalProfile` del tenant (separado de los contactos externos) absorbe el RNC y el nombre legal hoy repartidos entre `companies`, `settings.company` y `f606_tax_id` (modelo de dominio §2.1; adopción en la Etapa 3 del plan, sin reescribir históricos).
8. **Adopción del dominio central por etapas** (fundación → contactos → catálogo → inventario → compras/ventas/finanzas) sin reescribir los módulos actuales; las referencias a usuarios del Core desde la BD del tenant se validan en aplicación (sin FKs entre archivos) y se comprueba acceso por sucursal/almacén siempre en backend. Fundación, contactos, catálogo y (en rama) inventario ya implementados; compras/ventas/finanzas pendientes.

**Abiertas** (decisiones o políticas aún no fijadas; su implementación va por etapas del plan)

1. Moneda del tenant con fuente única (hoy conviven `settings.currency` libre y `plans.currency`).
2. Alcance exacto de permisos finos por rol/acción dentro de cada módulo (Etapa 1 PR A ya aplica `require_admin` en las operaciones sensibles de Gastos/Nómina/Impuestos y las tools administrativas declaran `admin:true`) y su extensión por sucursal/almacén cuando exista el contexto (Etapa 2).
3. Política de retención para `events`/`audit_events` y programación de backups (la herramienta existe; falta la política operativa).
4. Forma exacta de convergencia del empleado de Nómina a contacto rol empleado (Etapa 3 decide migración vs. referencia).
