# Arquitectura y migración del ERP

Documento de referencia del estado actual (`main`) y del camino recorrido
para llegar aquí. Pensado para quien retome el proyecto (o lo migre a otro
servidor) sin leer todo el historial de commits.

## 1. Vista general

ERP SaaS multi-empresa, **sin frameworks ni paso de compilación**:
Python (solo biblioteca estándar) + SQLite + HTML/CSS/JS vainilla.
Un solo proceso sirve todo (`server.py`, puerto 80 en el contenedor,
8088 en el host vía `docker-compose.yml`, volumen `. :/app`).

### URL públicas

| Ruta | Qué es |
|---|---|
| `/` | Landing pública del SaaS (`landing/`): «Próximamente» + acceso al ERP. Registra visitas y clics (`events`). |
| `/erp/` | El ERP: login, Home (launcher de módulos), Cuenta, buscador Ctrl+K y chat IA. API en `/erp/api/...` (también se acepta sin prefijo por compatibilidad). |
| `/erp/modules/<id>/` | Página de cada módulo. API en `/erp/api/modules/<id>/...`. |
| `/super/` | **Panel de la plataforma** (solo súper-admin): empresas, planes, suscripciones y métricas SaaS. API en `/api/super/...` y `/api/companies`. |
| `/erp/api/health` | Healthcheck de Docker. |

Las apps originales (Gastos 8086, 606 8087, Nóminapp 8085) **no se tocan**:
el ERP es independiente y solo lee de ellas al importar datos.

## 2. Núcleo y módulos (estilo WordPress)

- `server.py` — núcleo: autenticación/sesiones, usuarios, empresas,
  ajustes por empresa, descubrimiento de módulos, IA (proveedores +
  herramientas), buscador global, serving estático y de la landing/`/super/`.
- `app/` — frontend del núcleo (login, Home, Cuenta, chat IA flotante).
- `modules/<id>/` — cada módulo es independiente:
  - `module.json` — manifiesto (`id`, `name`, `version`, `entry`, `app_dir`, `icon`, `shortcuts`, `order`).
  - `module.py` — `register(ctx)` devuelve `init_db`, `routes`, `dashboard`, `tools` (IA) y `search` (Ctrl+K), todos opcionales salvo rutas.
  - `app/` — página propia servida en `/erp/modules/<id>/` con la **misma cookie de sesión** del núcleo.
- Al arrancar, el núcleo escanea `modules/*` (ignora `_template`), carga
  cada módulo válido y lo registra **activado por defecto por empresa**.
  Activar/desactivar se hace en Cuenta → Módulos instalados, sin reiniciar:
  desactivado, su API y página responden 404 y desaparece del Home/buscador/IA.
- Para crear un módulo: copiar `modules/_template/`, renombrar y seguir el
  contrato documentado en su `module.py`/`README.md`.
- Módulos actuales: **gastos** y **nomina** (ver sus carpetas; cada uno con
  tablas prefijadas `exp_*` / `pay_*`).

### Contrato que el núcleo pasa a cada módulo

- `h.db()` — conexión SQLite a la **BD del tenant de la sesión**.
- `h.json()`, `h.body()`, `h.require_auth()`, `h.require_admin()`, `h.setting()/set_setting()`, `h.send_bytes()`, `h.serve_photo()`.
- `ctx.setting()`, `ctx.logo_bytes()/logo_dataurl()` (logo de la empresa),
  `ctx.tenant_id(conn)` (para archivos por empresa).
- Herramientas IA: `{name, label, description, parameters, handler, admin, destructive}`.
  Las de escritura/destructivas **se detienen y piden confirmación en el chat** (token de un solo uso, 10 min).

## 3. Multitenencia (una BD por empresa)

Decisión clave, tomada antes de crecer el catálogo de módulos:

- **Base central `erp.db`**: solo plataforma — `companies`, `users`
  (con `company_id` e `is_super`), `sessions`, `plans`, `subscriptions`, `events`.
- **Una BD por empresa `tenants/<company_id>.db`**: ajustes (empresa, moneda,
  logo, IA), `installed_modules` (activación por empresa) e IA, y **las tablas
  de cada módulo**. Al crear una empresa se crea su BD y se ejecuta el
  `init_db` de cada módulo en ella.
- **Archivos por empresa**: logo en `uploads/<company_id>/`; fotos de módulo
  en `modules/<modulo>/uploads/<company_id>/` (Gastos verifica además que el
  archivo pertenezca a un gasto de esa empresa).
- **Aislamiento**: un admin de empresa solo ve usuarios y datos de su empresa;
  activar módulos, cambiar ajustes o IA afecta solo a su empresa. El
  **súper-admin** (`is_super`, el del setup inicial) gestiona empresas/planes
  en `/super/` y nunca queda bloqueado por suscripciones.
- **Login global por `username`** (una cuenta = una empresa, salvo el
  súper-admin). Si mañana se quiere login por subdominio/email, solo cambia
  el paso de login: la sesión ya lleva la empresa en contexto
  (`_LOCAL.company_id`, limpio por petición en `_guarded`).

### Suscripciones y planes (SaaS)

- Planes sembrados: Básico RD$0/3 usuarios, Pro RD$2,000/25, Empresa
  RD$5,000/ilimitado (precios editables en `/super/`).
- Empresa nueva → **trial de 14 días** (plan Pro por defecto). Estados:
  `trial`, `active`, `past_due`, `canceled`, `expired`; la más reciente manda.
- Si la prueba/periodo vence o se cancela, la empresa no puede entrar
  (403 con mensaje claro); el límite de usuarios del plan se aplica al
  crear usuarios. La empresa migrada (ADVIBOARD/`co_default`) quedó con
  plan Empresa activo sin vencimiento para no bloquear al dueño.
- Métricas en `/super/`: MRR, empresas/usuarios, suscripciones por estado/plan,
  visitas a la landing, clics «Acceder» (`POST /api/track`) y conversiones.

## 4. IA del núcleo

- **Proveedores**: OpenAI, OpenRouter, Ollama, Anthropic y Gemini
  (OpenAI-compatible o nativos), configurables por empresa en Cuenta
  (provider/modelo/API key; `ERP_AI_API_KEY` como override por entorno).
- **Chat flotante** en todo el ERP (núcleo y cada módulo llevan su copia del
  widget): historial **multi-conversación persistido en servidor por usuario**
  (`ai_conversations` en la BD del tenant), buscador de chats y nuevo chat.
- **Herramientas**: las del núcleo (`erp_resumen`, `erp_usuarios`,
  activar/desactivar módulo) + las que registra cada módulo. Lectura inmediata;
  escritura/borrado/admin → tarjeta de confirmación en formato legible.
  Varias acciones en un mensaje se encolan (`pending_actions`) y al confirmar
  la última el turno continúa solo (nota de sistema invisible, tope de 5
  continuaciones por mensaje manual).
- **Buscador Ctrl+K**: módulos + atajos (del manifiesto), **contenido** de cada
  módulo vía su proveedor `search`, acciones del núcleo y «Preguntar a la IA».
- Nómina expone: resumen, empleados, pagos especiales, cálculo de regalía
  (promedio ponderado por contratos, prorrateado), corridas y su detalle,
  agregar horas/descuentos/feriados (con confirmación), crear corridas y
  marcar pagadas. Gastos expone: resumen, gastos recientes y crear gasto.

## 5. Nómina: modelo de negocio actual

- **Corridas de pago** (`pay_periods` con `tipo`): por defecto `nomina`
  (quincena, con `year/month/half` único) o especiales (`regalia`,
  `bonificacion`, `gratificacion`, `otro`, con `titulo` y `fecha`), listadas
  juntas en la pestaña **Nóminas** con el mismo detalle, menús Exportar
  (CSV, BHD, PDF general) y Acciones (marcar pagada/reabrir, agregar pago,
  eliminar), y volante individual por empleado.
- **Contratos** (`pay_contracts`): el vigente (inicio más reciente ya iniciado
  al cierre del periodo) determina **salario y puesto** en cálculos, PDFs,
  lista, buscador e IA. Sin contratos manda el salario/puesto base del
  empleado. La tarjeta de empleado y los volantes **no muestran el cargo**.
- **Regalía de Navidad**: promedio salarial del año ponderado por tiempo
  según contratos (`salary_year`), prorrateado si el ingreso fue en el año
  (ingreso a mitad de año ⇒ fracción `días/365`). Deduplicada por empleado/año;
  la masiva adopta pagos sueltos del año en vez de duplicarlos.
- **PDFs idénticos a la quincena**: volante 80mm con logo (mismo builder;
  la especial omite «SUELDO FIJO» y el prefijo `DESC:`) y PDF general apaisado.

## 6. Migración (así llegamos hasta aquí — y cómo repetirla)

1. **Monolito inicial**: un solo ERP con Gastos + 606 + Nómina embebidos en
   `erp.db`, UI en una sola página. Se descartó: se rehízo como núcleo +
   módulos.
2. **Core + módulos**: descubrimiento desde `modules/*/module.json`,
   `init_db` por módulo, instalación automática activada por defecto,
   sesión compartida por cookie. Datos reales copiados **solo lectura**
   desde las apps originales con `import_existing.py` (Gastos por defecto;
   `--nomina-vacations` y `--nomina-contracts` desde el snapshot JSON de
   Nóminapp, mapeando empleados por id → cédula → nombre). Las tablas
   `f606_*` de la etapa monolito quedaron dormidas en la central, sin código.
3. **Multitenencia**: `migrate_legacy_tenant()` al arrancar copia y **verifica
   por conteos** cada tabla del tenant a `tenants/co_default.db` (FK
   desactivado durante la copia por el orden alfabético), asigna usuarios a
   esa empresa, promueve al primer admin a súper-admin y solo entonces borra
   las tablas viejas de la central. Es idempotente y no borra nada si la copia
   no coincide. El logo se copia a `uploads/co_default/`.
4. **`pay_periods.tipo`**: migración en el `init_db` de Nómina que recrea la
   tabla (con `legacy_alter_table`) y repone la unicidad de quincena como
   índice parcial `WHERE tipo='nomina'`.
5. **Ajustes de esquema posteriores**: `ALTER TABLE ... ADD COLUMN` idempotente
   en `init_db` (p. ej. `pay_special_payments.period_id`) o tablas nuevas con
   `CREATE TABLE IF NOT EXISTS`. Nunca se editan BDs a mano en producción.

### Para mover esto a otro servidor

```bash
cd /srv/docker/erp
docker compose up -d            # o: python3 server.py (PORT=80 por defecto)
python3 tests/smoke.py          # humo completo en temporal
```

- Respaldo completo: `erp.db` (central) + `tenants/` (una BD por empresa) +
  `uploads/` (logos por empresa) + `modules/*/uploads/` (archivos por empresa).
  Respaldar **todo junto y en ese orden**; el central sin los tenants deja
  cuentas sin datos.
- Al arrancar en un destino nuevo: si la central aún es monolito,
  la migración del punto 3 corre sola; si ya está migrada, se usan tal cual
  los archivos copiados.
- Variables útiles: `PORT`, `ERP_AI_API_KEY`, `ERP_AI_<PROVEEDOR>_BASE`,
  `COOKIE_SECURE=1` tras HTTPS, `ERP_LOG=1` (log de acceso), `ERP_CSP_EXTRA`.

## 7. Seguridad y operación (resumen)

- CSP y headers de seguridad en toda respuesta; anti-CSRF por `Origin` en
  mutaciones; timeout de socket 30s; envoltorios anti-crash (500 JSON).
- Claves PBKDF2 (200k), mínimo 8 caracteres, throttle de login
  (10 intentos/10 min por IP+usuario), setup atómico de un solo admin.
- Sesiones de 30 días en la central; empresa desactivada o suscripción
  vencida/cancelada bloquea el acceso de sus usuarios (salvo súper-admin).
- Healthcheck de Docker a `/erp/api/health` cada 30s.
- Frontend JS compatible con Node 12 en chequeos: evitar `??` y `?.`.

## 8. Archivos clave

| Archivo | Rol |
|---|---|
| `server.py` | Núcleo completo (auth, descubrimiento, IA, SaaS). |
| `app/` | Frontend del núcleo (login/Home/Cuenta/chat). |
| `landing/` | Landing pública de la raíz. |
| `super/` | Panel de plataforma SaaS (`/super/`). |
| `modules/gastos/` · `modules/nomina/` | Módulos de negocio. |
| `modules/_template/` | Plantilla + kit UI/contrato para módulos nuevos. |
| `import_existing.py` | Importación solo-lectura desde las apps originales. |
| `tests/smoke.py` | Suite de humo reproducible (`python3 tests/smoke.py`). |
