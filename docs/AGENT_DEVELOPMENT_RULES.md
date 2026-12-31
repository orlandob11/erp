# Reglas de desarrollo para agentes (Codex / OpenCode)

Normas obligatorias para cualquier desarrollo en este repositorio realizado con agentes de programación —**Codex, OpenCode** u otros— o por personas siguiendo el mismo contrato. En conflicto con costumbres previas, prevalece este documento junto con `ARCHITECTURE.md` y `CORE_DOMAIN_MODEL.md`.

## 1. Alcance y flujo de trabajo

### Modelo de ramas (obligatorio)

- **`main` = versión entregable a un cliente, siempre.** Solo recibe promociones desde `development` que hayan pasado la validación completa (suites completas + CI en verde sobre el HEAD exacto). Cada promoción se etiqueta (`v<MAJOR>.<MINOR>.<PATCH>`). Nunca se trabaja directo sobre `main` ni se fusiona una rama de tarea directamente en `main`.
- **`development` = rama de construcción del producto completo.** Aquí se integra todo el trabajo: las etapas del plan, endurecimiento y módulos nuevos. Es la rama por defecto para crear ramas de tarea y para recibir sus merges (tras revisión del dueño del producto y CI verde).
- **Ramas de tarea cortas** (`feat/<tema>`, `fix/<tema>`, `docs/<tema>`, `hardening/<tema>`): nacen desde `development` actualizada y retornan a `development`. Nada de ramas largas paralelas que diverjan semanas.
- **Promoción `development` → `main`:** solo cuando `development` está estable (CI completo verde, sin trabajo a medias). Se registra con la etiqueta de versión; el despliegue a un cliente sale **siempre** de una etiqueta de `main`, nunca de `development` ni de una rama de tarea.
- **Hotfix en producción:** rama `fix/<tema>` desde `main` (o desde la etiqueta entregada), CI verde, fusión a `main` con etiqueta de parche inmediata, y **merge-back obligatorio a `development` en el mismo cambio** para que la corrección no se pierda al promocionar.
- **Rollback:** volver a la etiqueta anterior de `main` y redesplegar; prohibido reescribir historial (`force push`) sobre `main` o `development` ya compartidas.

- **Nunca se trabaja directo sobre `development` ni sobre `main`.** Toda tarea va en su propia rama desde `development`, con commits pequeños y verificables.
- **Alcance cerrado por tarea:** se implementa exactamente lo pedido. Nada de reescribir módulos funcionales, refactors oportunistas ni "mejoras" fuera del objetivo sin pedirlo antes.
- **Fases documentales separadas de implementación.** Si el modelo de dominio no está aprobado, no se crean tablas de Productos/Inventario ni funcionalidades equivalentes.
- Módulos = código confiable del servidor (se cargan con `importlib` en el proceso del núcleo): instalar un módulo es confiar en su código, como un plugin de WordPress.

## 2. Contrato de módulos (obligatorio para módulos nuevos)

Referencia viva: `modules/_template/` (plantilla) + esta sección. Descripciones que contradigan al template vigente están obsoletas.

- **Manifiesto** `module.json`: `id` (slug, igual al nombre de carpeta), `name`, `version`, `description`, `entry` (`module.py`), `app_dir` (`app`), `icon` (**obligatorio**, archivo presente), `order`, `shortcuts[]` opcionales.
- **`register(ctx)` devuelve:** `{init_db, schema_version, migrations?, routes, dashboard?, search?, tools?}`.
  - `routes`: lista `(método, regex, fn)` con path completo `/api/modules/<id>/...`; cada `fn(h, match, query)` recibe el handler `h` del núcleo.
  - `dashboard(conn, ctx)`: aporte al Home (insignia + sublabel); debe ser barato (conteos indexados, sin escaneos pesados).
  - `search(ctx, conn, user, q)`: resultados con URL **dentro de la página del módulo** (el núcleo valida el prefijo).
  - `tools`: `{name: ^[a-z0-9_]+$, label, description, parameters, handler(ctx, conn, user, args), admin?, destructive?}`. Las destructivas exigen confirmación del chat (las arma el núcleo); las `admin` exigen rol admin/super.
- **`ctx` solo entrega** `setting/set_setting`, `now`, `tenant_id(conn)`, `logo_bytes/logo_dataurl`. El resto viene por `h`: `h.db()` (tenant en sesión), `h.require_auth()`, `h.require_admin()`, `h.require_super()`, `h.json()`, `h.body()`, `h.send_bytes()`, `h.serve_photo()`, `h.audit(...)`, `h.setting/set_setting`. **Patrón real** (documentado porque las rutas no reciben `ctx`): capturar el ctx de registro en un global del módulo (`_CTX`) para usarlo en handlers/dashboard/tools.
- **Frontend del módulo:** cargar el kit del core (topbar/tabbar/kit/spa), no copias locales; scripts propios en `app/` con `?v=` versionado y bump al modificarlos. Compartir por el kit: diálogos/sheets/toast, `api()`, escáner QR (`ERP.scanQR` + feedback del core), chat IA (sin reimplementarlo), carga/skeleton.

## 3. Persistencia

- **SQLite por tenant, sin excepciones de dominio:** las tablas del módulo viven en la BD del tenant de la empresa en sesión (`h.db()`); nunca en la central. Sin columna `tenant_id` en tablas del tenant (el aislamiento es el archivo).
- **Prefijos inequívocos** por módulo en tablas e índices (p. ej. `exp_*`, `pay_*`, `f606_*`); claves foráneas con `ON DELETE` explícito; índices para FKs y campos de búsqueda/filtro frecuentes.
- **Dinero: enteros en unidades menores** (`*_cents INTEGER`). Entrada decimal → conversión con `Decimal` half-up en la frontera. **Prohibido** almacenar importes en `float`/`REAL` (los `REAL` son solo para horas/días/magnitudes no monetarias). La API puede exponer el derivado `cents/100` para presentación, pero la persistencia es entera.
- **Identificadores y fechas:** ids de texto con prefijo (`<prefijo>_<hex>`), timestamps ISO-8601 UTC en texto, siguiendo el estilo existente del módulo anfitrión.
- **Organización (Etapa 2):** `branches`/`warehouses`/`warehouse_locations` y los accesos `user_branch_access`/`user_warehouse_access` viven en la BD del tenant (migración core v3), sembrados con «Casa Matriz» y «Almacén principal». Todo módulo que opere con alcance de sucursal/almacén debe validar con los helpers del núcleo (`require_branch_access`, `require_warehouse_access`, `require_location_access`), nunca fiándose de IDs del navegador, y filtrar listados por permisos. Esos helpers son controles **operativos**: rechazan sucursales/almacenes/ubicaciones inactivos (incluida la cadena de pertenencia) incluso para administradores — la gestión de inactivos va por las rutas administrativas. Los campos booleanos de la API de organización aceptan solo JSON `true`/`false` reales (otro tipo → 400, nunca `int(bool(x))`). Las referencias a usuarios del Core se revalidan contra membresía activa en cada chequeo (una fila residual tras revocar la membresía deniega siempre) y su poda es idempotente y auditable (`org.access_pruned`).
- **Contactos (Etapa 3):** una sola entidad `contacts` con roles N:M (`contact_roles`), direcciones, personas y perfil fiscal externo (`contact_tax_profiles`) en la BD del tenant (core v4; nunca tablas separadas de clientes/proveedores). El perfil fiscal de la propia empresa es `company_fiscal_profile` (una fila, separado de contactos): Impuestos lo lee con dual-read (`f606_tax_id` solo como fallback de transición). Los documentos históricos guardan **snapshot** (texto/RNC) y jamás se reescriben al renombrar un contacto; un módulo que enlaza un contacto guarda el snapshot y, si aplica, el `contact_id` como referencia **con FK real** (p. ej. `exp_expenses.contact_id` → `contacts`, exigiendo el rol que corresponda: proveedor en Gastos). Contactos es un módulo principal propio (`modules/contactos/`); su API es del núcleo (`/api/contacts/*`) y la UI nunca fuerza visibilidad de controles: el backend manda. Listados grandes siempre paginados en servidor (`limit`/`offset`/`total` validados); documentos RD se validan por dígito verificador al capturar y nunca se revalidan históricos.
- **Settings del tenant:** claves del módulo **con prefijo** (`<modulo>_<clave>`); las del core (`currency`, `company`) se escriben **solo como admin** vía `POST /api/settings` (el backend lo exige; ocultar campos en UI no alcanza) y se leen con `h.setting`. Las claves legadas sin prefijo de un módulo se leen por compatibilidad y se retiran en la primera escritura de su dueño. Nada de claves sin namespace nuevo.
- **Archivos:** en `uploads/<tenant_id>/` servidos por el módulo con chequeo de pertenencia en la BD del tenant (sniff por magic-bytes, límites de tamaño/cantidad explícitos); nunca rutas construidas con entrada del usuario sin validar.
- **Entidades compartidas, una sola vez** (dominio central, ver `CORE_DOMAIN_MODEL.md`): contactos (una tabla con roles, nunca `clientes`/`proveedores` separadas), productos/variantes/listas de precio, sucursales/almacenes/ubicaciones, cuentas, periodos. Un módulo **no** crea su versión local de estas entidades; las referencia (FK al agregarlas) o registra su convergencia en el plan.

## 4. Migraciones de esquema

- Todo cambio de esquema en un módulo existente va como **paso numerado nuevo**: subir `schema_version` y agregar `{n: fn}` a `migrations`. `init_db` (paso 1) no se edita para "arreglar" tenants existentes: los `CREATE IF NOT EXISTS` no llegan a quien ya tiene la tabla.
- Cada paso: transaccional, idempotente cuando aplique (p. ej. `PRAGMA table_info` ante `ADD COLUMN`), sin destruir datos; migraciones destructivas solo tras confirmar que ninguna versión activa depende de la estructura anterior (ver plan §11).
- **Pruebas obligatorias por migración:** instalar desde BD vacía **y** actualizar desde la versión anterior inmediata, en CI.
- **Política de la BD central (`erp.db`, sin versionado formal numerado):** en cada arranque `_create_core_schema` aplica `CREATE TABLE IF NOT EXISTS` + columnas aditivas guardadas con `PRAGMA table_info` (`ALTER TABLE ... ADD COLUMN` solo si falta) y backfills idempotentes (`INSERT OR IGNORE`). Todo cambio central nuevo debe ser una de esas formas: **aditivo e idempotente, sin asumir BD vacía y sin borrar/duplicar datos al re-arrancar**. Si un cambio central dejara de ser aditivo (renombrar/quitar columna, reescribir claves), no se fuerza en esta vía: se introduce primero una tabla de versiones central con pasos numerados (mismo patrón `schema_versions` de los tenants) y se migra con prueba desde BD vacía y desde la versión anterior.
- Copia de seguridad previa verificada antes de migraciones sensibles en tenants reales (`scripts/backup.py`).
- **Backups:** formato v2 AES-256-GCM autenticado (cabecera como AAD); la contraseña vive solo en `ERP_BACKUP_PASSPHRASE` del entorno — si falta, el backup falla, nunca se inventa una clave ni se genera CBC nuevo. Los CBC legacy solo se leen con `--allow-legacy-cbc` explícito y se registran como no autenticados. Toda restauración pasa por `verify`/staging (manifiesto + `integrity_check`/`foreign_key_check`), deja pre-backup del estado anterior y revierte ante fallos; un respaldo manipulado o con clave errónea no toca el destino. La retención de `events`/`audit_events` (90d/365d, por lotes) jamás toca el `audit_outbox` de los tenants. En modo `scheduled`, el resultado de cada notificación se comprueba: si webhook/SMTP fallan —o no hay canal configurado— el proceso sale con código 4 distinguiendo `backup_success` de `notification_success`; un backup «con éxito» y alertas mudos es un fallo, no un éxito.

## 5. Autorización y seguridad

- **El backend manda.** Toda ruta verifica en servidor: sesión (`require_auth` mínimo), **admin** en operaciones sensibles (tasas, pagos, borrados, exports con datos bancarios/fiscales, ajustes, backups) y, desde la Etapa 2 del plan, **acceso a la sucursal/almacén** del recurso (`user_branch_access`/`user_warehouse_access`). Ocultar botones en la UI **no** es autorización.
- **Referencias cross-DB a usuarios:** los usuarios viven en la central y las tablas del tenant no pueden tener FK hacia allá. Toda referencia a un usuario del Core desde el tenant (`user_branch_access`, `user_warehouse_access`, `created_by`…) se valida **en aplicación**: al escribir se comprueba membresía activa en la central; al autorizar se revalida contra la membresía vigente (la fila del tenant sola nunca concede); al perder la membresía se revocan accesos y sesiones en cascada; una fila huérfana deniega siempre y se limpia auditada (detalle en `CORE_DOMAIN_MODEL.md` §2).
- **Roles**: la membresía activa por empresa es la fuente de rol/activo; `is_super` solo gobierna plataforma (`/super/`, planes, empresas). Sin membresía activa no hay sesión de tenant (fail-closed).
- **CSRF heredado, no reinventar:** el núcleo ya exige señal de origen en toda mutación (`_mutation_ok`); los módulos no agregan chequeos paralelos ni los debilitan. El frontend usa siempre el `api()` del kit (header propio + credenciales).
- **Auditoría obligatoria** (`h.audit`) en: crear/editar/borrar registros sensibles, pagos, cambios de estado, exportaciones, importaciones, ajustes y cualquier operación sobre dinero o documentos fiscales — con actor, recurso y detalle útil (nunca contraseñas, tokens ni contenido sensible en el detalle). Las tools IA se auditan en el núcleo al ejecutarse con éxito (`tool.execute` en `_exec_tool`, solo nombre y claves de args); un handler de módulo nunca debe asumir que su tool ya quedó auditada por el llamante. La entrega usa **outbox transaccional en la BD del tenant** (`audit_outbox`, core v2): el evento se persiste ahí primero y se entrega a la central con reintentos idempotentes (`attempts`/`last_error`); un fallo de escritura nunca se traga en silencio. Limitación conocida y aceptada de momento: como el negocio hace `commit()` antes de auditar, una caída entre ambos puede perder el evento (M6 no se declara cerrado por esto).
- **Secretos** fuera del código y de los logs (variables de entorno / settings del tenant); las claves IA jamás viajan al navegador (solo máscaras).
- **Suscripción:** respetar el bloqueo fail-closed y la gracia readonly del núcleo; no agregar atajos que muten en readonly salvo las exenciones ya definidas por el core.

## 6. Dinero, documentos e inventario (reglas de dominio)

- **Documentos emitidos inmutables:** factura/asiento/movimiento ya aplicado no se edita ni se borra; se corrige con documento nuevo (nota de crédito, contramovimiento, asiento de ajuste) referenciando al original.
- **Pedido ≠ factura; recepción ≠ pago.** Tres hechos separados con sus líneas y estados (§§6–7 del modelo de dominio).
- **Inventario = movimientos:** prohibido ajustar saldos directamente desde pantallas o endpoints; toda variación entra como `StockMovement` (con motivo/usuario en ajustes) y el saldo se reconstruye desde el historial. Transferencias atómicas (salida+entrada en una transacción). Reservas no son salidas físicas.
- **Precios congelados en líneas** al emitir/confirmar el documento; cambiar listas de precio nunca reescribe documentos.
- **Secuencias fiscales** asignadas transaccionalmente, sin reutilizar números; la configuración respeta la norma DGII vigente (sin asumir secuencia por sucursal).
- **`Payment` ≠ hecho financiero:** el documento de pago (cobro a cliente o pago a proveedor) representa la operación comercial y sus asignaciones (`PaymentAllocation` / `VendorPaymentAllocation`, que definen el saldo por cobrar/pagar por documento); el hecho económico único en caja/banco es su `FinancialTransaction` enlazada **1:1**, generada en la misma transacción. Prohibido registrar ambos como movimientos independientes o recapturar un hecho ya registrado por otro módulo.
- **Transferencias entre cuentas propias:** siempre vía `AccountTransfer` atómica con sus dos patas enlazadas (salida de origen y entrada a destino por el mismo monto); prohibido mover saldos entre cuentas con un solo movimiento o con dos registros manuales sin el documento que los relacione.

## 7. Frontend / SPA

- Reusar el kit del core (topbar, tabbar, sheets/dialogs/toast, skeleton/loader, chat, escáner) antes de crear componentes locales; lo que sea de un solo módulo vive en su `app/`, lo compartido sube al kit. Cargar siempre `design-tokens.css?v=2`, `kit.css?v=14`, `kit.js?v=20`, `kit-ds.js?v=2` (después de kit.js), `spa.js?v=16` y el `style.css` propio mínimo. Los overlays nuevos usan `ERP._layers`/`ERP.modal/ERP.drawer` (foco atrapado, Escape por capa, retorno de foco); no reimplementar diálogos, popovers, sliders, calendarios, color picker, combobox, paginadores ni tablas genéricas si ya están en `app/kit-ds.js`.
- **Design System (`docs/DESIGN_SYSTEM.md` §12 y `docs/UI_KIT_FINAL_AUDIT.md`):** todo módulo nuevo parte de `modules/_template/` limpio, usa tokens v2, `.wrap` único del kit y componentes compartidos (botones, `.item`, `.tbl`, `.seg`, sheets, `ERP.modal`, `ERP.datePicker/calendar`, `ERP.dataTable` para tablas nuevas, paginador, loaders, banners, badges semánticos); prohibido copiar CSS o JS del kit (`openCalendar`, `.cal-*`, `.chat-*`, `.btn-*`, `.sheet*`, `.wrap`), duplicar formularios/overlays o inventar colores fuera de tokens. **Obligatorio** en módulos nuevos: contrato §12 de `DESIGN_SYSTEM.md` (assets y orden, formularios, overlays con `ERP._layers`, tablas genéricas, feedback, estados, accesibilidad y pruebas); **especializaciones permitidas**: tarjetas de Gastos, tabla 606 y sus exportaciones, tarjetas/listados de Nómina y layout del Home (solo consumen tokens). Las copias legacy de calendario/chat/badges en módulos existentes se migran al tocar cada uno sin rediseñar su dominio. Icono propio, semántico y distinto en `module.json` (archivo presente en su `app/`). Lo reutilizable se incorpora al kit **y** al laboratorio `/ui-kit` (`ui-kit/demos.js`/`patterns.js` + registro) en el mismo cambio, con demos funcionales JS, no maquetas. El laboratorio se prueba con `tests/ui_kit_browser.py` (job CI `ui-kit-browser` con Playwright/Chromium fijado) y sus checks estáticos en `tests/design_system.py`; toda interfaz se prueba a 320/360/390/430/768/1024/1440 sin scroll horizontal ni perder operaciones.
- **Estado por vista:** en SPA las vistas cacheadas duplican ids; todo lookup debe acotarse a la vista activa (patrón `$` del kit y `ERP.activeViewEl`) y los listeners globales no deben asumir un único DOM de módulo (nada de `document.querySelectorAll` sin acotar para paneles/tabs/estados por módulo).
- **Carga:** contenido real oculto tras skeleton hasta que llega la data; el FAB `+` nace oculto y aparece solo cuando el módulo asigna su acción (`ERP.setFab`); nada de información en vivo precargada en hubs/enlaces (las tarjetas son enlaces, no dashboards encubiertos).
- Al tocar assets versionados, **subir el `?v=`** en los `index.html` afectados (y `CACHE_NAME` del SW si cambia el shell).

## 8. Pruebas requeridas (antes de merge)

1. **Suites existentes en verde** (CI): `tests/smoke.py`, `tests/impuestos606.py`, `tests/tenant_isolation.py`, `tests/vacation_fifo.py` + sintaxis Python/JS. Local: correr al menos las afectadas por el cambio.
2. **Permisos**: 401 sin sesión, 403 sin rol/acceso (incl. pruebas negativas por sucursal/almacén cuando apliquen).
3. **Migraciones**: desde BD vacía y desde la versión anterior (ver §4).
4. **Aislamiento**: ningún dato de un tenant visible desde otro (patrón de `tenant_isolation.py`); los adjuntos se sirven solo si pertenecen a la BD del tenant.
5. **Regresión cruzada:** revisar el impacto en Gastos, Nómina e Impuestos aunque el cambio sea de otro módulo (comparten kit, settings y núcleo).

## 9. Prohibido

- Modificar `main` o `development` directo, fusionar una rama de tarea saltándose `development` hacia `main`, desplegar a un cliente desde una rama que no sea una etiqueta de `main`, reescribir un sistema/archivo completo "de paso", o iniciar Productos/Inventario antes de la aprobación del modelo de dominio.
- Introducir PostgreSQL, Redis, microservicios, un ORM o un framework nuevo sin pasar la puerta de decisión del plan de migración (§10) con evidencia medida.
- Duplicar entidades compartidas (contactos, productos, sucursales, almacenes, cuentas, periodos) dentro de un módulo.
- Guardar dinero en `float`, editar migraciones ya aplicadas, o despachar un cambio de esquema sin subir versión.
- Autorizar solo en la interfaz, exponer secretos al navegador, o registrar datos sensibles en logs/auditoría.
- Dejar código muerto "por si acaso" (utilidades paralelas, módulos fantasma): o se adopta y se prueba, o se elimina en el mismo cambio.

## 10. Documentación en el mismo PR

- `ARCHITECTURE.md` si cambia estructura/contrato; `CORE_DOMAIN_MODEL.md` si cambian entidades/reglas; `MIGRATION_PLAN.md` si cambia el orden de etapas; este documento si cambian las reglas.
- `README.md` cuando cambie la operación (URLs, variables, comandos, módulos visibles en el Home).
