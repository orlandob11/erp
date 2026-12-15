# Módulo Impuestos — Submódulo 606 (plan de implementación)

> Análisis de la app original `606-v2` (rama `multiusuario-sync-conflictos`,
> 139 commits, snapshot al 2026-12-13) y plan para construir el módulo
> **`impuestos`** del ERP con su primer submódulo **`606`**, conservando
> tablas, formularios, reportes, funciones y escaneo móvil ya mejorados.
>
> Estado: **implementado** en la rama `feat/impuestos-606` (F0–F4):
> modulo `modules/impuestos/` activo en el ERP, datos reales importados
> (10 reportes / 761 facturas con sumas verificadas) y exportacion TXT
> byte-identica a la app original (suite `tests/impuestos606.py`).

## 1. Resumen ejecutivo

- **Destino**: `modules/impuestos/` — un solo módulo ERP (contrato normal:
  manifiesto, backend, página, herramientas IA, buscador) cuya página tendrá
  pestañas internas por tipo de declaración. Primera pestaña: **606**
  (compras DGII). Futuras: 607, 608, IT-1, etc., como secciones nuevas sin
  tocar el núcleo.
- **Datos**: se conservan **las mismas tablas** `f606_invoices` /
  `f606_reports` ya existentes en el ERP (hoy dormidas en la central tras la
  multitenencia): mismo DDL, mismas columnas. El módulo las crea **en la BD
  del tenant** (`init_db`) y se importan los datos reales desde el snapshot
  de la app original (10 reportes, **761 facturas**).
- **Multi-tenancy: NO se porta** de la app original. La capa de
  empresas/usuarios/invitaciones/planes/sesiones **la pone el ERP**
  (membresías por correo, BD por empresa, suscripciones en `/super/`,
  sesión compartida con CSRF/throttle/auditoría). El módulo entra como
  cualquier otro: `h.db()` del tenant, `require_auth`, activación por
  empresa. Nada de `companies`/`users`/`invites`/`sessions_auth` propios.
- **Modelo de datos**: la app original guarda todo en un JSON `snapshot` por
  empresa sincronizado desde el cliente. En el ERP eso se convierte a
  **relacional por tenant** (como Gastos/Nómina): servidor autoritativo.
  Las funciones de colaboración se portan adaptadas: guardarraíl **409 por
  `updated_at`** (la columna ya existe — sin cambios de esquema), merge por
  entidad al recargar, **SSE de operaciones** para co-edición en vivo y
  escaneo remoto, y **cola offline** en cliente con flush al reconectar.
- **Alcance de esta fase**: paridad funcional completa con 606-v2 — todas
  sus funciones (CRUD de reportes/facturas con sus validaciones,
  escaneo QR (local y remoto por móvil emparejado), consulta DGII por URL,
  importación TXT/CSV, exportación TXT/CSV/XLSX byte-compatible, edición
  masiva, búsqueda, colaboración en vivo por enlace (SSE + guardarraíl 409),
  PWA y cola offline, herramientas IA y buscador Ctrl+K.

## 2. Lo que hace hoy la app original (inventario verificado)

### 2.1 Arquitectura actual

- `server.py` (1,435 líneas, stdlib): auth por cookies, empresas/usuarios/
  invitaciones, **snapshot JSON por empresa** (`snapshots.value`) con
  guardarraíl de concurrencia **409 + merge por entidad** en el cliente,
  sesiones móviles de escaneo y sesiones de edición compartida por **SSE**,
  proxy a la DGII (`dgii_fetch`), y estáticos.
- `index.html` (511) + `script.js` (4,812) + `style.css` (510): SPA con
  vistas Login/Setup, Facturas, Reportes, Escaneo móvil, Ajustes, Invitación.
- Tablas server: `companies`, `users`, `snapshots`, `sessions_auth`,
  `invites` (+ planes en código: `PLANS`, `normalize_plan`, `plan_max_users`).
- Snapshot: `{reports[], currentId, taxId, settings}`; cada reporte
  `{id, period (AAAAMM), name, createdAt, records[]}`; settings:
  `{allowPastDates, allowedNcfPrefixes: "E31,B01,E34,E41,E43", retencionPct: 30}`.
- Datos reales al 2026-12-13: **1 empresa, 2 usuarios, 10 reportes
  (202601–202610), 761 facturas** — coincide con las 761/11 filas dormidas
  de `f606_*` en la central del ERP (import de la era monolito).

### 2.2 Campos de factura (unión de los 23 presentes en datos reales)

`id`, `encf`, `rncEmisor`, `rncComprador`, `fechaEmision` (DD/MM/AAAA),
`montoTotal`, `itbis`, `subtotal`, `exento`, `fechaFirma`, `codigoSeguridad`,
`escaneadoEn`, `sourceUrl`, `tipoId` (`1. RNC` / `2. Cédula`…),
`tipoBienServicio` (`01-GASTOS DE PERSONAL` … `07-GASTOS FINANCIEROS`),
`montoServicios`, `formaPago` (`01 - EFECTIVO` …), y opcionales según el
registro: `montoBienes`, `ncfModificado`, `isc`, `otrosImpuestos`,
`propinaLegal`, `itbisRetenido`, `itbisProporcional`, `itbisCosto`,
`itbisPercibido`, `tipoRetencionIsr`, `montoRetencionRenta`, `isrPercibido`.

### 2.3 Tablas ERP a conservar tal cual (`f606_*`, 31 + 6 columnas)

`f606_reports(id, period, name, created_by, created_at, updated_at)`.
`f606_invoices(id, report_id, encf, rnc_emisor, rnc_comprador, fecha,
monto_total_cents, itbis_cents, subtotal_cents, exento, monto_servicios_cents,
monto_bienes_cents, fecha_firma, codigo_seguridad, tipo_id, tipo_bien,
forma_pago, ncf_modificado, itbis_retenido_cents, itbis_proporcional_cents,
itbis_costo_cents, itbis_percibido_cents, isc_cents, otros_impuestos_cents,
propina_cents, tipo_retencion_isr, monto_retencion_cents, isr_percibido_cents,
created_at, updated_at)`.
Mapeo snapshot→tabla: montos a centavos (redondeo half-up), `fechaEmision`
DD/MM/AAAA → ISO `fecha` (la central ya lo tiene así: `2026-01-17`),
`exento` bool→0/1, catálogos tal cual (texto con código). El importador
recalcula y verifica conteos/sumas contra el snapshot antes de dar por
buena la migración.

### 2.4 Funcionalidades (por grupo)

> **No se porta (lo provee el ERP):** `companies`, `users`, `invites`,
> planes, `sessions_auth`, login con selector de empresa y el almacenamiento
> en `snapshots`. En el ERP eso es núcleo (membresías) + BD por tenant.

**Auth y multiusuario (solo como referencia de lo que el ERP ya cubre)**
- Setup, login **con selector de empresa cuando el correo existe en varias**
  (`696a262`), logout, cambio de clave, invitaciones por código
  (`/api/invites`, `/api/invite/accept`), planes con límite de usuarios.
- Sesión compartida de edición por enlace (`/api/share/*` + SSE: crear,
  unirse, ops en vivo, expulsar, salir, cerrar; lista de conectados) y
  guardarraíl **409 con merge por entidad** al guardar snapshot
  (`bb8fa4c`); la rama actual ya es `multiusuario-sync-conflictos`.

**Captura de facturas**
- Formulario manual en fila editable tipo tabla (subtotal auto-balanceado:
  total = base + ITBIS + ISC + otros; `exento` pone ITBIS en 0 y sincroniza).
- Dropdowns DGII: TipoId, TipoBienes/Servicios (`01`–`07`), FormaPago
  (`01`–`04`+), TipoRetenciónISR; retención calculada con `%` configurable
  (`retencionPct`, default 30) y `montoRetencionRenta` requerido al elegir
  tipo (`aa6e7f2`, `f2da6e7` exporta 0.00 si vacío).
- Validaciones: e-NCF **único entre reportes**, prefijos permitidos
  (`allowedNcfPrefixes`), fecha dentro del periodo (salvo
  `allowPastDates`), periodo futuro rechazado, RNC emisor de 9/11 dígitos
  sin scroll horizontal.
- **Reglas RNC condicionales** (`checkRncRule`, `168e542`/`a5cf346`):
  E41 pide cédula si falta o coincide con el RNC de la empresa; E43 permite
  el RNC de la empresa; otros casos bloquean usarse como emisor (con aviso
  amarillo al teclear). En QR escaneado la restricción se retiró (`9f5cb3f`).
- Edición: Enter guarda, errores inline en rojo manteniendo el modo
  edición abierto, `autoFill` de fecha al guardar, aviso de duplicado con
  confirmación; **edición masiva** de campos extra (muestra multi-valores
  en campos distintos, aplica solo lo editado, undo toast — `3375403`).
- Selección múltiple con **Shift+click** por rango, barra de acciones en
  lote, deshacer (undo toast) en borrados, menú de acciones unificado por
  factura (`d4c4510`) y menú vertical móvil en Mis Reportes
  (Ver / Exportar TXT-Excel / Eliminar — `ddd5964`).

**Escaneo (móvil)**
- **QR con cámara local**: `BarcodeDetector` nativo del sistema con
  fallback **jsQR** (CDN) + inversión/binarización para QR desgastados;
  tap-to-focus, toggle de flash, beep y vibración; shortcuts PWA
  «Nueva factura» y «Escanear QR».
- **URL de consulta DGII**: pegar la URL del timbre e-CF
  (`ecf.dgii.gov.do/ecf/ConsultaTimbre?...`) → se parsean los parámetros y
  se autocompletan los campos; la consulta al portal va por el **proxy del
  servidor** (`/api/dgii-proxy`, host fijo `ecf.dgii.gov.do`, sin seguir
  redirects) para evitar CORS.
- **Escaneo remoto emparejado**: la pantalla grande crea una sesión
  (`/api/session/create`) y muestra un **QR de emparejamiento**; el móvil
  abre la vista de escaneo, enfoca el QR y empuja cada factura escaneada
  (`/api/session/<id>/scan`); la pantalla lo recibe en vivo por **SSE**
  (`/api/session/<id>/events`) con limpieza de sesiones huérfanas
  (`8590a07`, `c7dce6e`).
- **OCR**: existió con Tesseract.js (`a3772db`, `eebcc84`) pero **ya no
  está** en el código actual (0 referencias): fue reemplazado por el flujo
  QR + consulta DGII. Reintroducirlo es decisión aparte (ver §6).

**Reportes y exportaciones**
- Reportes por periodo (`AAAAMM`), historial en URL por reporte
  (`?reporte=`), crear desde el masthead, renombrar/editar.
- **Exportar 606 TXT/CSV/Excel** con el formato oficial completo (25
  columnas: RNC, TipoId, TipoBienServicio, NCF, NCF modificado, fechas
  comprobante/pago separadas en `AAAAMM`+`DD`, servicios/bienes/total,
  ITBIS facturado/retenido/proporcional/costo/por adelantar/percibido,
  retención ISR, ISC, otros impuestos, propina, forma de pago), con
  **ceros a la izquierda preservados** como texto en Excel (SheetJS) y
  CSV (`10da3a2`, `a2e656e`); TXT = mismo contenido con extensión `.txt`.
- **Exportar selección** y respaldo completo JSON (export/import backup).

**Importaciones**
- **TXT 606 oficial** (parse por columnas con fechas `AAAAMMDD`; si el RNC
  del archivo no coincide con el de la empresa, pide confirmación).
- **CSV/Excel con mapeo de columnas**: detección de delimitador,
  autoadivinanza de mapping, columnas de **valor fijo personalizado**,
  pegar CSV en textarea, y reglas RNC condicionales aplicadas también al
  importar (`740e294`).

**PWA / offline / UX**
- Instalable (`manifest`, iconos, shortcuts), service worker con caché,
  **modo offline con cola pendiente** sincronizable (`loadPending/
  flushPending`, `af0c2da`), skeletons de carga, búsqueda modal de
  facturas, toasts animados con progreso, dark mode (retirado el toggle
  del header en `0dd0c7d`), configuración dentro de `.wrap` (mismo ancho
  que el resto, back-bar no-sticky).

## 3. Diseño propuesto en el ERP

### 3.1 Estructura

```
modules/impuestos/
  module.json        # id "impuestos", name "Impuestos", order 40, shortcuts 606
  module.py          # register: init_db (f606_* tal cual), rutas /606/, dashboard, tools, search
  app/               # página con pestañas internas (606 activa; resto placeholder)
    index.html       # hub de submódulos al entrar (tarjeta 606 activa; 607/608 proximamente); dentro del 606: primero cards de reportes -> detalle de facturas, con navegacion estilo Nomina (‹ Volver a reportes / ‹ Volver a impuestos); ?seccion=606 abre directo
    script.js        # shell del módulo + submódulo 606
    style.css        # kit ERP (mismo lenguaje visual que Gastos/Nómina)
    icon-512.png     # logo del módulo (el de 606 sirve de base)
```

- Rutas API: `/erp/api/modules/impuestos/606/...` (reportes, registros,
  exportar, importar, dgii-lookup, scan-session). Página en
  `/erp/modules/impuestos/?seccion=606` (deep-links de shortcuts/buscador
  con `?seccion=606&accion=...`).
- **Sin snapshot**: cada guardado es SQL transaccional por tenant (como
  Gastos). La concurrencia la resuelve la BD (PK + UNIQUE e-NCF) y la UI
  recarga al volver; el SSE se conserva **solo** para el empuje de escaneo
  móvil en vivo (registro en memoria del proceso, suficiente porque el ERP
  es un único proceso).

### 3.2 Endpoints (paridad funcional)

| Grupo | Endpoints |
|---|---|
| Reportes | `GET/POST /606/reports`, `PATCH/DELETE /606/reports/<id>` |
| Registros | `GET /606/reports/<id>/records`, `POST`, `PATCH/DELETE /606/records/<id>`, `POST /606/records/bulk` (extras/lote) |
| Exportar | `GET /606/reports/<id>/export?fmt=txt\|csv\|xlsx` (byte-parity con la original) |
| Importar | `POST /606/import/txt`, `POST /606/import/csv` (cliente parsea; servidor valida e inserta con reporte de errores por fila) |
| DGII | `POST /606/dgii-lookup {url\|encf+rnc+fecha}` → proxy con allowlist `ecf.dgii.gov.do/ecf/` |
| Escaneo remoto | `POST /606/scan-session`, `GET /606/scan-session/<id>/events` (SSE), `POST /606/scan-session/<id>/scan`, `DELETE ...` |
| Ajustes | `GET/POST /606/settings` (taxId, allowPastDates, allowedNcfPrefixes, retencionPct — en `settings` del tenant) |
| Colaboración | `POST /606/share` (crear sesión), `GET /606/share/<code>/events` (SSE), `POST /606/share/<code>/op` (broadcast tras mutar), `kick/leave/close`; misma forma que la original, sobre registros REST |
| Offline | Cola en cliente (localStorage) de mutaciones; flush al reconectar contra los mismos endpoints. Sin endpoints nuevos |

### 3.3 Validaciones a portar (todas las de la original)

e-NCF único global (entre reportes), prefijos permitidos, fecha en periodo
(salvo `allowPastDates`), periodo no futuro, subtotal auto-balanceado,
exento ⇒ ITBIS 0, retención ISR: tipo ⇒ monto requerido + cálculo al `%`
configurado, `checkRncRule` (E41/E43/resto) en manual, importación y
edición masiva — **no** al escanear QR. Errores inline por campo en la UI;
el servidor revalida todo (400 con campo).

### 3.4 Formularios y UX

- Fila editable tipo tabla (misma densidad que la original) + formulario
  completo en sheet para captura nueva; dropdowns DGII con los catálogos
  actuales; Enter guarda; selección múltiple Shift+click; barra lote;
  undo toasts; menú ⋮/Acciones por factura y por reporte (móvil: solo ⋮).
- Búsqueda: modal como la original + buscador global Ctrl+K del ERP
  (proveedor `search` del módulo: por e-NCF/RNC → abre 606 filtrado).
- Tema visual del ERP (glass/sheets/chips de Gastos), íconos SVG planos.

### 3.5 Exportación byte-compatible (criterio de aceptación)

- TXT/CSV: mismas 25 columnas, separadores y formatos de la original
  (fechas `AAAAMM`+`DD`, montos `#.00`, ceros a la izquierda como texto).
- XLSX: se escribe con un **writer mínimo stdlib** (zip + XML, celdas
  texto con formato `@` para preservar ceros) — sin SheetJS en servidor;
  la paridad se verifica contra archivos generados por la app original
  sobre el mismo dataset (golden test).
- Import TXT: mismo parser (columnas posicionales del formato oficial,
  fechas `AAAAMMDD`→ISO, `,` decimal tolerado) + confirmación si el RNC
  del archivo difiere del `taxId` de la empresa.

### 3.6 Escaneo móvil (las tres vías, igual que hoy)

1. **Cámara local**: `BarcodeDetector` nativo + fallback jsQR por CDN
   (la CSP del ERP ya permite `cdn.jsdelivr.net`). Requiere contexto
   seguro (HTTPS o localhost), igual que en la original.
2. **URL DGII pegada / lookup**: proxy en servidor con allowlist estricta
   de host+ruta (`ecf.dgii.gov.do/ecf/`), timeout 10s, sin seguir redirects
   — port de `dgii_fetch` a endpoint del módulo (nada de proxy abierto).
3. **Móvil emparejado por QR**: la pantalla crea sesión, muestra QR
   (generado en cliente, sin librería nueva: endpoint con el link y QR
   dibujado en canvas o texto copiable como fallback), el móvil escanea y
   empuja las facturas; la pantalla las recibe por SSE y las agrega al
   reporte destino. Sesiones con expiración y limpieza (como hoy).
- OCR: **no se implementa** (decisión cerrada: el flujo vigente QR + consulta DGII lo cubre).

### 3.7 PWA / offline

- El ERP ya es PWA a nivel núcleo (SW en `/erp/sw.js` vía `app/`); el
  módulo se suma con assets versionados (`?v=`). Shortcuts del manifiesto
  del módulo: «Nueva factura 606» y «Escanear QR» (apuntan a
  `?seccion=606&accion=...`).
- Cola offline de registros (localStorage + flush al reconectar), portada
  en §3.7bis; el escaneo remoto ya requiere red local entre dispositivos.

### 3.7bis Colaboración en vivo y offline (portadas, adaptadas)

- **Conflictos 409**: `PATCH` acepta `base_updated_at`; si el registro cambió
  desde que se cargó, responde **409** con el registro actual y la UI ofrece
  recargar/mezclar por entidad (equivalente al merge de la original, sin
  snapshot). Sin columnas nuevas: se usa el `updated_at` existente.
- **Sesiones compartidas por enlace** (`/api/share/*` de la original): el
  anfitrión crea la sesión (código), los invitados se unen por enlace, la
  presencia (quién está conectado) y las operaciones se difunden por **SSE**
  (`report_changed`, `record_changed`, `record_deleted`, `presence`).
  A diferencia de la original, las ops no llevan el snapshot: llevan el
  `id` y la entidad mutada; cada cliente recarga esa entidad por REST.
  Kick/leave/close igual que hoy. Registro en memoria del proceso (ERP de
  un solo proceso): sesiones vivas o nada, sin persistencia.
- **Escaneo remoto**: es una sesión de colaboración de solo lectura de
  escaneo (mismo mecanismo SSE, canal del reporte destino).
- **Offline**: cola local de mutaciones (crear/editar/borrar registros)
  con flush secuencial al reconectar y manejo de 409 por fila (se reporta
  la fila en conflicto y se ofrece recargar). El SW del módulo cachea
  assets; los datos siempre vienen del servidor al abrir.

### 3.8 IA y buscador (como los demás módulos)

- `dashboard`: insignia = facturas del periodo corriente sin exportar;
  sub = `N factura(s) en {periodo}`.
- Tools: `impuestos_606_resumen` (totales del periodo: facturado, ITBIS,
  retenciones), `impuestos_606_recientes`, `impuestos_606_crear_registro`
  (destructiva, con confirmación), `impuestos_606_buscar` (por e-NCF/RNC).
- `search`: e-NCF/RNC → deep-link a la sección filtrada.

### 3.9 Datos e importación

- `init_db` crea `f606_reports`/`f606_invoices` **con el DDL actual**, en la
  BD del tenant.
- Importador nuevo en `import_existing.py`: `--606` lee el snapshot de
  `../606-v2/606.db` (solo lectura), mapea campos → columnas `f606_*`
  (centavos, fechas ISO), inserta con `INSERT OR IGNORE` por id y verifica
  conteos (10 reportes / 761 facturas) y sumas por reporte contra el
  snapshot. Alternativa de un solo uso: copiar las filas dormidas de la
  central a `tenants/co_default.db` (mismo resultado; se prefiere el
  snapshot por ser la fuente más nueva).
- **No se importan** `companies`, `users`, `invites` ni planes de la app
  original: el tenant destino es el del ERP (las empresas se crean en
  `/super/` y los usuarios por correo/membresías del núcleo). Del snapshot
  solo viajan `reports`, `records` y settings (`taxId` → setting
  `tax_id` del módulo; `allowPastDates`, `allowedNcfPrefixes`,
  `retencionPct`).

### 3.10 Seguridad heredada del ERP (gratis)

Sesión compartida, CSRF explícito, throttle en BD, auditoría (`h.audit`
en exportaciones/borrados/co-edición), aislamiento por tenant (los
escaneos son registros, no archivos; las sesiones de colaboración viven
solo en memoria del proceso y expiran; el proxy DGII es la única salida
externa y va con allowlist), límites de plan del núcleo.

## 4. Fases de implementación (PRs)

| Fase | Entregable | Verificación |
|---|---|---|
| **F0** | Esqueleto `modules/impuestos/` (manifiesto, página con pestaña 606, `init_db` con el DDL `f606_*` idéntico) + importador `--606` con verificación | Tenant nuevo con 10/761 y sumas cuadran; test de aislamiento |
| **F1** | CRUD reportes/registros: formulario fila + sheet, catálogos DGII, validaciones completas (NCF único, prefijos, periodo, RNC rules, retención, exento/subtotal), selección múltiple, edición masiva, undo | Suite del módulo (flujo completo + validaciones) |
| **F2** | Exportaciones TXT/CSV/XLSX byte-compatibles + importaciones TXT/CSV (mapeo + pegar texto + valor fijo) | Golden tests contra salidas de la app original sobre el mismo dataset |
| **F3** | Escaneo: QR local (BarcodeDetector + jsQR), URL DGII + proxy allowlist, emparejamiento móvil por QR con SSE | Prueba con QR real de un timbre e-CF; sesión remota E2E |
| **F4** | Colaboración en vivo (sesiones por enlace + SSE de operaciones + presencia), guardarraíl 409 por `updated_at`, cola offline con flush; IA tools + buscador Ctrl+K + dashboard + shortcuts PWA; auditoría de exportaciones | Suite IA + smoke + aislamiento en verde; prueba de conflicto 409 y de sesión compartida E2E |

Ramas cortas apiladas sobre `consolidated`; `main` solo recibe merges
explícitos. La app original (8087) **no se toca** en ninguna fase.

## 5. Riesgos y decisiones abiertas

1. **Snapshot → relacional**: el merge 409 de la original era sobre el
   snapshot completo; aquí el guardarraíl es por registro (`updated_at` +
   `base_updated_at` en PATCH) y el merge es por entidad al recargar. La
   edición concurrente del *mismo* registro no mezcla campos automáticamente:
   gana el último guardado tras el aviso 409 (mismo comportamiento visible
   si el usuario recarga y reaplica). La cola offline (§3.7bis) sí se porta.
2. **Co-edición compartida por enlace**: se porta adaptada (§3.7bis) sobre
   las cuentas/membresías del ERP (sin usuarios invitados de la app
   original: el enlace exige sesión ERP válida del tenant). Las sesiones
   viven en memoria del proceso: un reinicio las pierde (igual que hoy el
   escaneo remoto); los datos ya están en BD.
3. **OCR (`a3772db`)**: **decisión cerrada — no se implementa**. Existió con
   Tesseract.js pero ya no está en el código de la app y el flujo QR +
   consulta DGII cubre los comprobantes. Solo se reconsideraría si aparece
   un caso real de comprobantes físicos sin QR.
4. **XLSX sin dependencias**: writer stdlib mínimo — riesgo de paridad
   visual menor (sin estilos); los datos y formatos de celda deben calcar
   a SheetJS (texto con ceros a la izquierda).
5. **CDN jsQR**: si el entorno es LAN sin internet, queda solo
   `BarcodeDetector` (iOS Safari/Chrome Android lo traen); evaluar servir
   jsQR vendorizado en `app/` del módulo.
6. **Reloj/fechas**: el snapshot guarda `fechaEmision` en DD/MM/AAAA y
   montos en pesos float; la conversión a centavos debe ser half-up y
   verificarse por reporte (suma de líneas vs total) antes de poblar.

## 6. Referencias

- App original: `/srv/docker/606-v2` (`server.py`, `script.js`, `index.html`,
  rama `multiusuario-sync-conflictos`, 139 commits — hitos: scanner QR
  `628a8ff`, OCR `a3772db`, sync móvil SSE `8590a07`, reportes `3b7fd3f`,
  import TXT `8e37ef3`, datos extendidos `14f0863`, e-NCF único `376d5cb`,
  bulk edit `c662cda`, Excel `ff561f0`, PWA/offline `af0c2da`, sync 409
  `bb8fa4c`, menú móvil reportes `ddd5964`).
- Contrato de módulos ERP: `modules/_template/` y `ARCHITECTURE.md` §6.
- Tablas destino: `f606_invoices` (31 cols) y `f606_reports` (6 cols) en la
  central del ERP — se copian tal cual al tenant.
