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
│   ├── _common/           # utilidades compartidas (se ignora al descubrir)
│   ├── gastos/            # gastos reembolsables con foto
│   ├── nomina/            # empleados, quincenas, vacaciones
│   └── impuestos/         # submódulo 606 (compras DGII)
│       ├── module.json    # manifiesto: id, nombre, versión, entry, icono, orden, shortcuts
│       ├── module.py      # register(ctx): rutas API + init_db/migraciones + dashboard/tools/search
│       ├── uploads/       # archivos del módulo (fotos de facturas, por empresa)
│       └── app/           # página propia: index.html, script.js, style.css, icon-512.png
├── super/                 # Panel de la plataforma SaaS (/super/, solo súper-admin)
├── tenants/               # una BD SQLite por empresa (no versionado)
├── uploads/               # logo por empresa (uploads/<company_id>/)
├── scripts/               # backup.py (respaldo cifrado de todo el sistema)
├── tests/                 # suites de CI: smoke, impuestos606, tenant_isolation, vacation_fifo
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
   `docs/OPENCODE_DEVELOPMENT_RULES.md`.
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
- **Archivos por empresa:** logo en `uploads/<company_id>/` y fotos de
  módulo en `modules/<modulo>/uploads/<company_id>/` (usa
  `ctx.tenant_id(conn)` en módulos nuevos).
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
- Respaldo cifrado automatizable: `ERP_BACKUP_PASSPHRASE='...' python3 scripts/backup.py`
  (copia consistente de la central + todos los tenants + uploads, manifiesto con
  sha256, AES-256 y rotación; ver el docstring del script para restaurar).
- Detrás de HTTPS, activa `COOKIE_SECURE=1` en el servicio (sin HTTPS no lo
  actives: la cookie no viajaría por HTTP).
- Respaldo completo manual: copia `erp.db` (central) + `tenants/` (una BD por
  empresa) + `uploads/` (logos por empresa) + `modules/*/uploads/`
  (archivos por empresa dentro de cada módulo).

## Documentación

- `docs/ARCHITECTURE.md` — arquitectura real y objetivo (Core SaaS, tenant, monolito modular).
- `docs/CORE_DOMAIN_MODEL.md` — modelo de dominio central (organización, contactos, productos, inventario, ventas, fiscal, compras, finanzas). Diseño; aún sin implementar.
- `docs/MIGRATION_PLAN.md` — etapas de evolución, riesgos y criterios de salida.
- `docs/TECHNICAL_AUDIT.md` — auditoría técnica (hallazgos, severidad y recomendaciones).
- `docs/OPENCODE_DEVELOPMENT_RULES.md` — reglas obligatorias de desarrollo (contrato de módulos, persistencia, autorización, pruebas).
- `docs/IMPUESTOS_606_PLAN.md` — plan histórico del submódulo 606 (ya implementado; conservar como registro).
