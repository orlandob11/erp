# ERP — núcleo + módulos

Un ERP con **núcleo mínimo** y **módulos independientes** en carpetas
propias, estilo WordPress: cada módulo trae su manifiesto, su backend,
su página, su icono y sus tablas. El núcleo lo descubre al arrancar y lo
muestra en el Home como un icono más. **Login único** para todo.

```
erp/
├── server.py              # NÚCLEO: sesiones, usuarios, ajustes, descubrimiento
├── app/                   # Frontend del núcleo: login, Home (launcher), Cuenta
├── modules/               # ← cada aplicación instalada vive aquí
│   ├── _template/         # plantilla para crear un módulo (se ignora al descubrir)
│   └── gastos/            # ← primer módulo (ejemplo completo)
│       ├── module.json    # manifiesto: id, nombre, versión, entry, icono, orden
│       ├── module.py      # register(ctx): rutas API + init_db + dashboard
│       ├── uploads/       # archivos del módulo (fotos de facturas)
│       └── app/           # página propia: index.html, script.js, style.css, icon-512.png
├── import_existing.py     # copia los datos de la app original de Gastos al módulo
└── docker-compose.yml     # erp-app, host 8088
```

## Cómo se conecta un módulo (contrato)

1. **Descubrimiento:** al arrancar, el núcleo escanea `modules/*/module.json`
   (ignora carpetas que empiezan con `_` o `.`). El `id` debe coincidir con
   el nombre de la carpeta. Los módulos nuevos se registran en la tabla
   `installed_modules` **activados por defecto**: aparecen en el Home sin
   tocar el núcleo.
2. **Backend:** `module.py` exporta `register(ctx)` que devuelve
   `{"init_db": fn(conn), "routes": [(método, regex, fn), ...], "dashboard": fn}`.
   Las rutas viven bajo `/api/modules/<id>/...` y reciben el handler del
   núcleo (`h.json`, `h.body`, `h.require_auth`, `h.db`, `h.setting`,
   `h.send_bytes`). Las tablas son del módulo (prefijo propio) en el mismo
   `erp.db`.
3. **Frontend:** la página del módulo (`app/`) se sirve en
   `/modules/<id>/` con la **misma sesión** del núcleo (misma cookie).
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
| 🧾 **Gastos** | `modules/gastos/` | ✅ Activo. Gastos reembolsables con foto (hasta 6), búsqueda/filtros, selección múltiple y reportes por periodo (borrador → enviado → pagos parciales/totales), CSV/TXT y copiar texto. |
| 606 DGII · Nómina | — | ⏸️ Retirados en esta etapa. Sus tablas (`f606_*`, `pay_*`) quedan dormidas en `erp.db` sin código; se reconstruirán como módulos con este contrato. |

> **No toca las apps que ya tienes.** Gastos (8086), 606 (8087) y
> Nóminapp (8085) siguen en sus carpetas/puertos, intactos. El ERP tiene
> su propia base (`erp.db`) y carpeta.

## Ejecutar con Docker

```bash
cd /srv/docker/erp
docker compose up -d
docker compose logs -f   # opcional
```

Queda en `http://<ip-del-servidor>:8088/`. La primera vez creas tu cuenta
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
| GET | `/api/me` · `/api/settings` · `/api/dashboard` (Home: módulos + insignias) |
| GET | `/api/modules` (instalados, con estado) · POST `/api/modules/<id>/toggle` (admin) |
| GET/POST/PATCH | `/api/users` (solo admin) |
| * | `/api/modules/gastos/*` — rutas del módulo Gastos (ver su `module.py`) |
| GET | `/` (Home) · `/modules/<id>/` (página de cada módulo) |

## Notas

- Sirve por HTTP en tu red local/VPN. Detrás de un reverse proxy con
  HTTPS, pon `COOKIE_SECURE=1` en el entorno del servicio.
- Todos los usuarios activos comparten los datos de los módulos
  activados (no hay empresas separadas).
- Respaldo: copia `erp.db` + `modules/*/uploads/`.
