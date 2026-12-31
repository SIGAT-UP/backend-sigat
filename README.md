# 🍑 SIGAT — Backend API REST

**Sistema de Información para la Gestión y Análisis de la Vigilancia Fitosanitaria**

Backend de SIGAT, una plataforma orientada a la gestión de información fitosanitaria, vigilancia del cultivo de durazno y seguimiento de la mosca del Mediterráneo (*Ceratitis capitata*).

Este repositorio contiene la API REST que permite la comunicación entre las aplicaciones cliente de SIGAT y los servicios de datos del sistema.

La API proporciona una interfaz centralizada para gestionar solicitudes, validar información y aplicar mecanismos de autenticación y autorización.

## Aplicaciones cliente

El backend está diseñado para integrarse con diferentes aplicaciones del ecosistema SIGAT:

- **SIGAT Web (`web-frontend-sigat`):** aplicación web para la gestión y consulta de información.
- **SIGAT Móvil (`movil-frontend-sigat`):** aplicación Flutter para trabajo de campo y sincronización con el servidor.

Ambas aplicaciones se comunican con el backend mediante solicitudes HTTP/JSON.

---

## Tecnologías utilizadas

| Tecnología | Versión/configuración actual | Función |
|---|---|---|
| Python | `>=3.12` | Lenguaje principal |
| FastAPI | `>=0.115` | Framework para construir la API REST |
| PostgreSQL | 16 (docker: `postgis/postgis:16-3.4`) | Base de datos relacional |
| PostGIS | 3.4 | Extensión geoespacial |
| SQLAlchemy | `>=2.0.30` (asyncio) | Acceso a datos |
| asyncpg | `>=0.29` | Driver asíncrono PostgreSQL |
| Alembic | `>=1.13` | Migraciones de esquema |
| Pydantic / pydantic-settings | `>=2.8` / `>=2.4` | Validación y configuración |
| PyJWT | `>=2.9` | Tokens JWT |
| Argon2id (`argon2-cffi`) | `>=23.1` | Hash de contraseñas |
| aioboto3 | `>=13.0` | Almacenamiento S3 compatible (MinIO) |
| procrastinate | `>=2.0` | Cola de trabajo sobre PostgreSQL (esquema `cola`) |
| structlog | `>=24.1` | Observabilidad/logs |
| Docker / Docker Compose | Compose del repo | Entorno local de ejecución |

---

## Arquitectura general

El backend utiliza una arquitectura modular organizada por responsabilidades. Esta organización separa la recepción de solicitudes, las reglas de negocio y los servicios de infraestructura.

### Flujo de comunicación

```text
┌──────────────────────┐
│      SIGAT WEB       │
│      React/Vite      │
└──────────┬───────────┘
           │ HTTP/JSON (/api/v1)
┌──────────▼───────────┐
│      SIGAT API       │
│  FastAPI (monolito)  │
└──────────┬───────────┘
           │
  ┌────────┼──────────────────────┐
  │        │                      │
┌─▼────────▼─────┐      ┌─────────▼─────────┐
│ PostgreSQL      │      │ MinIO/S3 (opcional│
│ + PostGIS       │      │ evidencias)       │
│ esquemas: sigat │      └───────────────────┘
│ api, cola       │
└─────────────────┘

┌──────────────────────┐
│     SIGAT MÓVIL      │
│      Flutter         │
└──────────┬───────────┘
           │ HTTP/JSON + sync
           └────► SIGAT API
```

### Organización por capas

| Capa | Responsabilidad |
|---|---|
| API (`src/sigat_api/api`) | Recibe solicitudes HTTP, valida entradas, auth/deps y respuestas. |
| Módulos (`src/sigat_api/modules`) | Reglas de negocio por dominio. |
| Infraestructura (`src/sigat_api/infra`) | DB, seguridad, almacenamiento, observabilidad, tareas. |
| Compartido (`src/sigat_api/compartido`) | Tipos, errores y utilidades comunes. |
| Configuración (`src/sigat_api/config.py`) | Variables `SIGAT_*` y validaciones de arranque. |

### Comunicación entre módulos

Los módulos se organizan por responsabilidades y se componen desde la capa API/servicios. La configuración se lee desde variables de entorno (`SIGAT_`).

---

## Organización funcional

Rutas API (v1) presentes en `src/sigat_api/api/v1/rutas/`:

| Ruta | Área |
|---|---|
| `auth.py` | Autenticación y sesión |
| `yo.py` | Perfil/usuario actual |
| `administracion.py` | Administración de usuarios/operación |
| `catalogos.py` | Catálogos y referencias |
| `predios.py` | Predios |
| `lotes.py` | Lotes |
| `trampas.py` | Trampas y ubicaciones |
| `registro.py` | Registro/capturas |
| `planificaciones.py` | Planificación de actividades |
| `sincronizacion.py` | Sincronización móvil (lotes de operaciones idempotentes) |
| `productor.py` | Funcionalidad de productor |
| `importacion.py` | Importación de datos |
| `archivos.py` | Archivos/evidencias |
| `sistema.py` | Salud y estado del sistema (`GET /api/v1/salud`) |

Módulos de dominio en `src/sigat_api/modules/`: `identidad`, `catalogo`, `configuracion`, `registro`, `sincronizacion`, `imagenes`, `concepto`, `planificacion`, `notificaciones`, `auditoria`, `administracion`, `calidad`, `importacion`, `laboratorio`.

---

## Base de datos

El sistema utiliza PostgreSQL con PostGIS para información estructurada y geográfica.

### Esquemas principales

| Esquema | Responsabilidad |
|---|---|
| `sigat` | Modelo institucional SIGAT (estructura y datos de negocio). |
| `api` | Componentes técnicos del backend (ej. sesiones, versión Alembic). |
| `cola` | Soporte de tareas en segundo plano (procrastinate). |

### Migraciones (estado actual)

Las migraciones Alembic están en `migrations/versions/` (lineal, hasta `0016`):

- `0001`–`0015`: esquema base SIGAT v9, esquema API/sesiones, vistas/funciones, catálogos/semillas técnicas y ajustes funcionales.
- `0016_semilla_qa_primer_flujo.py`: **semilla QA idempotente** para desarrollo (usuarios por rol + datos mínimos del primer flujo). Se ejecuta automáticamente solo con `SIGAT_ENTORNO=desarrollo`; se omite en `pruebas` y `produccion` (salvo `SIGAT_SEMILLA_QA=1`).

Comandos:

```bash
alembic history
alembic current
alembic upgrade head
```

---

## Seguridad y autenticación

### Autenticación

- JWT Bearer (`Authorization: Bearer <token>`).
- Hash de contraseñas con Argon2id.
- Sesiones/refresco según configuración (`SIGAT_*`).
- Validación de estado de cuenta y rol.

### Autorización

- Control por rol/permisos en backend.
- La API aplica validaciones y reglas de negocio (no depende del cliente).

### Configuración sensible (actual)

La configuración se lee por variables de entorno (`.env`, prefijo `SIGAT_`). Ejemplos clave:

- `SIGAT_ENTORNO` (`desarrollo|pruebas|produccion`)
- `SIGAT_DB_URL` (asyncpg)
- `SIGAT_JWT_SECRETO` (obligatorio seguro en producción)
- `SIGAT_CORS_ORIGENES`
- `SIGAT_S3_*` (almacenamiento de evidencias)
- `SIGAT_SMTP_*` (correo)
- `SIGAT_SEMILLA_QA` (`1` fuerza semilla QA; `0` la desactiva; por defecto se ejecuta solo en `desarrollo`)

En producción la app valida configuración insegura al arrancar (secreto JWT, cookie segura, debug apagado).

---

## Estructura del proyecto

```text
backend-sigat/
├── src/sigat_api/            # Código fuente de la API
│   ├── api/                  # Rutas y dependencias HTTP (v1)
│   ├── modules/              # Módulos funcionales
│   ├── infra/                # Infraestructura técnica (db, seguridad, etc.)
│   ├── compartido/           # Componentes comunes
│   ├── config.py             # Configuración (SIGAT_*)
│   ├── cli.py                # Comandos de administración (consola)
│   ├── main.py               # Punto de inicio FastAPI
│   └── worker.py             # Worker de cola
├── bd/sql/                   # SQL base/ajustes usados por migraciones
├── migrations/               # Migraciones Alembic
│   ├── env.py
│   └── versions/
├── docker/                   # Entrypoint de contenedor
├── .env.example              # Variables de entorno de ejemplo
├── alembic.ini               # Configuración de Alembic
├── docker-compose.yml        # Entorno de desarrollo (db/minio/api/worker)
├── Dockerfile                # Imagen del servicio
├── pyproject.toml            # Metadatos/dependencias del proyecto
├── requirements.txt          # Dependencias de ejecución
└── README.md                 # Este documento
```

---

## Requisitos previos

- Python 3.12+
- PostgreSQL 16 + PostGIS 3.4
- Docker (recomendado para entorno local)
- Git

---

## Instalación y ejecución

### 1. Clonar el repositorio

```bash
git clone <url-del-repositorio-backend>
cd backend-sigat
```

### 2. Crear el entorno virtual

```bash
python -m venv .venv
```

### 3. Activar el entorno virtual

**Windows (PowerShell):**
```powershell
.venv\Scripts\Activate.ps1
```

**Linux / macOS:**
```bash
source .venv/bin/activate
```

### 4. Instalar dependencias

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 5. Configurar las variables de entorno

```bash
cp .env.example .env
```

Configura al menos:
- `SIGAT_DB_URL`
- `SIGAT_JWT_SECRETO`
- `SIGAT_ENTORNO=desarrollo`
- credenciales de DB/S3 según tu entorno

Generar secreto JWT (ejemplo):

```bash
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

No publiques `.env` ni credenciales.

### 6. Levantar servicios base (Docker recomendado)

```bash
docker compose up -d db
# opcional: almacen (MinIO)
docker compose up -d almacen
```

DB local por defecto del compose: `localhost:5434` (usuario `sigat_admin`, DB `sigat`).

### 7. Aplicar migraciones

```bash
alembic upgrade head
```

Esto crea/actualiza el esquema. En `SIGAT_ENTORNO=desarrollo` también crea la **semilla QA automática** (idempotente) para el primer flujo (no en `pruebas` ni `produccion`).

### 8. Usuarios QA (automático) y opciones manuales

Credenciales QA creadas por migración (dev/pruebas):

| Usuario | Rol | Contraseña |
|---|---|---|
| `admin.qa` | ADMINISTRADOR | `QaSigat2026!Admin` |
| `agronomo.qa` | AGRONOMO_SUPERVISOR | `QaSigat2026!Agro` |
| `tecnico.qa` | TECNICO | `QaSigat2026!Tec` |
| `productor.qa` | PRODUCTOR | `QaSigat2026!Prod` |

Notas QA:
- Idempotente (re-ejecutable).
- No crea visitas/lecturas/capturas; la captura se hace en la prueba.
- Se omite por defecto en producción.

Comandos manuales:

```bash
# Resembrar/reparar QA (idempotente)
python -m sigat_api.cli bootstrap-qa --confirmar-qa

# Crear administrador real (no QA)
python -m sigat_api.cli inicializar-admin --help

# Ver referencias (centros/municipios)
python -m sigat_api.cli referencias
```

### 9. Ejecutar el servidor

```bash
uvicorn sigat_api.main:app --reload --app-dir src --host 0.0.0.0 --port 8000
```

Servidor local: `http://localhost:8000`  
Prefijo API: `/api/v1`

### 10. Verificación rápida

```bash
curl -i http://localhost:8000/api/v1/salud
```

Login QA (ejemplo):

```bash
curl -s -X POST http://localhost:8000/api/v1/autenticacion/iniciar-sesion \
  -H "Content-Type: application/json" \
  -d '{"usuario":"admin.qa","contrasena":"QaSigat2026!Admin","cliente":"web"}'
```

### 11. Documentación de la API

- Swagger UI (solo no-producción): `http://localhost:8000/api/v1/docs`
- OpenAPI JSON: `http://localhost:8000/api/v1/openapi.json`

---

## Docker Compose (desarrollo)

`docker-compose.yml` incluye servicios:
- `db` (PostgreSQL + PostGIS)
- `almacen` (MinIO)
- `api` (ejecuta `alembic upgrade head` y luego uvicorn)
- `worker` (cola/tareas)

Uso típico:

```bash
docker compose up -d db
alembic upgrade head
uvicorn sigat_api.main:app --reload --app-dir src --host 0.0.0.0 --port 8000
```

O levantar servicios definidos en compose según tu flujo.

---

## Comandos útiles

| Comando | Función |
|---|---|
| `uvicorn sigat_api.main:app --reload --app-dir src --host 0.0.0.0 --port 8000` | Ejecutar API |
| `alembic upgrade head` | Aplicar migraciones (incluye semilla QA en `desarrollo`) |
| `alembic history` | Ver historial de migraciones |
| `alembic current` | Ver revisión actual |
| `python -m sigat_api.cli bootstrap-qa --confirmar-qa` | Sembrar/reparar QA (idempotente) |
| `python -m sigat_api.cli inicializar-admin --help` | Crear admin real/manual |
| `python -m sigat_api.cli referencias` | Ver referencias (centros/municipios) |

---

## Convenciones de desarrollo

- Separación por capas (API / módulos / infra / compartido).
- Cambios de esquema vía Alembic (`migrations/versions`), no SQL manual en caliente.
- No subir `.env`, secretos ni datos personales reales.
- Mantener compatibilidad con los clientes web y móvil (`/api/v1`).

---

## Documentación del proyecto

| Archivo/ruta | Descripción |
|---|---|
| `README.md` | Guía principal de instalación y operación. |
| `bd/sql/` | Scripts SQL base y ajustes aplicados por migraciones. |
| `migrations/versions/` | Historial de migraciones Alembic (incluye QA seed `0016`). |
| `.env.example` | Variables de entorno de referencia. |

---

## Proyecto SIGAT

**SIGAT — Sistema de Información para la Gestión y Análisis de la Vigilancia Fitosanitaria.**

Backend API para vigilancia fitosanitaria del cultivo de durazno y monitoreo de *Ceratitis capitata*.
