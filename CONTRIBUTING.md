# Cómo contribuir

## Ramas

| Rama | Qué tiene | Dónde corre |
|---|---|---|
| `develop` | Rama de trabajo. Todo lo nuevo se integra acá | Local y staging/QA |
| `main` | Versión estable. Solo recibe PRs de release desde `develop` | Producción (más adelante) |

Ninguna de las dos recibe pushes directos: todo entra por Pull Request y con el CI en verde.

```
feat/login-endpoint ──PR──▶ develop ──PR de release──▶ main
fix/email-case      ──PR──▶ develop
```

Las ramas de trabajo salen de `develop` y vuelven a `develop`:

| Prefijo | Para qué | Ejemplo |
|---|---|---|
| `feat/` | Funcionalidad nueva | `feat/login-endpoint` |
| `fix/` | Corrección de un error | `fix/email-case-sensitive` |
| `chore/` | Configuración, dependencias, tooling | `chore/update-fastapi` |
| `docs/` | Solo documentación | `docs/readme-migrations` |
| `refactor/` | Cambio interno sin cambiar comportamiento | `refactor/user-service` |
| `test/` | Solo tests | `test/admin-audit-log` |

Nombres de rama en inglés, en minúsculas y con guiones.

## Commits

Se usa [Conventional Commits](https://www.conventionalcommits.org/es/v1.0.0/), con el tipo en inglés y la descripción en español:

```
<tipo>(<alcance opcional>): <descripción en imperativo>
```

```
feat(auth): agrega login con email y contraseña
fix(admin): impide desactivar al último admin
chore: actualiza dependencias
docs: explica cómo crear una migración
test(users): cubre el cambio de contraseña obligatorio
```

Tipos: `feat`, `fix`, `chore`, `docs`, `refactor`, `test`, `ci`, `perf`. Si el cambio rompe compatibilidad, se agrega `!` después del tipo (`feat!: ...`) y se explica en el cuerpo.

## Pull Requests

1. Creá la rama desde `develop` actualizado:
   ```bash
   git switch develop
   git pull
   git switch -c feat/mi-cambio
   ```
2. Hacé commits chicos y con sentido.
3. Antes de abrir el PR, corré:
   ```bash
   uv run ruff check . && uv run ruff format --check . && uv run mypy app tests alembic/env.py && uv run pytest
   ```
4. Abrí el PR **contra `develop`** completando la plantilla: qué cambia, cómo se verificó y qué queda afuera.
5. Se mergea cuando el CI está en verde.
6. Después de mergear, borrá la rama.

## Release a `main`

Cuando `develop` está probado en staging y se quiere pasar a producción, se abre un PR de `develop` a `main` titulado `release: <descripción>`. Se mergea con **merge commit** (no squash) para que `main` y `develop` compartan historia.

## CI

GitHub Actions (`.github/workflows/ci.yml`) corre en cada PR a `develop` o `main`, y en cada push a `develop`:

- **Lint y tipos**: Ruff (lint y formato) y mypy.
- **Tests y migraciones**: aplica las migraciones contra un Postgres 16, verifica que no falte ninguna (`alembic check`), las revierte y reaplica, y corre pytest.
- **Build de la imagen**: construye el Dockerfile y comprueba que la API arranca y responde `/health`.

Si el CI falla, el PR no se mergea: se corrige en la misma rama y se vuelve a pushear. Para reproducirlo en local:

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy app tests alembic/env.py && uv run pytest
```
