# Backups y restauración — SIGAT (QA-12)

Responsable: **QA/PO** (es el único dueño del servidor `temis`, Coolify y PostgreSQL).
Los equipos de desarrollo no ejecutan estos pasos en producción.

## Objetivo

| Parámetro | Valor acordado |
|---|---|
| RPO (pérdida máxima aceptable) | 24 h |
| RTO (tiempo máximo de recuperación) | 2 h |
| Frecuencia | Diaria |
| Retención | 30 días |
| Destino | S3 externo al host (si está disponible) + copia local cifrada |
| Ventana | 03:00 America/Bogota |

## 1. Activar el respaldo programado en Coolify

1. Coolify → recurso PostgreSQL `sigat` → pestaña **Backups**.
2. **Schedule**: diario, `03:00`, timezone `America/Bogota`.
3. **Retention**: 30.
4. **Destination**: S3 (bucket dedicado, con versionado activado).
5. Guardar y esperar **al menos dos ejecuciones** antes de marcar QA-12.
6. Capturar la pantalla con `Last backup: OK` → `Cierre_Evidencia/03_capturas/QA-12_backup_schedule.png`.

## 2. Respaldo manual de verificación

Ejecutar en `temis` como QA/PO, sin exponer la clave en el historial:

```bash
PG=postgis/postgis:16-3.4   # nombre real del contenedor administrado por Coolify
FECHA=$(date +%Y%m%dT%H%M%S)

docker exec "$PG" sh -c 'pg_dump -U sigat -d sigat -Fc -Z9' \
  > "/var/backups/sigat/sigat_${FECHA}.dump"

sha256sum "/var/backups/sigat/sigat_${FECHA}.dump" \
  > "/var/backups/sigat/sigat_${FECHA}.dump.sha256"

ls -lh "/var/backups/sigat/sigat_${FECHA}.dump"
```

Guardar la salida (ruta, tamaño y SHA-256) en el acta.

## 3. Restauración de prueba (obligatoria antes del cierre)

> **Nunca restaurar sobre la base productiva.** Crear una base temporal y
> verificar allí. La restauración productiva solo se hace con autorización
> escrita del PO y tras parar la aplicación.

```bash
PG=<contenedor-postgres-administrado>
FECHA=<timestamp-del-respaldo>
DUMP="/var/backups/sigat/sigat_${FECHA}.dump"

# 1) Verificar integridad del archivo
sha256sum -c "${DUMP}.sha256"

# 2) Base temporal
docker exec -e PGPASSWORD='<clave>' "$PG" \
  psql -U sigat -d postgres -c 'CREATE DATABASE sigat_restore_qa;'

# 3) Restaurar
docker exec -i "$PG" \
  pg_restore -U sigat -d sigat_restore_qa --no-owner --clean --if-exists < "$DUMP"

# 4) Verificar contenido y migraciones
docker exec "$PG" psql -U sigat -d sigat_restore_qa -c \
  "SELECT count(*) AS tablas FROM pg_tables WHERE schemaname='sigat';"
docker exec "$PG" psql -U sigat -d sigat_restore_qa -c \
  "SELECT version_num FROM api.alembic_version;"

# 5) Limpieza
docker exec -e PGPASSWORD='<clave>' "$PG" \
  psql -U sigat -d postgres -c 'DROP DATABASE sigat_restore_qa;'
```

**Criterio de éxito:** el número de tablas es `> 0` y `version_num = 0015`.
Adjuntar la salida al acta como `Cierre_Evidencia/02_backup_restore.txt`.

## 4. Rollback productivo

1. Parar/redesplegar el commit anterior desde Coolify.
2. **No** ejecutar `alembic downgrade` a ciegas. Si el problema es de esquema,
   restaurar el respaldo más reciente y desplegar la versión de código que le
   corresponde.
3. Registrar hora, responsable, motivo y resultado en `CHANGELOG.md` y
   `bd/CAMBIOS.md`.

## 5. Evidencia exigida

- `Cierre_Evidencia/03_capturas/QA-12_backup_schedule.png`
- `Cierre_Evidencia/02_backup_restore.txt` (salida de los pasos 2–4)
- `Cierre_Evidencia/01_checklist_QA_01_14.md` con QA-12 en **Aprobado** y firma QA/PO.
