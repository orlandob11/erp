# Plan de migración y evolución

- **Estado:** vigente. Reemplaza al plan anterior (que proponía PostgreSQL/FastAPI por fases): la arquitectura vigente es **SQLite central + SQLite por tenant en monolito modular** (`ARCHITECTURE.md` §2). Este plan ordena la evolución: sobre `development` están fusionadas las Etapas 1–5 (la Etapa 5, core v9, con correcciones de auditoría, se fusionó en `029f95a`); la Etapa 6 (Ventas y facturación, core v10) está implementada en la rama `foundation/sales-billing-domain` pendiente de revisión/fusión; `main` @ `8934084` sigue siendo la versión entregable vigente hasta la primera promoción etiquetada.
- **Documentación del modelo:** fusionada a `main` (`505f887`, rama `docs/core-domain-model`). El trabajo futuro va en ramas por etapa desde `development` (modelo de ramas en `AGENT_DEVELOPMENT_RULES.md` §1: `main` es la versión entregable, `development` la construcción).
- **Puerta de aprobación (superada):** el modelo de dominio ya fue revisado y aprobado; por eso Productos/Inventario pueden planificarse — pero solo en su orden de etapas (§7 Etapa 4, §8 Etapa 5), sin saltarse la fundación organizacional (Etapa 2) ni Contactos (Etapa 3).

## 1. Reglas que rigen todas las etapas

1. Sin reescrituras: cada etapa es aditiva e incremental sobre el monolito actual; los módulos existentes no se reconstruyen.
2. Migraciones numeradas por módulo (`schema_version` + `migrations`), transaccionales, compatibles con instalaciones existentes y **probadas desde BD vacía y desde la versión anterior** en CI.
3. Nada destructivo en la misma etapa que introduce el reemplazo: primero dualidad/compatibilidad, después (etapa posterior, con evidencia) limpieza.
4. Sin secretos ni datos personales en logs; operaciones sensibles auditadas.
5. PostgreSQL/Redis/microservicios: **descartados hasta nueva evidencia** (§10). Este plan no los contiene como pasos.

## 2. Dónde estamos (línea base verificada)

Hecho y en producción: monolito modular con descubrimiento dinámico; multitenancy por BD de tenant con aislamiento físico; membresías con identidad global por correo y cambio de empresa; suscripción fail-closed con gracia readonly; CSRF por señales, sesiones hasheadas, throttle de login; SPA shell con vistas cacheadas; 606 con migraciones formales (v3) y exportación byte-compatible; cola offline y colaboración en vivo del 606; CI con 9 suites en verde. La Etapa 1 completa (A autorización, B migraciones, C contratos del núcleo con outbox de auditoría, D backups/restauración/retención) y la Etapa 2 (fundación organizacional) están fusionadas en `development`; `main` no ha recibido ninguna todavía.

Deuda priorizada al auditar (detalle y evidencia en `TECHNICAL_AUDIT.md`; cerrada en su mayoría por la Etapa 1 en `development` — residuales abiertos: moneda única M3, ventana commit→`audit()` de M6 y versionado formal de la central como decisión futura): autorización binaria en Gastos/Nómina (A1), versionado desigual (A2), sesiones SSE solo en memoria (A3), contención SQLite sin medir (A4), backups manuales (A5), identidad fiscal partida en tres sitios y `settings` sin namespace (M2/M3), duplicación de utilidades y `_common` muerto (M4/M5), auditoría parcial (M6), tablas legadas `f606_*` huérfanas en la central (M7).

La foto por fases del plan anterior queda así: sus Fases 0–3 están **sustancialmente ejecutadas** en otra forma (la que describe `ARCHITECTURE.md`); sus Fases 4–7 (PostgreSQL/Alembic, migración de módulos a nuevo stack, TypeScript/Vite) **se descartan** por la decisión vigente de persistencia.

## 3. Etapa 0 — Documentación y contrato (completada)

**Alcance (ejecutado en la rama `docs/core-domain-model`, fusionada a `main` en `505f887`):** auditoría técnica, arquitectura vigente, modelo de dominio, este plan, reglas para agentes y README alineado. Sin cambios de código ni de BDs.

**Criterio de salida:** documentos revisados y fusionados a `main`; ninguna funcionalidad nueva iniciada.

## 4. Etapa 1 — Endurecimiento sin dominio nuevo

Objetivo: cerrar las brechas A1/A2/M2/M5/M6/M7 antes de crecer el modelo. **Flujo:** cada PR (A–D) nace desde `development` y fusiona en `development` tras revisión; nada de esta etapa toca `main` directamente: llegará a los clientes solo en la promoción validada y etiquetada de `development`.

1. **Autorización por rol/acción en módulos existentes:** `require_admin` (o permisos por acción nuevos) en tasas de Nómina, marcado de pagos, borrados y exportaciones con datos sensibles; tools IA destructivas de Nómina/Gastos con flag `admin` donde corresponda. Pruebas de permisos 401/403 en CI por rol.
2. **Versionado de esquema parejo:** Gastos y Nómina suben a migraciones numeradas (mover los ALTERs legados de Nómina a pasos explícitos); política escrita para la central. Pruebas: instalar desde BD vacía y actualizar desde la versión anterior a la nueva, en tenants de prueba.
3. **Settings con dueño y namespace:** claves de Nómina pasan a `nomina_*`; las del core (`currency`, `company`) exigen admin para escribirse; fuente única de identidad fiscal de la empresa (el `f606_tax_id` se absorbe al `CompanyFiscalProfile` del tenant en la Etapa 3 — entidad propia, no un contacto —, con lectura de compatibilidad mientras tanto).
4. **`_common` decidido:** o se adopta cableándolo de verdad (sys.path del cargador + semántica alineada) para utilidades compartidas, o se elimina. Nada de código muerto referenciando módulos inexistentes.
5. **Plantilla `_template` actualizada** al contrato real completo (migraciones, tools, search, icono) para que todo módulo nuevo nazca bien.
6. **Auditoría completa en operaciones sensibles** (CRUD de empleados/contratos, gastos, tasas): las acciones hoy sin auditar quedan registradas.
7. **Operación mínima:** backup programado (cron) del script existente con alerta por fallo; política de retención para `events`/`audit_events`; limpieza de las tablas `f606_*` huérfanas de la central **tras verificar** que ningún código las lee/escribe (hoy eso ya es así).

**Riesgos:** cambios de permisos rompen flujos si se aplican sin pruebas por rol; mitigación: desplegar primero en modo "registrar intentado" no — mejor: pruebas de regresión por rol en CI y comunicación por tenant afectado en el changelog interno.
**Compatibilidad:** sin cambios de esquema destructivos; los permisos nuevos pueden denegar acciones antes permitidas a miembros (registrar en notas de despliegue).

**Criterio de salida:** suites existentes + nuevas de permisos/migraciones en verde; ningún tenant con esquema a medio aplicar tras reinicio.

**Avance:** PR A (autorización) implementado en `hardening/rbac-modules` — matriz `tests/rbac_matrix.py` verificada de forma exhaustiva: inventario automático de las 103 rutas (53 member + 50 admin + 0 super) comparado con `ROUTES` en cada corrida (ruta nueva sin clasificar = CI en rojo) y guardia real cruzada por handler; HTTP 401/403/admin sobre las 50 sensibles y member-permitido sobre las 53 ordinarias; inventario de las 22 tools IA con el gate central `_exec_tool` probado por herramienta administrativa; aislamiento entre empresas incluido; fusionado a `development` (merge `c22c9b3`; modelo de ramas `development`→`main` en `AGENT_DEVELOPMENT_RULES.md` §1).

**Avance PR B:** versionado parejo implementado en `hardening/schema-migrations` — Nómina `schema_version: 2` con `migrate_v2` (formaliza `period_id` y la reconstrucción de `pay_periods` con `tipo`, idempotente y reanudable), Gastos `schema_version: 2` con `migrations {2}`; los ALTERs legados salen de `init_db`. Política de la central escrita en `AGENT_DEVELOPMENT_RULES.md` §4 (aditiva e idempotente; versionado formal central = decisión futura). Pruebas en `tests/schema_migrations.py` (fresco, re-arranque, upgrade desde v1 con datos, rebuild interrumpido, boot HTTP) y en CI; fusionado a `development` (merge `ff563d6`).

**Avance PR C:** contratos del núcleo implementados en `hardening/core-contracts` — settings con namespace (`nomina_*` con fallback de lectura legado que se retira en la primera escritura admin; `currency`/`company` del core solo-admin al escribir), auditoría en las mutaciones de negocio de los tres módulos y en las ejecuciones de tools IA (`tool.execute`) con entrega durable vía outbox del tenant (`audit_outbox` core v2, reintentos con `attempts`/`last_error`; la caída entre el commit de negocio y `audit()` sigue pudiendo perder el evento — limitación residual de M6, no se declara cerrado), `_common` eliminado, `_template` al contrato real completo con icono, y limpieza de las `f606_*` huérfanas de la central al arrancar (tras `migrate_legacy_tenant`). Pruebas en `tests/core_contracts.py` y en CI. Del item 7 quedaban para el PR D el backup programado con alerta y la retención de `events`/`audit_events`; fusionado a `development` (merge `6a2dbb8`).

**Avance PR D:** seguridad de backups, restauración y retención implementada en `hardening/backup-restore` — formato v2 AES-256-GCM autenticado (cabecera como AAD; `cryptography==45.0.7` fijada en requirements/Dockerfile/CI), CBC legacy solo-lectura con confirmación explícita, restauración con staging verificado (manifiesto + SQLite), pre-backup y rollback, HMAC 606 fail-closed (sin secreto no hay export firmado; legacy sin firma exige confirmación), `scheduled` con lock/alertas/rotación y retención `events` 90d / `audit_events` 365d por lotes sin tocar `audit_outbox`. Pruebas en `tests/backup_restore.py` (49 checks) y en CI. Con esto la Etapa 1 queda completa en A–D; limitación residual abierta: la caída entre el commit de negocio y `audit()` (M6 parcial) y el versionado formal de la central (decisión futura si un cambio deja de ser aditivo). Fusionada a `development` (merge `0ad40aa`).

## 5. Etapa 2 — Fundación organizacional (sucursales y almacenes)

**Avance:** implementada en `foundation/organization-domain` — migración formal del Core del tenant v2→v3 (en transacción controlada por el núcleo, reintentable, con defaults idempotentes «Casa Matriz»/«Almacén principal»), tablas `branches`/`warehouses`/`warehouse_locations`/`user_branch_access`/`user_warehouse_access`, helpers centrales `require_branch_access`/`require_warehouse_access`/`require_location_access` definidos como controles de acceso **operativo** (rechazan sucursal/almacén/ubicación inactivos y su cadena de pertenencia, también para administradores — estos conservan la gestión de inactivos por las rutas administrativas), API del Core `/api/org/*` con listados filtrados por permisos, booleanos estrictos JSON (`active`/`is_default` solo true/false, otro tipo 400) y auditoría durable `org.*`, poda auditable de asignaciones sin membresía activa, y administración desde Cuenta → Organización. Los módulos existentes (Gastos, Nómina, Impuestos) **no** se integran retroactivamente: siguen con alcance de tenant completo; su integración por módulo es una etapa explícita posterior. Pruebas en `tests/organization.py` y en CI; **completada y fusionada a `development`** (merge `a2e79cb`).

**Alcance:** tablas `branches`, `warehouses`, `warehouse_locations`, `user_branch_access`, `user_warehouse_access` (migración aditiva por tenant, numerada).

- Siembra: una sucursal y un almacén por defecto por tenant existente; las tablas operativas actuales **no** reciben FK retroactivas en esta etapa.
- Acceso (implementado): **no** se siembran filas de acceso; administradores/super operan todo por rol y cada miembro requiere asignación explícita (sin fila = sin acceso a las APIs de organización, verificado en backend). Como los módulos existentes no se integran aún, no hay lockout funcional: conservan su alcance de tenant completo.
- UI mínima: administración de sucursales/almacenes en Cuenta (solo admin) y selector de contexto donde aplique.

**Dependencias:** Etapa 1 (autorización) — sin ella, el control por sucursal sería cosmético.
**Riesgos (resueltos en la implementación):** el lockout masivo no aplica porque la etapa no restringe los módulos existentes; la siembra va en la misma transacción del paso v3 y se probó sobre tenant clonado con datos en CI.
**Criterio de salida:** tenant actualizado conserva acceso a todo lo suyo; usuario sin acceso a una sucursal no la ve ni la opera vía API (prueba negativa en CI).

## 6. Etapa 3 — Contactos y perfil fiscal único

**Alcance:** `contacts`, `contact_roles`, `contact_addresses`, `contact_persons`, `contact_tax_profiles`.

- Siembra de contactos desde valores distintos existentes (vendedores de Gastos, emisores/compradores del 606) **sin reescribir históricos**: los documentos viejos conservan su texto/snapshot.
- La empresa estrena su `CompanyFiscalProfile` (RNC, régimen; separado de los contactos externos, §2.1 del modelo); Impuestos pasa a leerlo de ahí con fallback a `f606_tax_id` durante una versión (dual-read documentado), y Gastos resuelve vendedores contra contactos cuando el usuario los seleccione (autocompletado actual se mantiene).
- Empleados de Nómina: se documenta la convergencia (contacto rol empleado) pero **no se migran** en esta etapa salvo que el módulo lo adopte explícitamente.

**Avance:** implementada en `foundation/contacts-domain` — migración core v3→v4 (transacción del núcleo, reintentable, con rollback probado) con `contacts`/`contact_roles`/`contact_addresses`/`contact_persons`/`contact_tax_profiles` y `company_fiscal_profile` (una fila), siembra idempotente desde vendors de Gastos y RNC de emisores/compradores del 606 (nunca el RNC propio ni reescribiendo históricos), API del Core `/api/contacts/*` + `/api/company/fiscal-profile` con auditoría durable, dual-read fiscal en Impuestos (perfil manda, `f606_tax_id` fallback una versión) y convergencia de escritura desde el settings del 606, y Gastos resolviendo proveedores contra contactos (`contact_id` + snapshot canónico; vendors unificados). Los empleados de Nómina **no** se migran (convergencia documentada, sin cambio de módulo). **Cierre tras auditoría independiente:** Contactos separado como módulo principal navegable (fuera de Cuenta; el perfil fiscal queda en Configuración), `Contact.type` (person/company), persona principal única activa (índice parcial + protección transaccional), FK real `exp_expenses.contact_id` con rol proveedor exigido en Gastos, paginación real de contactos, dirección predeterminada por tipo (índice parcial), checksums RNC/cédula al capturar, fallback fiscal estricto (perfil vacío respetado) y golden 606 byte-a-byte. Consulta de contactos por alcance de tenant completo (sin filtro por sucursal) queda como limitación documentada de esta etapa. Pruebas en `tests/contacts.py` y en CI. **Actualizada sobre `development`** (merge que incorpora el Design System): la interfaz de Contactos adopta los componentes compartidos (tokens v2, `kit.css` v14, `kit-ds.js`, paginador `ERP.paginator`, menú de opciones `ERP.menu`, edición en `ERP.modal`, sheets del kit, `ERP.setBtnLoading`, skeletons, `.empty` y banner de error), estrena icono propio (distinto del genérico de la app) y mantiene todas sus funciones. Pruebas de dominio en `tests/contacts.py` y de navegador (Playwright/Chromium, copia aislada, admin y miembro) en `tests/contacts_browser.py`, ambas en CI; **fusionada a `development`** (merge `d5f3670`).

**Criterio de salida:** un mismo proveedor existe una sola vez y es resoluble desde Gastos e Impuestos; el histórico impreso/exportado no cambia ni un byte.

## 7. Etapa 4 — Catálogo de productos (sin inventario)

**Alcance:** `products`, `product_variants`, `product_categories`, `units_of_measure`, `price_lists`, `product_prices` + administración básica (alta/edición, sin movimientos de stock).

**Dependencias:** Etapas 2–3 (contexto de empresa y contactos listos; el catálogo no depende de sucursales, pero sus precios pueden acotarse por contexto cuando exista ventas).
**Criterio de salida:** catálogo usable desde cero en un tenant nuevo y en uno actualizado; precios congelables en documentos futuros (aún sin documentos que los consuman en esta etapa).

**Avance:** implementada en `foundation/products-domain` — migración core v5→v6→v7 (transacciones del núcleo, idempotentes, rollback probado) con `product_categories`, `units_of_measure`, `price_lists`, `products`, `product_variants`, `product_prices` y `product_images`, semillas de unidades/SKU base y lista predeterminada sin tablas de inventario; API `/api/products/*` con paginación real, búsqueda (nombre/código/SKU), filtros (tipo/categoría con descendientes/estado), validaciones estrictas, control optimista `updated_at`, solapamiento de vigencias bajo `BEGIN IMMEDIATE`, permisos (lectura miembro / mutaciones admin auditadas) y aislamiento tenant; imágenes de producto (imagen principal + galería, data URL base64 con decodificación real Pillow y límites de dimensiones/píxeles, archivos por tenant en `uploads/<company_id>/products/`, endpoints autenticados, cambio de principal, eliminación íntegra con rollback/restauración ante fallos físicos/BD y recuperación de huérfanos); conversiones de unidades con aritmética racional exacta (decimal finito o fracción periódica); módulo principal Productos con icono propio y Design System (pestañas Productos/Categorías/Unidades/Listas, alta/edición en bottom sheet, FAB de alta en móvil, detalle en sheet con imagen principal/galería/variantes/precios, listado compacto del UIKit con avatar/estado/menú vertical, conversor de unidades, estados de carga/vacío/error y responsive); pruebas de dominio `tests/products.py` y navegador `tests/products_browser.py` en CI; contrato en `docs/PRODUCTS.md`. **Auditada, aprobada y fusionada a `development`** (merge `711a33f`). Lo específico de Inventario (existencias/movimientos) queda para la Etapa 5 y los documentos/impuestos para Ventas/Compras.

## 8. Etapa 5 — Inventario centralizado por almacén

**Alcance:** `stock_movements`, `stock_balances`, `stock_reservations`, `stock_counts` (+ `stock_count_lines`), `stock_transfers`.

- Entradas/salidas/ajustes solo vía movimientos; saldos como proyección transaccional; transferencias atómicas entre almacenes (con control de acceso por almacén de la Etapa 2).
- Lotes/series: columnas preparadas, exigencia solo cuando el producto/almacén los activa.
- Pruebas específicas: reconstrucción de saldos desde movimientos = saldos guardados; concurrencia de transferencias opuestas sin negativos inconsistentes; reservas no alteran existencia física.

**Avance:** implementada en `foundation/inventory-domain` — migración core v7→v8→**v9** (transacciones del núcleo, idempotentes, reanudables, rollback probado) con `stock_movements` (fuente de verdad inmutable con triggers SQLite contra UPDATE/DELETE y `lot_code`/`serial_code` preparadas), `stock_balances` (proyección transaccional por **variante × almacén × ubicación**, PK con `location_id`, bucket `''` sin ubicación), `stock_reservations` (ubicación opcional), `stock_transfers` + `stock_transfer_lines` (cabecera con **DRAFT/CONFIRMED/CANCELLED**, varias líneas y ubicaciones origen/destino, confirmación atómica de todas las patas, corrección por transferencia inversa) y `stock_counts` + `stock_count_lines` (evidencia temporal por línea: saldo/rowid de referencia, detección de movimientos posteriores con rechazo `409 count_stale` y reconciliación, ajuste final y bloqueo de doble cierre). **Correcciones de auditoría incorporadas:** existencias consultables/controladas por producto, variante, sucursal, almacén y ubicación (filtros y consolidado por almacén = suma exacta de ubicaciones; transferencias entre ubicaciones del mismo almacén atómicas; saldos reconstruidos por ubicación), integridad temporal de conteos ante entradas/salidas/transferencias concurrentes, política configurable por tenant `allow_negative_inventory` en `settings` (false por defecto; activada solo admin, auditada, sin permitir consumir reservas ajenas; toda salida/ajuste negativo/transferencia/conteo negativo valida `physical_after >= active_reserved_after` con `409 insufficient_available`) y transferencias multi-línea con rollback total por línea. Sin float, `BEGIN IMMEDIATE`, control operativo por almacén de la Etapa 2 (admin todo; miembros solo asignados, filtrado en listados/buscador y 403/404 en backend), API `/api/inventory/*` con paginación/filtros/aislamiento/auditoría durable `inventory.*`, y módulo principal `modules/inventario/` con Design System (ubicaciones y consolidado, transferencias con líneas y estados, conteo stale/reconciliación, modal de configuración admin, cards compactas, responsive). Pruebas ampliadas en `tests/inventory.py`, `tests/inventory_browser.py` y `tests/schema_migrations.py` en CI; contrato actualizado en `docs/INVENTORY.md`. **Auditada, aprobada y fusionada a `development`** (merge `029f95a`).

**Riesgos:** el mayor del plan (es el corazón transaccional nuevo). Mitigación: función única de aplicación de movimientos, tests de propiedad (property-based sobre secuencias aleatorias de movimientos) y despliegue por tenant piloto antes que general.
**Criterio de salida:** el piloto opera entradas/salidas/transferencias reales con cuadre de saldos verificado en dos cortes.

## 9. Etapas 6–8 — Compras, Ventas/Facturación, Finanzas

**Avance Etapa 6 (Ventas y facturación) — rama `foundation/sales-billing-domain`, pendiente de revisión/fusión:** implementada sobre `development` @ `330ca1a` con migración **core v9→v10** (transaccional, idempotente, no destructiva, rollback probado) y esquema de cotizaciones/pedidos/despachos/facturas/notas de crédito/devoluciones/cobros/asignaciones/reservas de pedido/secuencias fiscales. Reutiliza Contactos (`contacts` cliente activo), Productos (`products`/`product_variants` bienes y servicios) e Inventario mediante servicios del core (reservas, salida de despacho y entrada de devolución `restock`; sin escribir saldos). Dinero en centavos enteros, cantidades decimales exactas sin float, snapshots históricos, facturas/notas emitidas inmutables, numeración comercial separada de la fiscal, secuencias configurables por tenant/tipo con asignación atómica concurrente y control de rango/vigencia/agotamiento sin reutilización. Confirmar pedido no despacha ni factura; despacho explícito idempotente con reserva remanente; devolución aprobada no aumenta stock y la recepción física es un movimiento `return` idempotente solo con disposición `restock`. Cobros con `PaymentMethod` y **exactamente una** `FinancialTransaction` 1:1 por pago contabilizado (capa financiera mínima nueva en core v10 porque Finanzas aún no existía; sin contabilidad/conciliación), aplicaciones a facturas con concurrencia y anulación admin. API `/api/sales/*` completa con paginación/filtros/búsqueda/saldos/historial, permisos por sucursal/almacén, secuencias y anulaciones solo admin, aislamiento tenant, CSRF y auditoría `sales.*`. Módulo `modules/ventas/` con 8 secciones y Design System (icono propio, cards compactas, modales, paginador, responsive, documentos históricos no editables/impresión). Pruebas `tests/sales.py`, `tests/sales_browser.py` y regresión actualizada a core v10 en CI. Contrato en `docs/SALES.md`. **Preparación fiscal RD limitada a NCF/e-CF configurable y snapshots; sin DGII, firma, certificados, envío/recepción e-CF, libros ni declaraciones.**

Orden sugerido e dependencias (cada una con su propio plan de etapa antes de implementar):

1. **Compras** (órdenes, recepciones que alimentan inventario, facturas de proveedor, pagos): depende de Contactos (Etapa 3), Catálogo (4) e Inventario (5). La recepción separada del pago se prueba de punta a punta.
2. **Ventas + Facturación fiscal** (cotizaciones, pedidos, reservas, facturas, notas de crédito, secuencias DGII, pagos/asignaciones): depende de todo lo anterior. La inmutabilidad fiscal y la no-edición de emitidos son criterios de salida duros, con pruebas de concurrencia de secuencias (sin duplicados ni reutilización).
3. **Finanzas y contabilidad** (cuentas de caja/banco, métodos de pago, transacciones, plan de cuentas, asientos, periodos fiscales): los hechos de Gastos/Nómina/Compras/Ventas se enlazan como origen — **sin recapturarlos**. Cierre de periodo con asientos bloqueados salvo reapertura auditada.

**Comercio electrónico** queda como segunda etapa posterior (catálogo/precios ya preparados); **marketplace, explícitamente fuera** de este plan.

## 10. Puerta de decisión: PostgreSQL (y otros servicios)

PostgreSQL, Redis y microservicios **no** forman parte de este plan. Se re-evaluarían solo si se mide al menos una de estas condiciones con datos de producción:

- `database is locked` sostenido pese a WAL/`busy_timeout` y ajustes de escritura (evidencia: logs/tiempos por endpoint),
- un tenant cuyo volumen haga inviables los respaldos/copias por archivo o los listados actuales tras optimización normal (índices/consultas),
- una necesidad real y demostrada de múltiples procesos/instancias simultáneas (hoy el diseño asume proceso único: sesiones SSE en memoria, locks de inicialización).

Si se cruza, la migración se aborda como proyecto propio con doble escritura/ventana y no como paso silencioso de una etapa.

## 11. Estrategia de despliegue y reversión

Para cada etapa:

1. respaldo verificado (script existente, restauración probada al menos una vez por etapa);
2. despliegue a staging (copia del árbol + BDs anonimizadas o clonadas);
3. ejecutar migraciones y pruebas automáticas (incl. actualización desde la versión anterior);
4. validar flujos manuales críticos (incl. prueba negativa de permisos/aislamiento);
5. desplegar con ventana y observabilidad (revisar errores y tiempos);
6. comparar errores y métricas pre/post;
7. mantener procedimiento de rollback (código anterior + BD restaurada) o forward-fix documentado antes de desplegar.

Las migraciones destructivas se posponen hasta confirmar que ninguna versión activa depende de la estructura anterior; el orden de cada migración y su reversa/forward-fix quedan escritos en el PR de la etapa.

## 12. Definition of Done para cada PR

- [ ] Alcance pequeño y objetivo verificable, en rama desde `development` que retorna a `development` (nunca directo a `main`; ver modelo de ramas).
- [ ] Pruebas nuevas para el comportamiento cambiado (incl. permisos y tenant cuando aplique; actualización de esquema desde BD vacía **y** desde la versión anterior cuando haya migración).
- [ ] Migraciones reversibles o estrategia de forward-fix documentada.
- [ ] Sin secretos ni datos personales en logs; operaciones sensibles auditadas.
- [ ] Documentación actualizada (este plan, `ARCHITECTURE.md`, modelo de dominio si toca entidades).
- [ ] CI verde (las 4 suites).
- [ ] Revisión de impacto en Gastos, Nómina e Impuestos.
- [ ] Plan de despliegue y reversión si afecta producción.
- [ ] Sin duplicar entidades compartidas (contactos, productos, sucursales, almacenes) en el módulo nuevo.

## 13. Matriz de prioridad vigente

| Prioridad | Trabajo | Motivo | Estado |
|---|---|---|---|
| P0 | Autorización por rol/acción en módulos existentes | Deuda de seguridad inmediata (A1) | **Completada** (Etapa 1 PR A) |
| P0 | Versionado de esquema parejo (Gastos/Nómina + política central) | Evitar deriva silenciosa (A2) | **Completada** en módulos (PR B); política central escrita, versionado formal central como decisión futura |
| P0 | Backups programados y retención | Pérdida de datos / crecimiento sin control (A5/M8) | **Completada** (PR D) |
| P1 | Namespace y dueño de `settings`; identidad fiscal única | Base para el dominio central (M2/M3) | **Parcial:** namespace y claves core solo-admin hechos (PR C); identidad fiscal única = Etapa 3 |
| P1 | Plantilla `_template` y decisión sobre `_common` | Todo módulo nuevo nace bien (M5/M9) | **Completada** (PR C: plantilla real, `_common` eliminado) |
| P2 | Fundación organizacional (sucursales/almacenes/accesos) | Prerrequisito de inventario por sede | **Completada** (Etapa 2, core v3 en `development`); falta integrar cada módulo |
| P2 | Contactos y perfil fiscal | Eliminar duplicación cliente/proveedor | **Completada** (Etapa 3, fusionada en `development`) |
| P3 | Catálogo de productos | Prerrequisito de compras/ventas | **Completada** (Etapa 4, core v7, incl. imagen principal/galería y listado compacto; fusionada en `development`, merge `711a33f`) |
| P3 | Inventario por almacén y ubicación | Corazón transaccional nuevo | **Completada** (Etapa 5, core v9, con correcciones de auditoría; fusionada en `development`, merge `029f95a`) |
| P4 | Ventas y facturación | Cotizaciones, pedidos, facturas, cobros y secuencias fiscales | **Implementada en rama, pendiente de revisión/fusión** (Etapa 6, core v10, `foundation/sales-billing-domain`, `docs/SALES.md`) |
| P4 | Compras → Ventas/Facturación → Finanzas | Flujos completos sobre lo anterior | Pendiente (Etapas 6+) |
| Futuro condicionado | PostgreSQL / Redis / multi-proceso | Solo con evidencia medida (§10) | Condicionado |
