# Cómo contribuir

## Ramas

`main` siempre tiene código funcionando y es lo que se despliega. No se pushea directo a `main`: todo entra por Pull Request.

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

1. Creá la rama desde `main` actualizado.
2. Hacé commits chicos y con sentido.
3. Antes de abrir el PR, corré:
   ```bash
   uv run ruff check . && uv run ruff format --check . && uv run mypy app tests alembic/env.py && uv run pytest
   ```
4. Abrí el PR completando la plantilla: qué cambia, cómo se verificó y qué queda afuera.
5. Se mergea cuando el CI está en verde y el PR está aprobado.
6. Después de mergear, borrá la rama.
