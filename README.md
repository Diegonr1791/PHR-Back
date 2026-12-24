# PHR-Back

API del **Sistema de Historia Clínica Personal (PHR)**: una aplicación web de uso personal para guardar los análisis de laboratorio y la medicación, y ver cómo cambian con el tiempo. Lee los informes con IA (Gemini), pero nada se guarda como definitivo hasta que la persona lo revisa y lo confirma.

Este repositorio tiene solo el backend. El frontend web vive en [PHR-Front](https://github.com/Diegonr1791/PHR-Front).

> Rama de trabajo: `develop`. Ver [CONTRIBUTING.md](CONTRIBUTING.md).
>
> Estado: los módulos de la sección [Qué hace](#qué-hace) están terminados y funcionando en staging. Es un proyecto de uso personal: no reemplaza el diagnóstico médico y staging no acepta registros nuevos.

---

## Índice

1. [Qué hace](#qué-hace)
2. [Cómo funciona la lectura con IA](#cómo-funciona-la-lectura-con-ia)
3. [Stack](#stack)
4. [Estructura del proyecto](#estructura-del-proyecto)
5. [Requisitos](#requisitos)
6. [Levantar el proyecto en local](#levantar-el-proyecto-en-local)
7. [Variables de entorno](#variables-de-entorno)
8. [Migraciones de base de datos](#migraciones-de-base-de-datos)
9. [Calidad de código y tests](#calidad-de-código-y-tests)
10. [Endpoints disponibles](#endpoints-disponibles)
11. [Ambientes y despliegue](#ambientes-y-despliegue)
12. [Problemas comunes](#problemas-comunes)
13. [Cómo contribuir](#cómo-contribuir)

---

## Qué hace

| Módulo | Qué resuelve |
|---|---|
| **Usuarios y administración** | Registro, login con email o Google, perfil, cambio de contraseña, consentimiento y panel de administración con historial de acciones |
| **Estudios** | Subida de informes en PDF o foto, lectura con IA, controles automáticos, revisión de la persona y archivo original siempre disponible |
| **Evolución** | Series de cada análisis a lo largo del tiempo, en una misma unidad y comparadas con la referencia de cada informe |
| **Medicación** | Lista de lo que se toma, cargada por visita médica, con lo que empezó, subió, bajó o se suspendió en cada una |

Los usuarios, los estudios, los archivos y las visitas nunca se borran de la base: tienen baja lógica.

```mermaid
flowchart LR
    N[Navegador] -->|"/api, mismo dominio"| W[Worker de Cloudflare]
    W -->|"X-Proxy-Secret"| A["API FastAPI<br/>(Render)"]
    A --> P[("Postgres<br/>(Neon)")]
    A --> S[("Archivos<br/>(Cloudflare R2)")]
    A --> G["Gemini<br/>(lee los informes)"]
```

## Cómo funciona la lectura con IA

La IA solo **transcribe** lo impreso en el informe. Interpretar los números, reconocer cada análisis y marcar lo dudoso es trabajo de código común, que se puede probar.

1. **Subida.** `app/core/uploads.py` controla el tamaño y el tipo real del archivo, que queda en un bucket privado.
2. **Lectura.** `app/services/extraction.py` la hace en segundo plano, reintenta si Gemini está saturado y guarda el estado en la base. Si el servidor se reinicia, la consulta siguiente la retoma.
3. **Transcripción.** `app/core/reader.py` le pide a Gemini una respuesta con un formato fijo.
4. **Controles.** `app/services/lab_review.py` reconoce cada análisis en el catálogo, interpreta los números y las referencias, controla las unidades y compara los valores con el texto del PDF. No corrige ni descarta: marca lo dudoso.
5. **Revisión.** La persona compara con el original, corrige y confirma. Solo los estudios confirmados llegan a los gráficos.

## Stack

| Pieza | Herramienta |
|---|---|
| Lenguaje | Python 3.12 |
| Framework web | FastAPI + Uvicorn |
| Base de datos | PostgreSQL 16 (Neon en staging) |
| ORM y migraciones | SQLAlchemy 2 (async, driver asyncpg) + Alembic |
| Configuración | pydantic-settings (variables de entorno y `.env`) |
| Contraseñas | bcrypt |
| Sesión | PyJWT (cookie httpOnly) |
| Login con Google | google-auth (verificación del ID token) |
| Archivos | Cloudflare R2, con boto3 (API compatible con S3). En local, una carpeta |
| Lectura con IA | API de Gemini, con httpx y respuesta en JSON con esquema fijo |
| Texto de los PDF | pypdf, para comparar lo que leyó la IA con el original |
| Dependencias | [uv](https://docs.astral.sh/uv/) con `uv.lock` |
| Lint y formato | Ruff |
| Tipado | mypy (modo estricto) |
| Tests | pytest + pytest-asyncio + httpx |
| CI | GitHub Actions |
| Contenedor | Docker (desplegado en Render) |

## Estructura del proyecto

```
phr-back/
├── app/
│   ├── main.py                # Crea la app FastAPI, los middlewares y los routers
│   ├── cli.py                 # Comando create-admin
│   ├── api/
│   │   ├── router.py          # Router raíz: junta los routers de cada recurso
│   │   ├── deps.py            # Dependencias: sesión de base, usuario actual y permisos
│   │   └── routes/            # Un archivo por recurso (auth, users, admin, records...)
│   ├── core/
│   │   ├── config.py          # Settings: lee las variables de entorno
│   │   ├── errors.py          # Formato de errores del contrato
│   │   ├── session.py         # JWT de la sesión en una cookie httpOnly
│   │   ├── csrf.py            # Protección CSRF
│   │   ├── passwords.py       # Hash bcrypt y política de contraseñas
│   │   ├── rate_limit.py      # Límite de intentos por IP
│   │   ├── proxy_secret.py    # Solo acepta lo que llega por el Worker
│   │   ├── security_headers.py
│   │   ├── google.py          # Verificación del ID token de Google
│   │   ├── storage.py         # Archivos: bucket R2 o carpeta local
│   │   ├── uploads.py         # Control de los archivos que se suben
│   │   ├── reader.py          # Lectura de informes con Gemini
│   │   ├── lab_text.py        # Normaliza nombres de análisis y unidades
│   │   ├── lab_values.py      # Interpreta resultados y valores de referencia
│   │   └── doses.py           # Compara dosis de medicamentos
│   ├── db/
│   │   ├── base.py            # Base declarativa con convención de nombres de constraints
│   │   └── session.py         # Engine async y dependencia get_db()
│   ├── models/                # Modelos SQLAlchemy (tablas)
│   ├── schemas/               # Modelos Pydantic de entrada y salida
│   └── services/              # Lógica de negocio (las rutas no hablan directo con la DB)
├── alembic/                   # Migraciones (env.py async + versions/)
├── scripts/start.sh           # Arranque del contenedor: migra y levanta Uvicorn
├── tests/                     # Tests con pytest
├── .github/workflows/ci.yml   # CI
├── render.yaml                # Configuración de staging en Render
├── Dockerfile
├── docker-compose.yml         # Postgres (y opcionalmente la API) para desarrollo
├── pyproject.toml             # Dependencias y configuración de ruff, mypy y pytest
└── uv.lock                    # Versiones exactas de todas las dependencias
```

El flujo de una petición es: `routes` recibe y valida con `schemas`, llama a `services`, y `services` usa `models` a través de la sesión de `db`.

Las tablas, agrupadas por módulo:

| Módulo | Tablas |
|---|---|
| Usuarios y administración | `users`, `admin_audit_log` |
| Estudios | `medical_records`, `record_attachments`, `extraction_runs`, `lab_results` |
| Catálogo de análisis | `biomarkers`, `biomarker_aliases`, `biomarker_units` |
| Medicación | `medication_visits`, `medication_items` |

## Requisitos

Necesitás tener instalado:

| Herramienta | Versión | Para qué |
|---|---|---|
| [Git](https://git-scm.com/) | cualquiera reciente | Clonar el repo |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | 0.11 o superior | Instalar Python 3.12 y las dependencias. No hace falta instalar Python aparte: uv lo descarga solo |
| [Docker Desktop](https://www.docker.com/products/docker-desktop/) (o Docker Engine + Compose) | 24 o superior | Correr Postgres en local sin instalarlo |

Para instalar uv:

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh

# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Comprobá que todo esté disponible:

```bash
uv --version
docker --version
docker compose version
```

Cada comando imprime la versión instalada. Si alguno dice "command not found", falta instalar esa herramienta.

## Levantar el proyecto en local

Hay dos formas. La **opción A** es la recomendada para desarrollar, porque la API se recarga sola al guardar cambios. La **opción B** sirve para probar la imagen Docker tal como corre en Render.

### Opción A: API con uv y Postgres en Docker (recomendada)

**1. Clonar el repositorio y entrar a la carpeta**

```bash
git clone https://github.com/Diegonr1791/PHR-Back.git
cd PHR-Back
git switch develop
```

Descarga el código en una carpeta `PHR-Back`, te posiciona dentro y cambia a `develop`, la rama de trabajo.

**2. Crear tu archivo de variables de entorno**

```bash
cp .env.example .env
```

Copia la plantilla `.env.example` a `.env`, que es el archivo que lee la API al arrancar. Los valores por defecto ya apuntan al Postgres de `docker-compose.yml`, así que no hace falta cambiar nada para empezar. `.env` está en `.gitignore` y nunca se sube al repo.

En Windows (PowerShell) el equivalente es `Copy-Item .env.example .env`.

**3. Instalar Python y las dependencias**

```bash
uv sync
```

Lee `pyproject.toml` y `uv.lock`, descarga Python 3.12 si no lo tenés, crea el entorno virtual en `.venv/` e instala las dependencias exactas del lock, incluidas las de desarrollo (ruff, mypy, pytest). Volvé a correrlo cada vez que alguien cambie las dependencias.

**4. Levantar Postgres**

```bash
docker compose up -d db
```

Arranca solo el servicio `db` de `docker-compose.yml`: un Postgres 16 con usuario `phr`, contraseña `phr` y base `phr`, escuchando en `localhost:5432`. `-d` lo deja corriendo en segundo plano. Los datos se guardan en el volumen `pgdata`, así que sobreviven a reinicios.

Para comprobar que está listo:

```bash
docker compose ps
```

Muestra los contenedores del proyecto. Esperá a que `db` diga `healthy` (tarda unos segundos la primera vez).

**5. Aplicar las migraciones**

```bash
uv run alembic upgrade head
```

`uv run` ejecuta el comando dentro del entorno virtual del proyecto. `alembic upgrade head` aplica todas las migraciones pendientes hasta la última (`head`), creando o actualizando las tablas. También carga el catálogo de análisis. Corré este comando cada vez que bajes cambios que traigan migraciones nuevas.

**6. Crear tu usuario administrador (solo la primera vez)**

```bash
uv run python -m app.cli create-admin --email tu@email.com --name "Tu Nombre"
```

Crea una cuenta con rol `admin` e inicio de sesión con email y contraseña. La contraseña te la pide por teclado (dos veces y sin mostrarla), así no queda en el historial de la terminal. Tiene que tener al menos 10 caracteres, una letra y un número. Si el email ya existe, el comando avisa y no cambia nada. El consentimiento queda pendiente a propósito: la app lo pide en el primer ingreso.

**7. Levantar la API**

```bash
uv run uvicorn app.main:app --reload --port 8000
```

Arranca el servidor Uvicorn con la app definida en `app/main.py`. `--reload` reinicia el servidor automáticamente cada vez que guardás un archivo. `--port 8000` es el puerto que espera el frontend en local (su proxy de Vite manda `/api` a `localhost:8000`).

**8. Probar que funciona**

```bash
curl http://localhost:8000/health
curl http://localhost:8000/health/ready
```

El primero responde `{"status":"ok"}` si el proceso está vivo. El segundo responde `{"status":"ok","database":"ok"}` si además llega a Postgres; si la base está apagada devuelve `503`.

También podés abrir la documentación interactiva en <http://localhost:8000/docs>, donde se ven y prueban todos los endpoints.

**9. Apagar todo al terminar**

```bash
# En la terminal de la API: Ctrl + C
docker compose stop
```

`Ctrl + C` corta Uvicorn. `docker compose stop` detiene Postgres sin borrar los datos; la próxima vez arrancás desde el paso 4.

Si querés borrar la base y empezar de cero:

```bash
docker compose down -v
```

`down` elimina los contenedores y `-v` también el volumen `pgdata`, o sea **todos los datos locales**.

### Opción B: todo en Docker

```bash
cp .env.example .env        # solo la primera vez
docker compose up --build
```

`--build` construye la imagen de la API con el `Dockerfile` y después levanta `db` y `api`. La API espera a que Postgres esté sano, corre `alembic upgrade head` (ver `scripts/start.sh`) y queda en <http://localhost:8000>. Los logs de ambos servicios se ven en la misma terminal; `Ctrl + C` los detiene.

En esta opción no hay recarga automática: después de cambiar código hay que volver a correr `docker compose up --build`.

### Resumen rápido (ya configurado)

```bash
docker compose up -d db
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8000
```

## Variables de entorno

Se leen del entorno del sistema o del archivo `.env` (en ese orden de prioridad). Plantilla: [`.env.example`](.env.example).

| Variable | Obligatoria | Valor por defecto | Descripción |
|---|---|---|---|
| `ENVIRONMENT` | No | `local` | `local`, `staging` o `production`. En `production` se apagan `/docs` y `/openapi.json` |
| `DATABASE_URL` | Sí fuera de local | `postgresql+asyncpg://phr:phr@localhost:5432/phr` | Conexión a Postgres. Acepta la URL tal como la muestra Neon (`postgresql://...?sslmode=require`): la app la adapta sola al driver asyncpg |
| `LOG_LEVEL` | No | `INFO` | Nivel de logs |
| `PROXY_SECRET` | Sí en staging y production (mínimo 32 caracteres) | vacío | Secreto que envía el Worker de Cloudflare en `X-Proxy-Secret`. Fuera de local, la API rechaza con `403` toda petición que no lo traiga (salvo `GET /health`) y no arranca si falta. En local no se usa |
| `JWT_SECRET` | Sí en staging y production (mínimo 32 caracteres) | vacío (en local usa una clave fija de desarrollo) | Clave para firmar el JWT de la sesión. En Render se genera sola (`generateValue`). Cambiarla cierra todas las sesiones |
| `SESSION_DAYS` | No | `7` | Días de validez de la sesión (cookie `access_token`) |
| `REGISTRATION_ENABLED` | No | `true` | Con `false` el registro responde `registration_closed`. En staging está en `false` |
| `GOOGLE_CLIENT_ID` | Para login con Google | vacío | Client ID de OAuth de Google. Es público, no es un secreto |
| `TERMS_VERSION` | No | `2026-12` | Versión de los términos que se guarda al aceptar el consentimiento |
| `S3_ENDPOINT_URL`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | Para subir archivos en staging y production | vacías | Bucket privado de Cloudflare R2 con los archivos de los estudios. Sin las cuatro, las rutas de archivos responden `503 storage_unavailable`. En local no hacen falta |
| `LOCAL_STORAGE_DIR` | No | `.storage` | Carpeta de los archivos en local, cuando no hay un bucket configurado |
| `GEMINI_API_KEY` | Para leer estudios | vacía | Clave de la API de Gemini. Sin ella, pedir una lectura responde `503 ai_unavailable`. Con el plan gratuito, usar solo estudios inventados |
| `GEMINI_MODEL` | No | `gemini-3.5-flash-lite` | Modelo que lee los estudios |
| `AI_DAILY_LIMIT` | No | `20` | Lecturas por usuario cada 24 horas |
| `PORT` | No | `8000` | Puerto del contenedor. Render lo define solo |

Los errores de la API tienen el formato `{"code": "...", "message": "..."}` (ver `app/core/errors.py`).

## Migraciones de base de datos

Las migraciones viven en `alembic/versions/`. Alembic toma la URL de `DATABASE_URL`, así que siempre corren contra la base de tu `.env`.

```bash
# Crear una migración nueva comparando los modelos con la base actual
uv run alembic revision --autogenerate -m "create users table"

# Aplicar todas las migraciones pendientes
uv run alembic upgrade head

# Revertir la última migración aplicada
uv run alembic downgrade -1

# Ver en qué migración está la base
uv run alembic current

# Ver el historial de migraciones
uv run alembic history
```

Para que `--autogenerate` detecte un modelo nuevo, el módulo del modelo tiene que estar importado en `app/models/__init__.py`. Revisá siempre el archivo generado antes de commitearlo: Alembic no detecta todo (por ejemplo, renombres de columnas).

## Calidad de código y tests

Son los mismos chequeos que corre el CI en GitHub Actions (`.github/workflows/ci.yml`) en cada PR a `develop` o `main`. Conviene correrlos antes de cada push.

```bash
# Lint: busca errores y malas prácticas
uv run ruff check .

# Lint corrigiendo automáticamente lo que se pueda
uv run ruff check . --fix

# Formato: reescribe los archivos con el estilo del proyecto
uv run ruff format .

# Tipado estático estricto
uv run mypy app tests alembic/env.py

# Tests
uv run pytest

# Tests con detalle de cada uno
uv run pytest -v
```

Los tests de modelos y servicios usan **Postgres**: antes de `pytest` tiene que estar levantado (`docker compose up -d db`). Cada test corre dentro de una transacción que se revierte al terminar, así que no deja datos en tu base local. En el CI usan un Postgres 16 de servicio. Ningún test llama a Gemini, a Google ni a R2.

Además de estos chequeos, el CI verifica que no falte ninguna migración (`alembic check`), que se puedan revertir y volver a aplicar todas, y que la imagen Docker se construya y arranque.

## Endpoints disponibles

| Método | Ruta | Descripción |
|---|---|---|
| `GET` | `/health` | El proceso está vivo. No consulta la base. Lo usa Render como health check, por eso es la única ruta que no exige `X-Proxy-Secret` |
| `GET` | `/health/ready` | La API llega a la base. `200` si está bien, `503` si no |
| `GET` | `/v1/auth/config` | Registro abierto o cerrado, Client ID de Google y versión vigente de los términos |
| `GET` | `/v1/auth/csrf` | `204` y pone la cookie `csrf_token`. El frontend la llama al arrancar |
| `POST` | `/v1/auth/register` | Crea una cuenta local con consentimiento y abre la sesión. `201 UserMe` |
| `POST` | `/v1/auth/login` | Login con email y contraseña. `200 UserMe` y cookie de sesión |
| `POST` | `/v1/auth/google` | Login con Google: recibe el `id_token` de Google Identity Services. Vincula una cuenta local con el mismo email o crea una nueva (pide el consentimiento con `428 consent_required`). `200 UserMe` |
| `POST` | `/v1/auth/logout` | `204` y borra la cookie de sesión |
| `GET` | `/v1/users/me` | La cuenta logueada (`UserMe`), aunque tenga algo pendiente |
| `PATCH` | `/v1/users/me` | Edita el nombre o el avatar (URL `https`, `null` lo quita). Solo cambia los campos que vienen. `200 UserMe` |
| `POST` | `/v1/users/me/password` | Cambia la contraseña, corta las otras sesiones y renueva la cookie. `204` |
| `POST` | `/v1/users/me/consent` | Acepta la versión vigente de los términos. `200 UserMe` |
| `GET` | `/v1/admin/users` | Solo admin. Lista de cuentas con búsqueda por nombre o email (`q`), filtros `role` y `status` (`active`/`inactive`) y paginado (`page`, `page_size` hasta 100) |
| `GET` | `/v1/admin/users/{id}` | Solo admin. Detalle de una cuenta, con quién la desactivó. `404 user_not_found` si no existe |
| `GET` | `/v1/admin/users/{id}/audit` | Solo admin. Historial de acciones de los admins sobre la cuenta, del más nuevo al más viejo |
| `PATCH` | `/v1/admin/users/{id}` | Solo admin. Edita nombre, email y rol. No se puede cambiar el rol propio ni dejar la app sin admin activo |
| `POST` | `/v1/admin/users/{id}/deactivate` | Solo admin. Baja lógica: no se borra nada y se cierran las sesiones de la cuenta. No se puede desactivar la cuenta propia |
| `POST` | `/v1/admin/users/{id}/reactivate` | Solo admin. Vuelve a activar la cuenta |
| `POST` | `/v1/admin/users/{id}/temp-password` | Solo admin. Genera una contraseña temporal, la devuelve una sola vez (`Cache-Control: no-store`), obliga a cambiarla y cierra las sesiones de la cuenta |
| `POST` | `/v1/records` | Crea un estudio vacío, en estado `draft`. `201` |
| `GET` | `/v1/records` | Estudios propios, paginados (`page`, `page_size`). Se ordenan con `sort` (`study_date`, `laboratory`, `out_of_range_count`, `created_at`, `status` o `deleted_at`) y `order` (`asc` o `desc`); si no, del más nuevo al más viejo. Con `deleted=true`, los eliminados |
| `GET` | `/v1/records/{id}` | Datos de un estudio propio, sus archivos, los valores leídos y los avisos. `404 record_not_found` si no existe o es de otra persona |
| `PUT` | `/v1/records/{id}` | Guarda la revisión completa (fecha, laboratorio, notas y todos los valores) y confirma. También edita un estudio confirmado. Lleva la `revision` del detalle: si otra pestaña guardó antes, `409 record_changed` |
| `POST` | `/v1/records/{id}/archive` | Elimina un estudio (baja lógica). `204` |
| `POST` | `/v1/records/{id}/restore` | Recupera un estudio eliminado |
| `POST` | `/v1/records/{id}/files` | Sube un archivo (PDF, JPG, PNG o WEBP, hasta 20 MB y 10 por estudio). El cuerpo es el archivo mismo y el nombre va en `X-File-Name`, codificado como URL. Avisa en `duplicate_of` si ya está en otro estudio. `201` |
| `POST` | `/v1/records/{id}/files/{file_id}/remove` | Quita un archivo de un estudio en `draft` (baja lógica). `204` |
| `GET` | `/v1/records/{id}/files/{file_id}/content` | El archivo original |
| `POST` | `/v1/records/{id}/extract` | Pide la lectura con IA de un estudio en `draft`, o la reintenta si está en `failed`. Sigue en segundo plano. `202` |
| `GET` | `/v1/records/{id}/status` | Estado de la lectura, para consultarlo cada pocos segundos. También retoma una lectura cortada por un reinicio |
| `GET` | `/v1/biomarkers` | Catálogo de análisis: el general y los propios |
| `POST` | `/v1/biomarkers` | Agrega un análisis propio, para poder graficarlo. `409 biomarker_exists` si ya hay uno con ese nombre. `201` |
| `GET` | `/v1/evolution` | Datos de los gráficos de una sección (`section`), desde una fecha opcional (`from`): por análisis, sus valores confirmados en una misma unidad, la referencia de cada estudio y la variación |
| `GET` | `/v1/medication` | Medicación actual (la de la visita más nueva), con la fecha desde la que se toma cada dosis, y qué cambió en cada visita |
| `GET` | `/v1/medication/visits` | Visitas propias, de la más nueva a la más vieja, paginadas (`page`, `page_size`). Con `deleted=true`, las eliminadas |
| `POST` | `/v1/medication/visits` | Carga una visita con la lista completa de lo que se toma desde ese día. `422 visit_date_in_future` o `duplicate_medication`. `201` |
| `GET` | `/v1/medication/visits/{id}` | Una visita propia. `404 visit_not_found` si no existe o es de otra persona |
| `PUT` | `/v1/medication/visits/{id}` | Corrige una visita completa. Lleva la `revision` del detalle: si otra pestaña guardó antes, `409 visit_changed` |
| `POST` | `/v1/medication/visits/{id}/archive` | Elimina una visita (baja lógica). `204` |
| `POST` | `/v1/medication/visits/{id}/restore` | Recupera una visita eliminada. `409 visit_not_deleted` si no lo está |
| `GET` | `/docs` | Documentación interactiva (Swagger). Apagada en `production` |

Todo `POST`, `PUT` y `PATCH` necesita el header `X-CSRF-Token` con el valor de la cookie `csrf_token`, si no responde `403 csrf_failed`. Login, login con Google y registro admiten 5 intentos por minuto por IP (`429 too_many_attempts`). Los códigos de error de cada endpoint están en el documento de diseño técnico.

Para probarlos a mano con `curl` en local:

```bash
# 1. Pedir la cookie CSRF y guardarla en cookies.txt
curl -c cookies.txt http://localhost:8000/v1/auth/csrf

# 2. Login: manda la cookie y repite su valor en el header
curl -b cookies.txt -c cookies.txt \
  -H "X-CSRF-Token: $(awk '$6=="csrf_token"{print $7}' cookies.txt)" \
  -H "Content-Type: application/json" \
  -d '{"email": "vos@example.com", "password": "tu-contraseña"}' \
  http://localhost:8000/v1/auth/login

# 3. Ver la cuenta logueada
curl -b cookies.txt http://localhost:8000/v1/users/me
```

En staging, el frontend llama a la API por `https://phr-staging.diegonr1791.workers.dev/api/...` y el Worker de Cloudflare reenvía a Render quitando el prefijo `/api`. Por eso las rutas del backend no llevan `/api`.

## Ambientes y despliegue

| Ambiente | API | Base de datos |
|---|---|---|
| Local | `uv run uvicorn` o `docker compose` | Postgres en Docker |
| Staging | Render (Docker, plan Free), desde la rama `develop` | Neon (plan Free) |

El contenedor ejecuta `scripts/start.sh`, que aplica las migraciones y luego levanta Uvicorn en el puerto `PORT`.

### Staging en Render

La configuración del servicio está versionada en [`render.yaml`](render.yaml) (Render Blueprint):

- Servicio web `phr-back-staging`, Docker, plan Free, región Virginia.
- Despliega la rama `develop` **solo cuando el CI del commit terminó en verde** (`autoDeployTrigger: checksPass`).
- Health check en `/health`.
- Se cargan a mano en el panel: `DATABASE_URL`, las cuatro `S3_*` y `GEMINI_API_KEY`.
- Las genera Render con un valor aleatorio: `PROXY_SECRET` y `JWT_SECRET`.
- Están escritas en `render.yaml`: `ENVIRONMENT`, `LOG_LEVEL`, `REGISTRATION_ENABLED=false`, `GOOGLE_CLIENT_ID`, `GEMINI_MODEL`, `AI_DAILY_LIMIT` y `TERMS_VERSION`.
- Un cambio que solo toca documentación, tests o `.github/` no vuelve a desplegar.

Cambios en `render.yaml` se aplican al mergear en `develop` (Render sincroniza el Blueprint).

### Crear el admin en staging

Render Free no tiene consola, así que el comando se corre **desde tu máquina apuntando a Neon**. Primero mergeá a `develop` y esperá a que Render despliegue (el arranque aplica las migraciones). Después:

```bash
DATABASE_URL='<URL de conexión directa de Neon>' uv run python -m app.cli create-admin --email tu@email.com --name "Tu Nombre"
```

La variable vale solo para ese comando y no queda guardada en `.env`. Las comillas simples evitan que la terminal interprete los `&` de la URL.

### Seguridad del acceso

En staging la API no se usa directamente: todo pasa por el Worker de Cloudflare (`https://phr-staging.diegonr1791.workers.dev/api/...`), que agrega `X-Proxy-Secret`. Una petición directa a `*.onrender.com` sin ese header recibe `403 {"code": "forbidden", ...}`. La única excepción es `GET /health`, que no expone información.

Toda respuesta de la API lleva headers de seguridad (`app/core/security_headers.py`): `Cache-Control: no-store` para que los datos personales no queden en caché, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, HSTS y una `Content-Security-Policy` que no permite cargar nada (salvo en `/docs`, que necesita Swagger UI). Si una ruta define uno de esos headers, se respeta el de la ruta.

En el plan Free, Render apaga el servicio tras unos minutos sin uso; la primera petición después de eso puede tardar alrededor de un minuto. El frontend muestra "Iniciando el servidor" mientras tanto.

## Problemas comunes

**El contenedor no arranca y el log dice `PROXY_SECRET must be set`.** Con `ENVIRONMENT` distinto de `local`, la API exige `PROXY_SECRET` de al menos 32 caracteres. En local dejá `ENVIRONMENT=local`.

**`connection refused` al correr migraciones o en `/health/ready`.** Postgres no está levantado. Corré `docker compose up -d db` y esperá a que `docker compose ps` diga `healthy`.

**`port 5432 is already allocated`.** Ya tenés otro Postgres usando ese puerto. Apagalo, o cambiá el mapeo en `docker-compose.yml` a `"5433:5432"` y en tu `.env` usá `localhost:5433`.

**`address already in use` en el puerto 8000.** Hay otra API corriendo (puede ser la de la opción B). Cortala, o usá otro puerto con `--port 8001`.

**`ModuleNotFoundError` al correr un comando.** Lo corriste sin `uv run`, fuera del entorno virtual. Anteponé `uv run`, o corré `uv sync` si cambiaron las dependencias.

**La migración autogenerada sale vacía.** El modelo no está importado en `app/models/__init__.py`.

**La subida de archivos o la lectura con IA responden `503`.** `ai_unavailable` significa que falta `GEMINI_API_KEY`. `storage_unavailable`, que la API no llega al bucket o que falta alguna de las cuatro variables `S3_*` (hacen falta fuera de local).

## Cómo contribuir

- [CONTRIBUTING.md](CONTRIBUTING.md): nombres de ramas, formato de commits y cómo abrir un Pull Request.
- [CLAUDE.md](CLAUDE.md): contexto del proyecto, arquitectura, reglas de negocio y de seguridad. Es la guía que siguen los agentes de IA, y también sirve como referencia rápida para cualquiera que se sume.
