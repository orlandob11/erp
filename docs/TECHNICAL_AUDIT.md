# Auditoría técnica — ERP (núcleo SaaS y módulos)

- **Rama de origen:** `docs/core-domain-model` (histórica; fusionada a `main` en `505f887` — este documento ya forma parte de `main` y describe el estado del código en la base auditada)
- **Base auditada:** `main` @ `cffa174`
- **Fecha:** 2026-12-29
- **Método:** inspección estática del código (`server.py`, `app/`, `modules/gastos`, `modules/nomina`, `modules/impuestos`, `modules/_template`, `modules/_common`), lectura de la documentación previa (`README.md`, `docs/ARCHITECTURE.md`, `docs/MIGRATION_PLAN.md`, `docs/IMPUESTOS_606_PLAN.md`) y verificación de esquema en las BDs locales vivas (solo lectura). No se ejecutaron migraciones ni se modificaron datos; las suites existentes (`smoke`, `impuestos606`, `tenant_isolation`, `vacation_fifo`) se toman como evidencia de CI en verde al momento de la auditoría.
- **Limitaciones:** no se hicieron pruebas de carga, revisión de despliegue externo/proxy, ni lectura de `landing/` y `super/` en profundidad (solo su relación con el núcleo). La auditoría de seguridad es de código, no una prueba de penetración.

## 1. Resumen ejecutivo

El sistema real es un **monolito modular en Python (stdlib) + SQLite**: una BD central (`erp.db`) para el Core SaaS (empresas, usuarios globales, membresías, sesiones, planes/suscripciones, auditoría) y **una SQLite independiente por tenant** (`tenants/<company_id>.db`) con los datos operativos de cada empresa. Los módulos se descubren por escaneo de carpetas al arrancar y declaran su contrato vía `register(ctx)`.

La documentación previa (`docs/ARCHITECTURE.md`, `docs/MIGRATION_PLAN.md`) proponía como destino FastAPI/PostgreSQL/SQLAlchemy/Alembic/Redis: **nada de eso existe en el repo** y la decisión de facto ya tomada es la contraria (ver `ARCHITECTURE.md` actualizada). El sistema funciona y está en verde en CI; la deuda principal no es de stack sino de **autorización fina, versionado de esquema desigual entre módulos, duplicaciones históricas y operación** (backups manuales, sesiones colaborativas solo en memoria).

## 2. Hallazgos

Severidad: **Alta** = riesgo de datos/seguridad o deriva silenciosa; **Media** = deuda que encarece la evolución; **Baja** = higiene documental/menor.

### 2.1 Severidad alta

| # | Hallazgo | Evidencia | Impacto |
|---|---|---|---|
| A1 | **Autorización binaria en módulos funcionales.** Gastos (20 rutas) y Nómina (48 rutas) exigen solo `require_auth()`; `require_admin` tiene **cero usos** en ambos. Impuestos sí protege renombrar ajustes, borrados y backup, pero exportar 606 e importar TXT/CSV quedan abiertos a cualquier miembro. | `modules/gastos/module.py` (handlers, p. ej. `:652,767,927`); `modules/nomina/module.py` (handlers desde `:1123`); contraste `modules/impuestos/module.py:872,994,1144`. El rol por membresía existe (`server.py:1482`) pero no se consume. | Cualquier usuario autenticado de la empresa puede cambiar tasas salariales, descargar cuentas bancarias (BHD), marcar quincenas pagadas, borrar gastos/reportes o exportar el 606. La separación lectura/edición/aprobación prometida en la arquitectura previa no existe. |
| A2 | **Versionado de esquema desigual.** Gastos y Nómina declaran `schema_version: 1` **sin** `migrations`; Nómina embebe dos migraciones legadas dentro de `init_db` (ALTER `period_id`, recreación de `pay_periods`). El runner salta pasos `v <= actual` ya registrados, así que esos ALTER solo corren en tenants sin v1. Impuestos sí usa migraciones numeradas (v2 `sort_order`, v3 `source_url`). La central ni siquiera tiene versionado equivalente (CREATE IF NOT EXISTS + ALTERs sueltos). | `server.py:245-265` (runner), `modules/nomina/module.py:54-85`, `modules/gastos/module.py:39-63`, `modules/impuestos/module.py:166-178,2700-2701`. | Deriva silenciosa de esquema entre tenants ante cualquier cambio futuro si no se sube la versión; riesgo de que un tenant viejo nunca reciba la columna nueva. |
| A3 | **Sesiones colaborativas solo en memoria, proceso único.** Scan y share SSE viven en dicts del proceso (TTL 15/30 min, purga perezosa); un reinicio las pierde y **no se puede escalar a multi-proceso/workers** sin rehacer esa capa. | `modules/impuestos/module.py:748-771,1905-1955,2043-2123`; comentario explícito en `:748-756`. | Límite arquitectónico conocido y aceptado hoy (un solo proceso), pero bloquea réplicas/escalado horizontal sin rediseño. |
| A4 | **Contención SQLite bajo carga.** `session_user()` escribe (purga + renueva expiración) en **cada** petición autenticada; cada operación abre conexión nueva; `busy_timeout=5000` es el único amortiguador. Sin pool ni `synchronous`/checkpoint explícitos. | `server.py:1430,1446-1448,85-87,276-278,2926`. | Con concurrencia real aparecerán `database is locked` tras 5s; es el primer síntoma a medir antes de plantear Postgres o writers separados. |
| A5 | **Sin backups automáticos.** Existe `scripts/backup.py` (copia consistente con API de backup, sha256, cifrado openssl, rotación 7), pero es **manual**: si no se programa (cron), no hay copias. Restaurar exige detener el servicio. | `scripts/backup.py:43-52,124-131`; sin referencias en `server.py`. | Riesgo operativo directo sobre los datos de todos los tenants. |

### 2.2 Severidad media

| # | Hallazgo | Evidencia | Impacto |
|---|---|---|---|
| M1 | **Identidad con doble fuente de verdad.** `memberships` es la fuente autoritativa de rol/activo por empresa, pero persisten los legados `users.company_id/role` como fallback en varios caminos. | `server.py:103-130,1453-1462,431-439`. | Comportamiento difícil de razonar (qué manda si difieren) y superficie de bugs al tocar membresías. |
| M2 | **Settings del tenant sin namespace ni dueño único.** Conviven en una sola tabla: core (`currency`, `company`), Impuestos (`f606_*`, `impuestos_backup.hmac_secret`) y Nómina **sin prefijo** (`dias_mes`, `horas_jornada`, `rec_extra`, `rec_100`, `rec_noct`, `vacation_policy`). `POST /api/settings` del core solo exige `require_auth()`. | `server.py:46,187,2365-2378`; `modules/nomina/module.py:180-182,1786-1790`; `modules/impuestos/module.py:343-353,880-894`. | Riesgo de colisión de claves al centralizar dominio; cualquier miembro puede cambiar moneda/nombre de empresa del tenant. |
| M3 | **Moneda dual y sin código ISO.** `settings.currency` (símbolo libre, editable) vs `plans.currency`; pueden divergir. En el núcleo no hay importes transaccionales (solo `plans.price_cents`); los módulos sí guardan `*_cents` enteros consistentemente. | `server.py:46,134,201-202,2178,2373-2374`. | Al agregar finanzas/ventas hay que fijar una única fuente de moneda por tenant (código ISO + símbolo de presentación). |
| M4 | **Duplicación de utilidades entre módulos y core** (`now_iso`, `new_id`, `clean_str`, `money_cents`, formateo de dinero, escritor PDF mínimo, resolución de tenant por archivo), con semánticas divergentes: Impuestos convierte con `Decimal` half-up; Gastos/Nómina/`_common` con `float*100`. | `server.py:613-631`; `modules/gastos/module.py:66-102`; `modules/nomina/module.py:113-166`; `modules/impuestos/module.py:230-284`; `modules/_common/utils.py:22-95`. | Cada arreglo (p. ej. precisión monetaria) hay que replicarlo y puede divergir en silencio. |
| M5 | **`modules/_common/` es código muerto**: nadie lo importa, su `authz.py` hardcodea tablas `prj_*` de un módulo inexistente, su `clean_str` lanza excepción (distinto al truncado silencioso en producción) y el import documentado ni siquiera funcionaría (el cargador no agrega `modules/` a `sys.path`). | `modules/_common/authz.py:9-55`; `modules/_common/utils.py:32-42`; `server.py:779-781`. | Ruido y riesgo de que un desarrollo futuro lo adopte tal cual con semánticas equivocadas. |
| M6 | **Auditoría parcial y silenciosa.** Gastos audita 7 acciones, Nómina 15, Impuestos 9; quedan fuera CRUDs operativos (empleados, contratos, gastos crear/editar, tasas). `_audit` traga todas las excepciones: si falla, la petición sigue sin dejar rastro. | `modules/gastos/module.py` (exports/estado/pago/borrado); `modules/nomina/module.py:1598-1615,1863-2477`; `modules/impuestos/module.py:896-2458`; `server.py:1503-1517`. | Operaciones sensibles sin trazabilidad (crítico en nómina: salarios y cuentas bancarias). |
| M7 | **Tablas legadas huérfanas en la central.** `erp.db` viva conserva `f606_invoices` (761) y `f606_reports` (11) que el esquema actual del core no crea ni lee; la migración legacy retorna si ya hay empresas, así que nunca se limpian (y se copian en cada backup). | `server.py:98-176,530-601`; conteo directo en `erp.db`. | Confusión operativa y backups inflados; síntoma de migraciones de datos sin cierre. |
| M8 | **Throttle de login solo por `IP\|email`** (10 fallos/10 min). Tras un proxy, la IP es la del proxy (bucket compartido para todos los usuarios del dominio); IPs distribuidas lo eluden. Sin bloqueo global por cuenta. La landing inserta un evento `visit` sin freno ni retención; `events`/`audit_events` crecen sin purga. | `server.py:1530-1546,1773-1784,2145-2158`. | Degradación lenta de `/super/stats` y superficie de fuerza bruta distribuida. |
| M9 | **Contrato `_template` desactualizado** frente a la práctica: su `register()` devuelve solo `{init_db, routes, dashboard}`, su README afirma contrato de 3 claves y "cada módulo trae su copia del kit" (falso: el kit es central), no incluye `icon-512.png` pese a declararlo, y no documenta el patrón real de capturar `ctx` en un global del módulo (las rutas `fn(h,m,q)` no lo reciben). | `modules/_template/module.py:44-49`; `modules/_template/README.md:14,19-20`; `modules/_template/module.json:8`. | Un módulo nuevo copiado de la plantilla nace sin migraciones, sin tools/search y con el kit mal entendido: la plantilla debe ser la especificación viva. |

### 2.3 Severidad baja

| # | Hallazgo | Evidencia |
|---|---|---|
| B1 | La documentación operativa quedó vieja: README describe login por `username` y "una cuenta = una empresa" (ya es por correo + membresías múltiples + switch-company), PBKDF2 200k (real: 600k), inventario central incompleto, y el árbol omite `nomina/`, `impuestos/`, `super/`, `scripts/`, `tests/` y el shell SPA. | `README.md:8-22,58-65,93-94,102-132,165-193` vs `server.py:663-668,2271-2327,43`. |
| B2 | `docs/ARCHITECTURE.md` y `docs/MIGRATION_PLAN.md` previos proponían PostgreSQL/FastAPI/Alembic/Redis/S3 y estructura de capas `manifest/domain/application/...` nunca adoptada; la decisión shared-vs-dedicada seguía listada como abierta cuando el código ya la resolvió (SQLite por tenant). | `docs/ARCHITECTURE.md:22-95,232`; `docs/MIGRATION_PLAN.md:108-169`. |
| B3 | Residuos menores: docstring de Nómina omite dos tablas; frontend de Gastos conserva identificadores heredados de otros módulos (`nomTab`, `f606Label`) sin uso; `TENANT_SCHEMA_VERSION` declarado sin uso; suscripción vigente = "la última por rowid" sin unicidad; si llega `price_cents` no se redondea (si llega `price` float sí). | `modules/nomina/module.py:8-12`; `modules/gastos/app/script.js:15,22-23`; `server.py:210,344-359,2178,2740`. |
| B4 | La cookie de sesión no se reemite al renovar la sesión en servidor: su `Max-Age` fijo (30d) manda sobre la renovación deslizante. Una página de módulo desactivado puede descargarse sin sesión (la API sí exige auth en cada handler). | `server.py:1418-1422,1446-1448,1717-1726`. |
| B5 | `docs/IMPUESTOS_606_PLAN.md` quedó como histórico: cabecera de rama obsoleta, DDL "31 columnas" (hoy 32 con `sort_order`/`source_url`), endpoints incompletos, dashboard descrito como "sin exportar" (cuenta todas). Se conserva como registro; no debe leerse como estado actual. | `docs/IMPUESTOS_606_PLAN.md:8-11,76-90,206-216,296-297`. |

## 3. Inventario actual por módulo (propietario, tablas, permisos, migraciones)

| Módulo | Tablas (propietario) | Instituciones de permiso | Esquema/migraciones |
|---|---|---|---|
| **Core SaaS** | Central: `companies`, `users`, `memberships`, `sessions`, `plans`, `subscriptions`, `audit_events`, `events`, `login_attempts`, `user_prefs`. Por tenant: `settings`, `installed_modules`, `schema_versions`, `ai_pending/ai_chats/ai_conversations` | `require_auth` / `require_admin` (rol de membresía) / `require_super` (plataforma); suscripción fail-closed con gracia readonly de 7 días | Central: `CREATE IF NOT EXISTS` + ALTERs de compatibilidad sin versionado formal. Tenant: `schema_versions` con scope `core` v1 |
| **Gastos** | `exp_reports`, `exp_expenses`, `exp_photos`, `exp_payments` (+ uploads por tenant) | Solo `require_auth` en las 20 rutas; herramientas IA destructivas sin flag admin | `schema_version: 1`, sin `migrations` (solo CREATE IF NOT EXISTS) |
| **Nómina** | `pay_employees`, `pay_contracts`, `pay_special_payments`, `pay_periods`, `pay_entries`, `pay_deductions`, `pay_holidays`, `pay_vacations`, `pay_vacation_payouts` | Solo `require_auth` en las 48 rutas | `schema_version: 1`, sin `migrations`; dos ALTERs legados embebidos en `init_db` |
| **Impuestos 606** | `f606_reports`, `f606_invoices` | `require_admin` en settings, borrados y backup; el resto `require_auth` | `schema_version: 3` con `migrations {2,3}` — **único módulo con migraciones formales** |

Sin dependencias entre módulos (ni FKs cruzados ni llamadas API entre sí): el único pegamento es el core (BD tenant compartida, `settings`, sesión, logo, auditoría, registro en dashboard/buscador/tools).

## 4. Recomendaciones (orden sugerido, sin implementar en esta fase)

1. **Autorización por rol en los módulos existentes** (A1): aplicar `require_admin` (o permisos por acción) en operaciones sensibles de Gastos/Nómina/Impuestos — tasas, pagos, borrados, exports con datos bancarios — y auditarlas (M6).
2. **Cerrar el versionado de esquema** (A2): subir Gastos/Nómina a `schema_version` con `migrations` numeradas (patrón Impuestos) **antes** del próximo cambio de columnas; versionar también la central o documentar su política de ALTERs idempotentes. Limpiar las tablas `f606_*` huérfanas de la central tras confirmar que ningún código las lee (M7).
3. **Backups programados** (A5): cron del `scripts/backup.py` existente con alerta si falla; probar una restauración.
4. **Medir antes de re-escalar** (A3/A4): registrar `database is locked` y tiempos de endpoints; solo con esa evidencia reevaluar Postgres, un writer dedicado o límites de concurrencia.
5. **Fuente única de identidad de membresía** (M1): retirar los fallbacks a `users.company_id/role` en una migración suave; namespacear `settings` por módulo (`nomina_*`, `f606_*`) y exigir admin para las claves del core (M2/M3).
6. **Actualizar `_template` y borrar o adoptar `_common`** (M5/M9): la plantilla debe reflejar el contrato real completo; `_common` debe cablearse (sys.path + semántica de `clean_str` alineada) o eliminarse.
7. **Conservar lo que funciona**: monolito modular, SQLite por tenant, suscripción fail-closed, toggle de módulos estilo WordPress sin borrar datos, contrato `register(ctx)` — todo ello queda ratificado en `ARCHITECTURE.md`.

## 5. Limitaciones de esta auditoría

- Estática + lectura de esquema en BDs locales; no incluye pruebas de penetración, revisión del proxy/TLS externo, ni medición de carga real.
- `landing/` y `super/` se revisaron solo en su relación con el núcleo (registro de eventos, panel de plataforma).
- Los hallazgos de autorización describen el código; la mitigación por membresía activa y suscripción fail-closed sí está verificada en el núcleo.
- Esta auditoría no modifica código ni datos: las recomendaciones se implementan en fases posteriores con sus propias pruebas.
