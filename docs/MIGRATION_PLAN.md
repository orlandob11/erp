# ERP — Plan de migración incremental

> Estado: plan propuesto. No representa cambios ya aplicados.
> Base revisada: rama `main`, commit `cea0d45378a92f65d54b0c6b5e4e395116f57171`.
> Regla: cada fase termina con pruebas, revisión y una decisión explícita de continuar o detenerse.

## 1. Objetivo

Evolucionar el ERP actual hacia un SaaS multiempresa seguro y mantenible sin interrumpir el uso real de ADVIBOARD ni perder datos o funcionalidades de Gastos y Nómina.

## 2. Reglas de ejecución

- Trabajar en ramas cortas; `main` siempre desplegable.
- No hacer una reescritura completa.
- Antes de cambiar un módulo, documentar sus flujos y contratos actuales.
- Cada migración debe tener respaldo, verificación y plan de reversión.
- Mantener compatibilidad temporal cuando el frontend y backend se migren por etapas.
- No introducir dependencias de infraestructura sin una necesidad concreta.
- No migrar datos reales hasta validar el procedimiento en una copia restaurada.

## 3. Fase 0 — Auditoría técnica completa y línea base

**Objetivo:** convertir los hallazgos iniciales en una lista reproducible y priorizada.

Tareas:
- Inventariar rutas HTTP, handlers, servicios, tablas, índices y archivos.
- Trazar login, sesión, selección de empresa, permisos, suscripción y carga de módulos.
- Identificar todos los puntos de entrada a consultas SQL y operaciones de archivos.
- Mapear tablas por tenant y comprobar las claves foráneas/índices.
- Revisar `server.py`, módulos completos, importación de datos, Docker, workflows y pruebas.
- Crear diagramas de secuencia para login, acceso a tenant, Gastos y Nómina.
- Registrar riesgos con evidencia (archivo, función, impacto, probabilidad y prueba).

Entregables:
- Inventario de endpoints y tablas.
- Matriz de autorización por rol/módulo.
- Mapa de dependencias.
- Registro de hallazgos P0/P1/P2/P3.

**Criterio de salida:** no quedan rutas o tablas críticas sin propietario funcional y tenant definido.

## 4. Fase 1 — Cerrar riesgos críticos sin cambiar el stack

**Prioridad máxima.**

### 1. Suscripciones fail-closed
- Eliminar el comportamiento que permite acceso cuando no existe suscripción.
- Definir estados y política de gracia explícitos.
- Añadir prueba para tenant sin suscripción, vencido, suspendido y activo.
- Asegurar que los tenants de desarrollo/prueba tengan un estado explícito, no un bypass accidental.

### 2. Inicialización y migraciones
- Corregir el registro de tenant listo: solo se marca listo si todas las inicializaciones necesarias terminaron correctamente.
- No silenciar fallos de esquema.
- Añadir reintento controlado y logs accionables.
- Evitar carreras de inicialización concurrente.
- Introducir tabla de versiones de esquema/módulo como transición hacia Alembic.

### 3. Aislamiento entre tenants
- Probar accesos por ID de registros ajenos en todos los módulos.
- Revisar filtros tenant en listados, detalle, edición, borrado, exportación y adjuntos.
- Revisar endpoints administrativos y tareas en segundo plano.

### 4. Sesiones y CSRF
- Probar expiración, revocación y sesiones de usuarios desactivados.
- Reforzar CSRF y validación de origen.
- Forzar cookies seguras en producción.
- Añadir rate limiting en login y recuperación.

**Criterio de salida:** todas las pruebas de acceso no autorizado fallan de forma segura; las rutas críticas no dependen del comportamiento fail-open.

## 5. Fase 2 — Identidad, membresías y permisos

Tareas:
- Diseñar entidades `users`, `tenants`, `memberships`, `roles`, `permissions`.
- Definir usuario global y membresía específica por empresa.
- Permitir que un usuario pertenezca a varias empresas.
- Diseñar selector de tenant y contexto de sesión.
- Migrar cuentas existentes conservando hashes de contraseña cuando sea seguro.
- Resolver colisiones de `username` sin bloquear cuentas válidas.
- Introducir autorización centralizada reutilizable por los módulos.

Pruebas:
- Usuario en una empresa no puede acceder a otra.
- Usuario en dos empresas cambia de contexto y solo ve los datos de la activa.
- Suspender membresía revoca acceso sin borrar identidad.
- Cambio de rol surte efecto en backend inmediatamente.

**Criterio de salida:** la autorización no depende de un `username` global ni de comprobaciones aisladas en cada módulo.

## 6. Fase 3 — Modularizar el backend actual

Tareas:
- Definir contratos de módulo y manifiestos.
- Extraer autenticación, tenants, suscripciones, auditoría y registro de módulos del servidor monolítico.
- Crear capas `api`, `application`, `domain` e `infrastructure`.
- Reducir `server.py` a bootstrap, middleware y montaje de routers durante la transición.
- Separar las reglas de negocio de las funciones HTTP.
- Añadir pruebas de contrato por módulo.

No hacer:
- No ejecutar código de módulos subidos por clientes.
- No desactivar ni borrar datos al desactivar un módulo.
- No mover toda la lógica en un único PR.

**Criterio de salida:** el core puede arrancar, registrar y montar módulos con contratos definidos; Gastos y Nómina conservan sus flujos.

## 7. Fase 4 — PostgreSQL y capa de persistencia

Tareas:
- Diseñar el esquema PostgreSQL y estrategia de `tenant_id`.
- Adoptar SQLAlchemy 2 de forma gradual, empezando por un dominio pequeño.
- Adoptar Alembic para migraciones.
- Definir transacciones y límites de unidad de trabajo.
- Implementar RLS como defensa adicional y validar el contexto por transacción.
- Configurar roles PostgreSQL sin privilegios de bypass.
- Crear herramientas de exportación/importación SQLite → PostgreSQL con conteos y checksums.

Orden sugerido:
1. ambiente de desarrollo/staging PostgreSQL;
2. core y un dominio piloto;
3. módulo Gastos;
4. Nómina después de validar integridad y controles.

Pruebas obligatorias:
- Migración desde DB vacía.
- Migración desde copia representativa de versión anterior.
- Conteos por tabla y tenant.
- Checksums o verificaciones de campos críticos.
- Relaciones huérfanas y restricciones.
- Pruebas cross-tenant con RLS.
- Backup y restore completo.

**Criterio de salida:** datos de prueba migran sin pérdida; las pruebas de aislamiento pasan; existe restore probado.

## 8. Fase 5 — Migrar Gastos como piloto

Tareas:
- Documentar los casos actuales: crear, editar, listar, aprobar, adjuntar, exportar y reportes.
- Separar reglas de negocio, validaciones, persistencia y endpoints.
- Migrar tablas y consultas al nuevo repositorio de datos.
- Mantener temporalmente el contrato frontend existente.
- Comparar resultados del sistema viejo y nuevo sobre un conjunto de datos de prueba.

**Criterio de salida:** paridad funcional demostrada y sin diferencias no explicadas en importes, estados o reportes.

## 9. Fase 6 — Migrar Nómina

Nómina tiene sensibilidad elevada y debe migrarse después del piloto.

Tareas:
- Inventariar empleados, contratos, conceptos, deducciones, novedades, corridas, pagos y reportes.
- Clasificar datos por sensibilidad y definir permisos granulares.
- Revisar cálculos con casos de referencia aprobados por el negocio.
- Implementar auditoría de cambios, aprobaciones y exportaciones.
- Validar integridad de históricos y reportes PDF.
- Proteger backups y documentos.
- Revisar el uso de IA: minimización, redacción y autorización antes de transmitir información a terceros.

**Criterio de salida:** conciliación de cálculos y reportes aprobada; auditoría y controles de acceso validados con casos reales anonimizados.

## 10. Fase 7 — Frontend y experiencia SaaS

- Mantener la interfaz actual durante la estabilización del backend.
- Añadir TypeScript y Vite gradualmente.
- Centralizar cliente HTTP, manejo de sesión, errores y tenant activo.
- Crear componentes reutilizables para navegación, formularios, tablas y estados.
- Evaluar React solo cuando la complejidad de la interfaz y el coste de mantenimiento lo justifiquen.
- No duplicar lógica de autorización en frontend; el backend sigue siendo la autoridad.

## 11. Fase 8 — Operación comercial y producción

Antes de incorporar clientes externos:
- separación de desarrollo, staging y producción;
- HTTPS obligatorio y secretos fuera del repositorio;
- contenedores no-root y dependencias fijadas;
- logs estructurados y métricas;
- backups cifrados y pruebas de restauración;
- alertas de errores, capacidad y fallos de migración;
- límites y cuotas por plan;
- flujo de alta/baja de tenant y soporte;
- términos, privacidad, retención y exportación/eliminación de datos;
- pruebas de carga con concurrencia representativa;
- proceso de incidentes y recuperación.

## 12. Matriz de prioridad

| Prioridad | Trabajo | Motivo |
|---|---|---|
| P0 | Suscripción fail-closed | Evitar acceso no autorizado por estado ausente |
| P0 | Inicialización/migraciones fiables | Evitar tenants con esquema incompleto |
| P0 | Pruebas de aislamiento | Riesgo de fuga de datos |
| P1 | Identidad y membresías | Base correcta para multiempresa |
| P1 | CSRF, sesiones, MFA y auditoría | Endurecimiento SaaS |
| P1 | Contrato de módulos | Escalabilidad del producto |
| P1 | PostgreSQL + Alembic | Persistencia y evolución robustas |
| P2 | Piloto Gastos | Validar arquitectura con riesgo acotado |
| P2 | Migración Nómina | Migrar con controles reforzados |
| P2 | TypeScript/Vite | Mantenibilidad frontend |
| P3 | Redis/workers | Solo cuando haya carga asíncrona |
| P3 | Microservicios | No recomendados hasta tener necesidad real |

## 13. Estrategia de despliegue y reversión

Para cada fase:
1. respaldo verificado;
2. despliegue a staging;
3. ejecutar migraciones y pruebas automáticas;
4. validar flujos manuales críticos;
5. desplegar con ventana y observabilidad;
6. comparar errores y métricas;
7. mantener procedimiento de rollback o forward-fix documentado.

Las migraciones destructivas deben posponerse hasta confirmar que ninguna versión activa depende de la estructura anterior.

## 14. Definition of Done para cada PR

- [ ] Alcance pequeño y objetivo verificable.
- [ ] Pruebas nuevas para el comportamiento cambiado.
- [ ] Pruebas de permisos y tenant cuando aplique.
- [ ] Migraciones reversibles o estrategia de forward-fix documentada.
- [ ] Sin secretos ni datos personales en logs.
- [ ] Documentación actualizada.
- [ ] CI verde.
- [ ] Revisión de impacto en Gastos y Nómina.
- [ ] Plan de despliegue y reversión si afecta producción.

## 15. Primeros cinco PR sugeridos

1. **Tests de seguridad multi-tenant:** convertir los riesgos identificados en pruebas que reproduzcan el fallo.
2. **Fail-closed de suscripciones:** corregir el acceso por suscripción ausente y cubrir estados.
3. **Inicialización segura:** no marcar tenant listo si falla cualquier inicialización.
4. **Diseño de identidad/membresías:** migración compatible y pruebas de usuarios multiempresa.
5. **Contrato de módulos:** manifiesto, versión, dependencias, permisos y lifecycle.

No empezar por PostgreSQL ni por React: primero cerrar las condiciones de seguridad e integridad que pueden contaminar cualquier arquitectura futura.
