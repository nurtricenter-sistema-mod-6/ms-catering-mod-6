FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

COPY --from=ghcr.io/astral-sh/uv:0.12.7 /uv /uvx /bin/

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --create-home --shell /usr/sbin/nologin app

WORKDIR /app
RUN chown app:app /app
USER app

ENV PATH="/app/.venv/bin:$PATH"

COPY --chown=app:app pyproject.toml uv.lock ./
RUN uv sync --frozen --no-build --no-install-project --no-group test

# Codigo y archivos necesarios para correr la app y las migraciones
COPY --chown=app:app src/ ./src/
COPY --chown=app:app main.py alembic.ini ./
COPY --chown=app:app migrations/ ./migrations/

# Instala el proyecto en si (rapido: las dependencias ya estan)
RUN uv sync --frozen --no-build --no-group test

EXPOSE 8000

# Arranque de la API escuchando en todas las interfaces del contenedor (0.0.0.0)
CMD ["uvicorn", "catering.presentation.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
