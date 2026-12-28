# ERP — Arquitectura objetivo

> Estado: propuesta de arquitectura basada en una revisión parcial del repositorio.
> Objetivo: convertir el ERP en un SaaS comercializable, multiempresa y modular.
> Principio rector: evolución incremental; no reescribir módulos funcionales sin una razón verificable.

## 1. Objetivos y principios

1. **Aislamiento entre empresas (tenants):** ningún usuario, consulta, archivo, tarea o integración debe cruzar datos entre tenants sin autorización explícita.
2. **Seguridad por defecto:** denegar acceso cuando la identidad, membresía, suscripción o contexto del tenant no puedan validarse.
3. **Monolito modular:** un solo despliegue inicialmente, con límites internos claros. No introducir microservicios hasta que exista una necesidad operacional demostrable.
4. **Módulos versionados:** instalación, migración, activación y desactivación son operaciones distintas.
5. **Migraciones repetibles:** todo cambio de esquema debe estar versionado, ser observable y poder probarse desde una instalación limpia y desde versiones anteriores.
6. **API como contrato:** las interfaces entre frontend, backend y módulos deben ser explícitas y versionadas.
7. **Privacidad:** los datos de nómina y demás información personal/financiera requieren permisos granulares, auditoría y protección de respaldos.

## 2. Stack recomendado

| Capa | Objetivo recomendado | Transición |
|---|---|---|
| Lenguaje | Python | Mantener |
| API/backend | FastAPI + Uvicorn | Extraer rutas progresivamente del servidor actual |
| Persistencia | PostgreSQL | Mantener SQLite solo para pruebas/local temporal si conviene |
| ORM | SQLAlchemy 2 | Introducir por dominios, no en un big bang |
| Migraciones | Alembic | Migraciones centrales y por módulo con política común |
| Frontend | TypeScript + Vite a mediano plazo | Conservar JavaScript actual mientras se estabiliza el backend |
| UI | Componentes reutilizables; React solo si la complejidad lo justifica | No reescribir la interfaz por moda |
| Cache/colas | Redis + workers cuando haya tareas asíncronas reales | No introducir hasta tener casos de uso |
| Archivos | Object storage compatible con S3 | Abstraer primero el almacenamiento actual |
| Despliegue | Docker, reverse proxy HTTPS, logs estructurados | Endurecer imagen y operación gradualmente |

**Decisión:** FastAPI + PostgreSQL + SQLAlchemy 2 + Alembic es el destino recomendado. No se recomienda mezclar Django y FastAPI en el núcleo ni migrar todas las capas simultáneamente.

## 3. Vista lógica

```text
Navegador / PWA
      |
      | HTTPS
      v
Reverse proxy (Caddy / Traefik / Nginx)
      |
      v
FastAPI — Monolito modular
  |       |        |          |
  |       |        |          +-- API versionada
  |       |        +------------- Autenticación / autorización
  |       +---------------------- Tenant context / suscripciones
  +------------------------------ Registro de módulos
      |
      +-- Core: usuarios, empresas, membresías, roles, auditoría
      +-- Gastos
      +-- Nómina
      +-- Próximos módulos
      |
      v
PostgreSQL
  |-- tablas core
  |-- datos de módulos con tenant_id
  +-- políticas RLS como defensa adicional

Servicios externos:
  - Object storage S3 compatible
  - Email / notificaciones
  - Redis y workers (cuando aplique)
  - Proveedores de IA mediante gateway con controles de privacidad
```

## 4. Multi-tenancy e identidad

### Modelo conceptual

- `users`: identidad global de una persona.
- `tenants`: empresas/clientes.
- `memberships`: relación usuario-empresa, estado y rol.
- `roles` y `permissions`: permisos explícitos, con alcance por tenant.
- `tenant_subscriptions`: plan, estado, periodo y límites contratados.
- `audit_events`: actor, tenant, acción, recurso, resultado y fecha.

Un mismo usuario puede pertenecer a varias empresas y seleccionar el contexto activo. La autorización debe validar la membresía y el permiso para **cada operación**, no confiar en el tenant enviado por el navegador.

Como transición, una restricción compuesta `(tenant_id, username)` puede resolver la colisión de nombres locales, pero el diseño final recomendado separa identidad global y membresías.

### Estrategia de base de datos

**Destino recomendado inicial:** PostgreSQL compartido con `tenant_id` en todas las tablas de negocio y Row-Level Security (RLS) como segunda barrera.

Controles obligatorios:
- El contexto del tenant se establece de forma segura por transacción.
- El rol de aplicación no tiene `BYPASSRLS` ni privilegios de propietario que evadan políticas.
- Las políticas cubren lectura, inserción, actualización y borrado.
- Las pruebas intentan deliberadamente leer y modificar registros de otro tenant.
- Las operaciones administrativas cross-tenant usan un camino separado, limitado y auditado.

Para clientes que requieran aislamiento contractual o regulatorio superior, evaluar base dedicada por tenant. No asumir que miles de bases independientes serán operacionalmente gratuitas: diseñar pooling, migraciones, backups y observabilidad antes de escalar esa modalidad.

## 5. Suscripciones y autorización

La suscripción debe ser **fail-closed**. La ausencia de un registro de suscripción no puede conceder acceso por defecto.

Estados y excepciones deben ser explícitos, por ejemplo:
- `trialing`
- `active`
- `past_due`
- `suspended`
- `cancelled`
- `expired`

La política debe definir qué operaciones permite cada estado, periodo de gracia y acceso de solo lectura/exportación cuando corresponda. Las excepciones de soporte deben tener vencimiento, motivo y auditoría.

Separar:
1. autenticación: quién es el usuario;
2. membresía: a qué tenant pertenece;
3. autorización: qué puede hacer;
4. entitlement: qué funcionalidades permite el plan;
5. estado del módulo: si está instalado y activo en ese tenant.

## 6. Arquitectura de módulos

Cada módulo debe tener un manifiesto/contrato con:
- `id`, nombre y versión semántica;
- versión mínima del core;
- dependencias y compatibilidades;
- permisos y capacidades;
- navegación y configuración;
- rutas/API que registra;
- migraciones;
- tareas/eventos que consume o publica;
- política de instalación, activación y desactivación.

Estructura sugerida:

```text
modules/
  gastos/
    manifest.py
    api/
    domain/
    application/
    infrastructure/
    migrations/
    tests/
  nomina/
    manifest.py
    api/
    domain/
    application/
    infrastructure/
    migrations/
    tests/
```

`module.py` debe quedar como punto pequeño de registro/ensamblaje, no como contenedor de toda la lógica de negocio.

**Confianza del código:** los módulos Python cargados dinámicamente con `importlib` son código confiable ejecutado dentro del proceso; no constituyen un sandbox. No permitir que clientes carguen Python arbitrario. Los módulos instalables deben proceder de paquetes revisados y firmados/controlados por el proveedor.

## 7. Migraciones y ciclo de vida

- Usar migraciones versionadas; no depender de `CREATE TABLE IF NOT EXISTS` dispersos como sistema de evolución.
- Registrar versión aplicada por módulo y tenant.
- Ejecutar migraciones con bloqueo para evitar dos procesos concurrentes.
- No marcar un tenant como listo si una migración falla.
- Conservar error, versión origen/destino y posibilidad de reintento seguro.
- Preferir cambios compatibles en varias etapas: expandir, migrar datos, cambiar lecturas/escrituras y finalmente contraer.
- Probar upgrade desde la versión anterior soportada y bootstrap desde cero.

Instalación ≠ activación. Desactivar un módulo no debe borrar datos. La desinstalación destructiva requiere un proceso separado, autorización explícita y respaldo.

## 8. Seguridad

### Autenticación y sesiones
- Migrar gradualmente a Argon2id para nuevas contraseñas y rehash al iniciar sesión para hashes antiguos.
- Tokens de sesión aleatorios y almacenados como hash.
- Cookies `HttpOnly`, `Secure` en producción y `SameSite` apropiado.
- Expiración, rotación, revocación y cierre global de sesiones.
- Protección CSRF explícita para operaciones con cookies.
- Rate limiting para login, recuperación y endpoints sensibles.
- MFA para administradores y cuentas privilegiadas.
- Recuperación de contraseña con tokens de un solo uso y expiración.

### Autorización y auditoría
- Comprobar permisos en backend en cada endpoint y operación de servicio.
- Evitar confiar en ocultar botones o controles del frontend.
- Registrar cambios de roles, nómina, pagos, exportaciones, accesos administrativos y operaciones sensibles.
- No registrar contraseñas, tokens ni datos bancarios completos en logs.

### Nómina y privacidad
- Cifrado en tránsito y protección de volúmenes/backups en reposo.
- Acceso por rol y por función; separar lectura, edición, aprobación y exportación.
- Auditoría de consultas y exportaciones sensibles.
- Política de retención y eliminación.
- No enviar datos personales o de nómina a modelos externos sin base legal/consentimiento aplicable, controles por tenant, minimización/redacción y trazabilidad.

## 9. Archivos, tareas y eventos

- Introducir una interfaz de almacenamiento; no acoplar módulos a rutas locales.
- Migrar documentos a object storage S3 compatible con claves no predecibles y permisos temporales.
- Guardar metadatos y tenant propietario en PostgreSQL.
- Si aparecen trabajos largos (PDF masivos, notificaciones, importaciones), usar cola y workers.
- Para eventos que deban sobrevivir a fallos, usar patrón outbox transaccional.
- No añadir Redis/colas antes de que existan trabajos que lo justifiquen.

## 10. Observabilidad y operación

- Logs estructurados con `request_id`, `tenant_id` (no datos personales), actor y módulo.
- Métricas de latencia, errores, uso de DB, colas y estado de migraciones.
- Health checks separados: liveness y readiness.
- Backups automáticos cifrados y pruebas periódicas de restauración.
- Secretos fuera de la imagen y del repositorio.
- Contenedor ejecutado como usuario no root, dependencias fijadas y escaneo de vulnerabilidades.
- HTTPS obligatorio en producción.
- Entornos separados: desarrollo, staging y producción.

## 11. Calidad y CI

La CI debe evolucionar para ejecutar:
- formato, lint y análisis estático;
- type checking gradual;
- pruebas unitarias y de integración;
- PostgreSQL real para pruebas de integración;
- migraciones desde cero y desde versión anterior;
- pruebas de aislamiento entre tenants;
- pruebas de permisos, sesiones, CSRF y suscripciones;
- pruebas de concurrencia e idempotencia;
- escaneo de dependencias y secretos;
- smoke tests de flujos completos de Gastos y Nómina.

Una CI verde de sintaxis y smoke tests es una señal útil, pero no equivale a una auditoría de seguridad o de producción.

## 12. Decisiones que deben mantenerse abiertas

1. Shared-schema con RLS frente a DB-per-tenant para el primer grupo de clientes.
2. Si React es necesario o TypeScript progresivo sobre el frontend actual basta.
3. Proveedor de object storage y región de datos.
4. Proveedor de email, pagos y facturación.
5. Política de retención, residencia y cumplimiento aplicable a los clientes.
6. Límites por plan: usuarios, almacenamiento, empresas, documentos y módulos.

Estas decisiones deben cerrarse con datos de uso, requisitos contractuales y coste operativo, no por preferencia tecnológica aislada.
