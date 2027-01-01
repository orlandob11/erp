# ERP — núcleo + módulos

Un ERP con **núcleo mínimo** y **módulos independientes** en carpetas
propias, estilo WordPress: cada módulo trae su manifiesto, su backend,
su página, su icono y sus tablas. El núcleo lo descubre al arrancar y lo
muestra en el Home como un icono más. **Login único** para todo.

```
erp/
├── server.py              # NÚCLEO: sesiones, usuarios, ajustes, descubrimiento
├── landing/               # Landing pública del SaaS en la raíz (/) — «Próximamente»
├── app/                   # Frontend del núcleo (bajo /erp/): login, Home (launcher), Cuenta,
│                          #   shell SPA, kit compartido (topbar/tabbar/dialogos/chat/escaner)
├── modules/               # ← cada aplicación instalada vive aquí
│   ├── _template/         # plantilla para crear un módulo (se ignora al descubrir)
│   ├── contactos/         # contactos compartidos (clientes/proveedores)
│   ├── productos/         # catálogo de productos y servicios (con imágenes)
│   ├── inventario/        # existencias por almacén, movimientos, transferencias, reservas y conteos
│   ├── gastos/            # gastos reembolsables con foto
│   ├── nomina/            # empleados, quincenas, vacaciones
│   └── impuestos/         # submódulo 606 (compras DGII)
│       ├── module.json    # manifiesto: id, nombre, versión, entry, icono, orden, shortcuts
│       ├── module.py      # register(ctx): rutas API + init_db/migraciones + dashboard/tools/search
│       ├── uploads/       # archivos del módulo (fotos de facturas, por empresa)
│       └── app/           # página propia: index.html, script.js, style.css, icon-512.png
├── super/                 # Panel de la plataforma SaaS (/super/, solo súper-admin)
├── tenants/               # una BD SQLite por empresa (no versionado)
├── uploads/               # logo e imágenes de productos por empresa (uploads/<company_id>/)
├── scripts/               # backup.py (respaldo AES-256-GCM, verificacion, restauracion, programado)
├── tests/                 # suites de dominio y navegador de CI (incl. products/inventory)
├── docs/                  # arquitectura, modelo de dominio y reglas de desarrollo
├── import_existing.py     # copia los datos de la app original de Gastos al módulo
└── docker-compose.yml     # erp-app, host 8088
```

## Cómo se conecta un módulo (contrato)

1. **Descubrimiento:** al arrancar, el núcleo escanea `modules/*/module.json`
   (ignora carpetas que empiezan con `_` o `.`) y exige que el `id` coincida
   con el nombre de la carpeta. Cada módulo nuevo se registra en
   `installed_modules` **por tenant** (activado por defecto) la primera vez
   que se abre su BD: aparece en el Home sin tocar el núcleo.
2. **Backend:** `module.py` exporta `register(ctx)` que devuelve
   `{"init_db": fn(conn), "schema_version": n, "migrations": {n: fn}?,
   "routes": [(método, regex, fn), ...], "dashboard": fn?, "search": fn?,
   "tools": [...]?}`. Las rutas viven bajo `/erp/api/modules/<id>/...` y
   reciben el handler del núcleo (`h.json`, `h.body`, `h.require_auth`,
   `h.db`, `h.setting`, `h.send_bytes`). Las tablas son del módulo (prefijo
   propio, montos en centavos enteros) y viven en la BD de cada empresa
   (ver «Multitenencia»). Contrato completo: `modules/_template/` y
   `docs/AGENT_DEVELOPMENT_RULES.md`.
3. **Frontend:** la página del módulo (`app/`) se sirve en
   `/erp/modules/<id>/` con la **misma sesión** del núcleo (misma cookie).
   Arriba a la izquierda lleva el botón **Inicio** que vuelve al Home.
   Dentro del módulo, en móvil, un tab-bar inferior cambia de sección
   (en escritorio, el control segmentado).
4. **Activar/desactivar:** en **Cuenta → Módulos instalados** (solo admin),
   estilo WordPress y sin reiniciar: desactivado = fuera del Home y su
   API/página responden 404; su carpeta y sus datos quedan intactos.
5. **Home:** el núcleo pide a cada módulo activado su aporte
   (`dashboard()` → insignia + línea de estado) y pinta los iconos en la
   rejilla, con el icono PWA de cada módulo (`icon` del manifiesto).
   Mantener presionado un icono (o click derecho) abre su menú de atajos
   (`shortcuts` del manifiesto) más «Desactivar módulo» para administradores.

Para crear un módulo: copia `modules/_template/`, renombra la carpeta y
ajusta `id` en `module.json`, escribe `module.py` y la página en `app/`.
Al reiniciar Docker (`docker compose restart`) o en el próximo arranque,
aparecerá en el Home.

## Módulos actuales

| Módulo | Carpeta | Estado |
|---|---|---|
| 📇 **Contactos** | `modules/contactos/` | ✅ Activo. Módulo principal propio: clientes y proveedores en una sola entidad con roles N:M, direcciones, personas de contacto y perfil fiscal de terceros; es la fuente que consumen Gastos e Impuestos. |
| 📦 **Productos** | `modules/productos/` | ✅ Activo (Etapa 4). Catálogo central: productos y servicios con imagen principal y galería, categorías jerárquicas, variantes con atributos, unidades de medida con conversiones exactas, listas de precios y precios por variante con vigencia. |
| 🏷️ **Inventario** | `modules/inventario/` | ✅ Activo (Etapa 5, core v9 con correcciones de auditoría; fusionado a `development` en `029f95a`). Existencias reales por variante, almacén y ubicación como proyección de movimientos inmutables; transferencias con cabecera y líneas (borrador/confirmada/cancelada); reservas por ubicación; conteos con integridad temporal; política configurable de inventario negativo por tenant; acceso operativo por almacén. Contrato en `docs/INVENTORY.md`. |
| 🧾 **Ventas** | `modules/ventas/` | ✅ Implementado en rama `foundation/sales-billing-domain` (Etapa 6, core v10; pendiente de revisión/fusión). Cotizaciones, pedidos con reserva opcional, despachos explícitos, facturas con snapshots y numeración fiscal configurable por secuencias, notas de crédito, devoluciones con recepción física restock, cobros/aplicaciones con `FinancialTransaction` 1:1 (capa financiera mínima) y secuencias fiscales admin. Contrato en `docs/SALES.md`. |
| 🧾 **Gastos** | `modules/gastos/` | ✅ Activo. Gastos reembolsables con foto (hasta 6), escaneo QR (monto/fecha/vendedor), búsqueda/filtros, selección múltiple y reportes por periodo (borrador → enviado → pagos parciales/totales), CSV/TXT/PDF/ZIP. |
| 👥 **Nómina** | `modules/nomina/` | ✅ Activo. Empleados y contratos, corridas quincenales y pagos especiales, regalía, vacaciones y feriados, exports (CSV, archivo BHD, PDFs). |
| 🧾 **Impuestos (606)** | `modules/impuestos/` | ✅ Activo. Compras DGII por periodo: captura manual, escaneo QR (local y móvil emparejado), consulta DGII, import TXT/CSV, exportación TXT/CSV/XLSX byte-compatible, colaboración en vivo y cola offline. |

> **No toca las apps que ya tienes.** Gastos (8086), 606 (8087) y
> Nóminapp (8085) siguen en sus carpetas/puertos, intactos. El ERP tiene
> su propia carpeta y bases (ver «Multitenencia»).

## URL públicas

- `/` — **landing del SaaS** (`landing/index.html`): página sencilla de
  «Próximamente» con acceso al ERP. Es lo que se ve en la raíz; aquí
  vivirá el sitio público cuando se lance.
- `/erp/` — el ERP completo (login, Home, Cuenta) y todo su API
  (`/erp/api/...`) y páginas de módulos (`/erp/modules/<id>/`). El
  servidor acepta también las rutas sin prefijo (`/api/...`) por
  compatibilidad con enlaces/marcadores viejos, pero la UI siempre
  genera URLs con `/erp/`.

## Panel de la plataforma (`/super/`)

Separado del ERP y solo para el **súper-admin**: se entra desde
**Cuenta → Plataforma (SaaS)** en `/erp/` o directo en `/super/`.
Ahí se administran las empresas clientes sin mezclar con la
configuración de cada ERP-empresa:

- **Planes** (`plans`): precio mensual, usuarios máximos y estado.
  Sembrados: Básico (RD$0, 3 usuarios), Pro (RD$2,000, 25) y Empresa
  (RD$5,000, ilimitado) — editables/creables desde el panel. El límite
  de usuarios se aplica al crear usuarios.
- **Suscripciones** (`subscriptions`): una empresa nueva nace en
  **prueba** (14 días en Pro por defecto). Estados: `trial`, `active`,
  `past_due`, `canceled`, `expired`. **Fail-closed**: sin suscripción no
  hay acceso (el súper-admin nunca se bloquea). Al vencer la prueba o el
  periodo hay **7 días de solo lectura** (se puede entrar y consultar,
  pero toda mutación responde 403); después, y si se cancela, el acceso
  se bloquea. La empresa migrada
  (ADVIBOARD) quedó con plan Empresa activo sin vencimiento.
- **Estadísticas**: MRR, empresas/usuarios, suscripciones por estado
  y plan, y embudo de la landing — visitas (`GET /`), clics en
  «Acceder» (`POST /api/track`) y empresas creadas — con gráfica de
  visitas por día y actividad reciente (`events`).

## Multitenencia (una base por empresa)

El ERP está pensado como SaaS multi-empresa:

- **Base central (`erp.db`):** `companies`, `users`, `memberships`,
  `sessions`, `plans`, `subscriptions`, `audit_events`, `events`,
  `login_attempts` y `user_prefs`. Una identidad global por correo puede
  pertenecer a **varias empresas** (membresías) y cambiar entre ellas desde
  el selector de empresa; el rol/activo **por empresa** lo manda la
  membresía (admin o miembro). El usuario creado en el setup es además
  **súper-admin de la plataforma** (`is_super`), el único que crea/desactiva
  empresas (Cuenta → Empresas, solo visible para él) y que puede asignar
  usuarios a cualquier empresa.
- **Una BD por empresa (`tenants/<company_id>.db`):** ajustes (empresa,
  moneda, logo, IA), `installed_modules` e IA, y las tablas de cada
  módulo (`exp_*`, `pay_*`…). Al crear una empresa se crea su BD y se
  ejecuta el `init_db` de cada módulo; un módulo nuevo se inicializa en
  todas las empresas existentes al abrirlas. Los módulos no cambian:
  `h.db()` devuelve la conexión del tenant de la sesión, así el
  aislamiento es total y respaldar un cliente es copiar un archivo.
- **Archivos por empresa:** logo en `uploads/<company_id>/`, imágenes de
  productos en `uploads/<company_id>/products/` y fotos de módulo en
  `modules/<modulo>/uploads/<company_id>/` (usa `ctx.tenant_id(conn)` en
  módulos nuevos).
- **Alcance:** un admin de empresa solo ve/gestiona usuarios de su
  empresa; activar/desactivar un módulo o cambiar ajustes/IA afecta solo
  a su empresa. Desactivar una empresa bloquea el acceso de sus usuarios
  y borra sus sesiones.
- **Migración legacy:** la primera vez que arranca esta versión sobre una
  base antigua de una sola empresa, copia y verifica las tablas a
  `tenants/co_default.db` (nada se borra si la copia no coincide), asigna
  los usuarios a esa empresa y deja al primer admin como súper-admin.

> Cuentas: el login es **por correo** — una identidad global sirve para
> varias empresas vía membresías; la sesión recuerda la empresa activa y
> se puede cambiar sin volver a entrar (`POST /api/switch-company`).

## Ejecutar con Docker

```bash
cd /srv/docker/erp
docker compose up -d
docker compose logs -f   # opcional
```

La landing pública queda en `http://<ip-del-servidor>:8088/` y el ERP en `http://<ip-del-servidor>:8088/erp/`. La primera vez creas tu cuenta
(administrador). Si importas los datos de Gastos (abajo), entras con tu
usuario y clave de siempre.

Sin Docker: `PORT=8088 python3 server.py`

## Copiar los datos de Gastos (opcional)

```bash
cd /srv/docker/erp
python3 import_existing.py --dry-run   # ver qué se copiaría
python3 import_existing.py             # copiar gastos, reportes, pagos y fotos
```

Abre `../gastos/gastos.db` **en solo lectura** y copia las fotos: nada en
la carpeta original se modifica. Si el ERP no tiene usuarios, importa el
de Gastos con la misma clave. `--force` borra solo los datos del módulo
Gastos del ERP y reimporta (conserva los usuarios del ERP).

## API del núcleo (resumen)

| Método | Ruta |
|---|---|
| POST | `/api/setup` · `/api/login` · `/api/logout` · `/api/change-password` |
| GET | `/api/health` · `/api/setup-needed` · `/api/me` (incluye `ai_enabled`) · `/api/settings` |
| GET | `/api/dashboard` (Home: módulos + insignias) · `/api/search?q=` (buscador global) |
| GET/POST | `/api/home-order` (orden de iconos del Home, por usuario+empresa) |
| GET/POST | `/api/company-logo` (logo de la empresa, admin) |
| POST | `/api/switch-company` · `/api/track` (eventos de la landing) |
| GET | `/api/modules` (instalados, con estado) · POST `/api/modules/<id>/toggle` (admin) |
| GET/POST/PATCH | `/api/users` (solo admin de su empresa; el súper ve todas) |
| GET/POST/... | `/api/super/*` (plataforma: empresas, planes, estadísticas; solo súper-admin) |
| * | `/erp/api/ai/*` (asistente IA del núcleo) y `/erp/api/modules/<id>/*` (rutas de cada módulo) |
| GET | `/` (landing pública) · `/erp/` (ERP: login/Home) · `/erp/modules/<id>/` (página de cada módulo) |

## Core: seguridad y operación

- **Sesiones:** cookie HttpOnly + SameSite=Lax (Secure con `COOKIE_SECURE=1`
  detrás de HTTPS), sliding 30 días, claves PBKDF2 (600k) con mínimo de 8
  caracteres y throttle de login (10 fallos/10 min por IP+usuario).
- **Headers:** CSP, `nosniff`, anti-frame, referrer estricto, permisos
  mínimos (cámara solo propia) en toda respuesta; anti-CSRF por chequeo de
  `Origin` en mutaciones. Scripts externos de CDN permitidos están
  enumerados en la CSP del núcleo (`ERP_CSP_EXTRA` para ampliarla).
- **Robustez:** keep-alive HTTP/1.1, timeout de socket 30 s, `busy_timeout`
  SQLite, envoltorio anti-crash por ruta (un error devuelve 500 JSON, no
  corta la conexión), setup atómico y healthcheck de Docker
  (`/erp/api/health` cada 30 s). Log de acceso con `ERP_LOG=1`.
- **UX:** palette `Ctrl/Cmd+K` (módulos y atajos), banner sin conexión,
  skeleton en el Home, foco visible global, botón de instalación PWA
  cuando el navegador lo ofrece, y retorno al login si la sesión expira.
- **Pruebas:** CI (`.github/workflows/ci.yml`) corre 4 suites sobre copias
  temporales del árbol (nunca sobre las BDs vivas): `tests/smoke.py` (núcleo
  y módulos), `tests/impuestos606.py` (flujo 606 completo + golden de
  exportación), `tests/tenant_isolation.py` (aislamiento entre empresas) y
  `tests/vacation_fifo.py` (vacaciones de Nómina).
- **Modelo de confianza:** los módulos son código del propio servidor
  (se cargan con `importlib`): instalar un módulo = confiar en su código,
  igual que un plugin de WordPress. El aislamiento real es de datos
  (prefijos de tablas), rutas (`/erp/api/modules/<id>/`) y activación.

## IA del núcleo

En **Cuenta → Inteligencia artificial** (solo administradores) eliges el
proveedor (OpenAI, Anthropic, Gemini, OpenRouter u Ollama local), pegas tu
API key — se guarda solo en el servidor y nunca viaja al navegador — y
activas el asistente. También puedes inyectarla con la variable de entorno
`ERP_AI_API_KEY` (y bases alternas `ERP_AI_<PROVEEDOR>_BASE`, útil para
Ollama o pruebas).

El chat (💬 en la barra superior, icono 🤖 en el Home) usa **herramientas**:
el núcleo expone `erp_resumen`, `erp_usuarios` (admin) y activar/desactivar
módulos; cada módulo registra las suyas en `register()` devolviendo
`"tools"` (ver `modules/_template/`). Las de lectura se ejecutan al instante;
las de escritura/destructivas **se detienen y piden confirmación en el chat**
(token de un solo uso, 10 min). Todo queda en el log del servidor con el
usuario que ejecutó la acción.

## Notas

- Sirve por HTTP en tu red local/VPN.
- Los usuarios de una empresa comparten los datos de su empresa; las
  empresas no se ven entre sí.
- Backups cifrados, restauración verificada, programación con alertas y
  retención de eventos: ver la sección «Backups, restauración y retención»
  más abajo (operación con `scripts/backup.py`).
- Organización multi-sucursal (Cuenta → Organización): sucursales, almacenes
  y ubicaciones con permisos por usuario validados en el backend. Por ahora
  Gastos, Nómina e Impuestos (y los módulos legados) operan con alcance de
  empresa completa; solo Inventario aplica ya el alcance operativo por
  almacén, y la integración del resto es posterior. Los
  **contactos** (clientes/proveedores únicos con roles, direcciones,
  personas y perfil fiscal de terceros) son un **módulo principal propio**
  (`modules/contactos/`, visible en el Home y sobre el Design System), no una
  sección de Cuenta; el **perfil fiscal de la propia empresa** sí vive en
  Cuenta (Configuración empresarial). Gastos resuelve proveedores contra
  contactos sin cambiar el texto histórico de sus gastos. El **catálogo de
  productos y servicios** (categorías, variantes, unidades con conversiones
  exactas, listas y precios por variante con vigencia, imagen principal y
  galería) es otro módulo principal
  (`modules/productos/`; ver `docs/PRODUCTS.md`), y el **inventario
  centralizado por almacén y ubicación** es un módulo principal
  independiente (`modules/inventario/`; ver `docs/INVENTORY.md`) con
  movimientos inmutables, saldos reconstruibles por ubicación,
  transferencias multi-línea atómicas con borrador/confirmación, reservas
  por ubicación, conteos con control de movimientos posteriores y política
  configurable de inventario negativo, integrado con los accesos por
  almacén de Organización.
  Ventas/compras/finanzas quedan para etapas posteriores.
- Detrás de HTTPS, activa `COOKIE_SECURE=1` en el servicio (sin HTTPS no lo
  actives: la cookie no viajaría por HTTP).
- Respaldo completo manual: copia `erp.db` (central) + `tenants/` (una BD por
  empresa) + `uploads/` (logos e imágenes de productos por empresa) +
  `modules/*/uploads/` (archivos por empresa dentro de cada módulo).

## Backups, restauración y retención

Un respaldo solo vale si se verifica y se restaura. Todo lo opera
`scripts/backup.py` (dependencias fijadas en `requirements.txt` y en el Dockerfile: `cryptography==45.0.7` y `pillow==11.3.0`, esta última para validar/decodificar imágenes JPG/PNG/WebP de Productos):

- **Formato v2 (actual):** AES-256-GCM (clave 256 bits, nonce aleatorio de
  96 bits por respaldo, tag de 128 bits) con PBKDF2-HMAC-SHA256 (600 000
  iteraciones, salt aleatorio de 16 bytes). La cabecera (versión, algoritmo,
  KDF y parámetros, salt, nonce) va autenticada como AAD: manipular
  cabecera, nonce, tag o cualquier byte se detecta antes de extraer nada.
  La contraseña sale **solo** de `ERP_BACKUP_PASSPHRASE` en el entorno:
  si falta, el backup cifrado falla explícitamente (nunca se genera una
  clave silenciosa). `--no-encrypt` queda solo para desarrollo/pruebas.
- **Legacy CBC:** los `.enc` antiguos de `openssl enc -aes-256-cbc` solo se
  *leen* con confirmación explícita (`--allow-legacy-cbc`); nunca se generan
  nuevos y el resultado se marca legacy/no autenticado (sus sha256 de
  manifiesto se comprueban, pero no prueban autenticidad frente a quien
  pueda rehacer el manifiesto y el archivo a la vez).

```bash
# Manual (diario recomendado):
ERP_BACKUP_PASSPHRASE='...' python3 scripts/backup.py backup --dir /ruta/backups --keep 7
# Verificar sin tocar nada instalado:
ERP_BACKUP_PASSPHRASE='...' python3 scripts/backup.py verify /ruta/backups/erp-YYYYMMDD-HHMMSS.tar.gz.aesgcm
# Restaurar (servicio DETENIDO; imprime el resultado como JSON):
ERP_BACKUP_PASSPHRASE='...' python3 scripts/backup.py restore /ruta/backups/erp-....aesgcm \
    --confirm-stop --admin tu-nombre   # --confirm-stop obligatorio sobre el ERP real
```

- **Restauración segura:** descifra en temporal, extrae con protecciones
  anti-traversal/symlinks/duplicados/tamaños, verifica manifiesto sha256 y
  cada SQLite (`integrity_check` + `foreign_key_check`), crea un
  pre-backup del estado actual y sustituye por unidades; si algo falla a
  mitad, **revierte** al estado anterior desde ese pre-backup (un fallo de
  restauración multi-archivo no es atómico en sentido estricto: el
  pre-backup se conserva si el rollback también fallara, para recuperación
  manual). Un archivo manipulado o con clave errónea no restaura nada.
- **Programado y alertas:** `scheduled` ejecuta el backup, **verifica el
  archivo generado**, rota (conserva los N recientes y jamás borra el más
  reciente), aplica la retención y alerta por webhook
  (`ERP_BACKUP_WEBHOOK_URL`, POST JSON) y/o SMTP
  (`ERP_BACKUP_SMTP_HOST/PORT/FROM/TO`) ante éxito, fallo, ausencia de
  ejecuciones dentro de `ERP_BACKUP_MAX_AGE_HOURS` (defecto 36 h) o
  ejecuciones concurrentes (lock propio, sale con código 3). El resultado
  final distingue `backup_success` de `notification_success` (JSON) y sale
  con código **4** si el backup fue bien pero la notificación falló — o si
  no hay **ningún** canal configurado, que jamás se presenta como
  notificaciones operativas. Ejemplos en
  `deploy/` (crontab vía `docker compose exec` y timer systemd).
- **Retención de eventos:** `events` 90 días y `audit_events` 365 días
  (configurables: `ERP_EVENTS_RETENTION_DAYS`, `ERP_AUDIT_RETENTION_DAYS`;
  valores inválidos o por debajo del mínimo se ignoran con aviso, nunca se
  configura a cero por accidente), por lotes al arrancar el servidor y con
  `backup.py retention`. El `audit_outbox` de cada tenant **nunca** se
  purga: guarda eventos aún por entregar a la central.
- **Claves:** conserva `ERP_BACKUP_PASSPHRASE` fuera del servidor (copia en
  un gestor de secretos/papel sellado): sin ella los respaldos v2 no se
  pueden leer, y no hay recuperación posible. Rotación: genera los
  respaldos nuevos con la contraseña nueva (los viejos siguen legibles con
  la anterior) y conserva cada contraseña mientras exista un respaldo
  cifrado con ella. `ERP_BACKUP_HMAC_KEY` es el secreto HMAC de los
  respaldos 606 de Impuestos (o el setting `impuestos_backup.hmac_secret`
  del tenant, si ya existía uno): sin secreto no hay exportación firmada y
  un respaldo firmado sin secreto disponible se rechaza.
- **Prueba periódica de restauración (obligatoria):** al menos mensual,
  restaura el último backup en una raíz temporal
  (`restore --target /tmp/prueba-restauracion`) y verifica filas e
  `integrity_check`/`foreign_key_check` de central y tenants. Guarda
  también una copia de los respaldos **fuera** del servidor principal: el
  disco local no protege ante pérdida del equipo.

## Documentación

- `docs/ARCHITECTURE.md` — arquitectura real y objetivo (Core SaaS, tenant, monolito modular).
- `docs/DESIGN_SYSTEM.md` — sistema de diseño del Core: tokens v2, arquitectura, inventario con decisiones, catálogo de 40 componentes, APIs y reglas para módulos nuevos (laboratorio interactivo en `/ui-kit`, solo administradores de tenant o plataforma). Evidencia de pruebas en `docs/UI_KIT_TEST_REPORT.md` y `docs/ui-kit-evidence/`; auditoría final de arquitectura, APIs, accesibilidad y CI en `docs/UI_KIT_FINAL_AUDIT.md`.
- `docs/CORE_DOMAIN_MODEL.md` — modelo de dominio central (organización, contactos, productos, inventario, ventas, fiscal, compras, finanzas). Diseño aprobado; organización (Etapa 2), contactos (Etapa 3), catálogo de productos (Etapa 4) e inventario (Etapa 5, core v9, fusionado a `development` en `029f95a`) ya implementados; Ventas (Etapa 6, core v10) está en la rama `foundation/sales-billing-domain` pendiente de revisión/fusión; compras y el resto de finanzas llegan por etapas.
- `docs/PRODUCTS.md` — contrato de la Etapa 4: entidades (incl. imagen principal/galería), migración core v7, API `/api/products/*`, módulo Productos, decisiones, pruebas y alcance fuera (inventario/ventas).
- `docs/INVENTORY.md` — contrato de la Etapa 5: entidades de inventario por almacén y ubicación, migración core v9 (v8→v9 no destructiva), reglas de movimientos/saldos por bucket/reservas/transferencias con líneas/conteos con integridad temporal/política negativa por tenant, API `/api/inventory/*`, módulo Inventario, decisiones de auditoría, pruebas y alcance fuera (compras/ventas/valorización).
- `docs/SALES.md` — contrato de la Etapa 6: entidades de ventas/facturación/cobros/secuencias fiscales, capa financiera mínima 1:1, migración core v10 (v9→v10 no destructiva), API `/api/sales/*`, módulo Ventas, decisiones, pruebas y alcance fuera (DGII/e-CF real y contabilidad).
- `docs/MIGRATION_PLAN.md` — etapas de evolución, riesgos y criterios de salida.
- `docs/TECHNICAL_AUDIT.md` — auditoría técnica (hallazgos, severidad y recomendaciones).
- `docs/AGENT_DEVELOPMENT_RULES.md` — reglas obligatorias de desarrollo (contrato de módulos, persistencia, autorización, pruebas).
- `docs/IMPUESTOS_606_PLAN.md` — plan histórico del submódulo 606 (ya implementado; conservar como registro).
