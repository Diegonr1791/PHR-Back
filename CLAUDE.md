# CLAUDE.md — PHR-Back

Guía para quien trabaje en este repositorio, personas o agentes de IA. Leela antes de tocar código.

## Qué es este proyecto

API del **Sistema de Historia Clínica Personal (PHR)**: una aplicación de uso personal para guardar y consultar datos de salud, con un asistente basado en LLM (Gemini, plan gratuito) en módulos futuros.

- Este repo es **solo el backend**. El frontend web está en `Diegonr1791/PHR-Front`; la app mobile se hará aparte en React Native.
- Módulo actual del MVP: **Usuarios y Administración** (registro, login con email o Google, perfil, cambio de contraseña, panel de administración).
- Roadmap por fases: 0 Cuentas, 1 Modelo y contrato, 2 Maquetado, 3 Repos, 4 CI, 5 Esqueleto en staging, 6 Backend auth, 7 Frontend usuario, 8 Admin, 9 Validación y cierre.

## Forma de trabajo

- **Se avanza paso a paso y con aprobación.** Antes de empezar un paso nuevo, proponelo y esperá el ok. No se despliega ni se cambia nada de staging sin aprobación explícita.
- Se trabaja sobre **`develop`**: las ramas `feat/*`, `fix/*`, etc. salen de `develop` y vuelven por **Pull Request a `develop`**. `develop` es lo que corre en staging/QA. `main` solo recibe PRs de release desde `develop`. Nunca se pushea directo a `develop` ni a `main`. Ver [CONTRIBUTING.md](CONTRIBUTING.md).
- El CI (`.github/workflows/ci.yml`) tiene que estar en verde para mergear.
- Antes de abrir un PR, corré los chequeos de la sección [Comandos](#comandos) y contá en la descripción cómo lo verificaste.

## Idiomas

- **Código en inglés**: nombres de variables, funciones, clases, tablas, columnas, endpoints y códigos de error.
- **Comentarios y docstrings en español**, como la documentación.
- **Documentación, commits y PRs en español**: README, este archivo, descripciones de PR y mensajes de commit.
- **Errores con el formato del contrato**: `{"code": "invalid_credentials", "message": "..."}`. `code` es estable, en inglés y `snake_case`, y es lo que usa el frontend para elegir su texto. `message` es un texto corto en español de respaldo (`app/core/errors.py`). Se lanzan con `AppError(status, code)`. Los 422 de validación devuelven `errors: [{field, type}]` y **nunca** repiten los valores enviados.

## Stack

Python 3.12 · FastAPI · SQLAlchemy 2 async (asyncpg) · Alembic · Pydantic v2 · pydantic-settings · uv · Ruff · mypy estricto · pytest. Postgres 16 (Neon en staging), Docker en Render.

Para la autenticación (Fase 6): bcrypt (directo, sin passlib, que está sin mantenimiento), PyJWT y google-auth. El rate limit es propio, sin slowapi. Política de contraseñas en `app/core/passwords.py`: mínimo 10 caracteres, al menos una letra y un número, máximo 72 bytes.

## Comandos

```bash
uv sync                                          # instalar dependencias
docker compose up -d db                          # Postgres local
uv run alembic upgrade head                      # aplicar migraciones
uv run uvicorn app.main:app --reload --port 8000 # levantar la API

uv run ruff check .                              # lint
uv run ruff format .                             # formato
uv run mypy app tests alembic/env.py             # tipos
uv run pytest                                    # tests  (necesita Postgres levantado)
uv run python -m app.cli create-admin --email ... --name "..."  # admin inicial
```

## Arquitectura

```
app/api/routes/  -> recibe la petición, valida con schemas, llama a services
app/schemas/     -> modelos Pydantic de entrada y salida (nunca exponer modelos ORM)
app/services/    -> lógica de negocio y reglas; única capa que usa la sesión de DB
app/models/      -> tablas SQLAlchemy
app/db/          -> engine, sesión y Base
app/core/        -> configuración, seguridad y utilidades transversales
```

- Las rutas son delgadas: no tienen lógica de negocio ni consultas SQL.
- Las rutas del backend **no llevan el prefijo `/api`**: lo agrega y lo quita el proxy (Vite en local, Worker de Cloudflare en staging).
- Todo es async. No uses drivers ni librerías bloqueantes dentro de los endpoints.
- La configuración se lee solo a través de `get_settings()`. Nunca se usa `os.environ` directo.

## Reglas de negocio que no se negocian

1. **Solo bajas lógicas.** Nunca se borra un usuario ni un dato de salud. "Desactivar" pone `is_active = false`, registra `deactivated_at` y `deactivated_by`, e incrementa `token_version` para cerrar sus sesiones. No existe un endpoint `DELETE` de usuarios.
2. **Siempre tiene que quedar al menos un admin activo** (`last_admin`). Un admin no puede desactivarse a sí mismo (`cannot_deactivate_self`) ni cambiar su propio rol (`cannot_change_own_role`).
3. **Toda acción de un admin sobre otro usuario se audita** en `admin_audit_log`, con `changes` en JSONB con el formato `{"campo": {"old": ..., "new": ...}}`.
4. **Emails normalizados**: se guardan en minúsculas y son únicos.
5. **Consentimiento obligatorio**: no se crea una cuenta sin `consent_accepted_at` y `terms_version`. Por Google, si falta, se responde `428 consent_required`.
6. **Registro configurable**: con `REGISTRATION_ENABLED=false` (staging) el registro responde `registration_closed`.
7. **Catálogos con `CHECK`** en la base (`role`, `auth_provider`), no con tablas aparte.

## Seguridad y datos sensibles

Se manejan **datos de salud** (Ley 25.326 de Protección de Datos Personales, Argentina). Por eso:

- **Sesión**: JWT con solo `sub` y `tv` (token_version), en una cookie `access_token` httpOnly, `Secure`, `SameSite=Lax`, `Path=/` y **sin atributo `Domain`**. Nunca se devuelve el token en el cuerpo de la respuesta.
- **CSRF**: double-submit con la cookie `csrf_token` y el header `X-CSRF-Token` en todo método que modifica datos. `GET /auth/csrf` emite la cookie.
- **Proxy**: fuera de `ENVIRONMENT=local`, toda petición tiene que traer `X-Proxy-Secret` igual a `PROXY_SECRET`. La IP real del cliente llega en `X-Forwarded-For`, puesta por el Worker de Cloudflare.
- **Rate limit** en login y registro (5 por minuto por IP) → `too_many_attempts`. Lo implementa `app/core/rate_limit.py` (en memoria, sin slowapi).
- **Dependencias de usuario** (`app/api/deps.py`): `CurrentUser` por defecto (cuenta lista); `AnyUser` solo en `/users/me`, `/auth/logout` y los endpoints que resuelven algo pendiente (consentimiento, contraseña); `AdminUser` para administración. Rol, `is_active` y `token_version` se leen de la base en cada request.
- **CSRF**: los routers con métodos que modifican datos llevan `dependencies=[Depends(require_csrf)]`.
- **Contraseñas**: solo hash bcrypt. Nunca se loguean ni se devuelven. La contraseña temporal que genera un admin se muestra una única vez.
- **Logs sin datos personales**: no loguees emails, nombres, tokens, cookies ni cuerpos de petición. Usá el id del usuario.
- **Secretos** solo en variables de entorno. Nunca en el código, en los tests ni en `.env.example`.
- Mensajes de error que no filtren información: por ejemplo, el login no dice si el email existe.

## Base de datos y migraciones

- Todo cambio de esquema va con su migración de Alembic en el mismo PR. Nunca se edita una migración que ya llegó a `develop`; se crea una nueva.
- Revisá siempre lo que genera `--autogenerate` antes de commitear.
- Un modelo nuevo tiene que importarse en `app/models/__init__.py`, o Alembic no lo ve.
- `scripts/start.sh` aplica las migraciones al arrancar el contenedor, así que tienen que ser seguras de correr en staging.
- Las tablas del modelo futuro (por ejemplo `medical_profiles`) no se crean hasta que llegue su módulo.

## Tests

- Cada endpoint nuevo lleva tests del caso feliz y de **cada código de error** que puede devolver.
- Los tests no dependen del orden ni de datos de otros tests.
- Nunca se saltea, se desactiva ni se marca como `xfail` un test para que el CI pase.

## Qué no hacer

- No agregar dependencias sin necesidad. Si hace falta una, se justifica en el PR.
- No devolver modelos ORM directamente desde una ruta.
- No exponer `/docs` en `production`.
- No cambiar el contrato de la API (rutas, campos, códigos de error) sin actualizar el documento de diseño técnico y avisar en el PR.
