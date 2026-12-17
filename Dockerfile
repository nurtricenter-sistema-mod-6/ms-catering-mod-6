# Imagen base fijada por digest (índice multi-arquitectura): un rebuild no cambia la base sin aviso.
# Para actualizarla: docker buildx imagetools inspect python:3.12-slim  → copiar el Digest.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# despeus de actualizar se realiza una limpieza de cache para reducir el tamaño de la imagen final
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

# uv: gestor de dependencias/entorno del proyecto
COPY --from=ghcr.io/astral-sh/uv:0.12.7 /uv /uvx /bin/

# Usuario sin privilegios para correr la API y las migraciones (la imagen no corre como root)
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --create-home --shell /usr/sbin/nologin app

WORKDIR /app
RUN chown app:app /app
USER app

# El entorno ya queda sincronizado en el build: `uv run` no vuelve a sincronizar al arrancar
ENV UV_NO_SYNC=1

COPY --chown=app:app pyproject.toml uv.lock ./
# Capa cacheada: solo dependencias. No se invalida al editar el codigo.
# Sin --no-dev a proposito: alembic vive en [dependency-groups] dev y el
# servicio de migraciones lo necesita dentro de la imagen. El grupo `test`
# (pytest, pact-python) si se excluye: no hace falta en runtime.
RUN uv sync --frozen --no-install-project --no-group test

# Codigo y archivos necesarios para correr la app y las migraciones
COPY --chown=app:app src/ ./src/
COPY --chown=app:app main.py alembic.ini ./
COPY --chown=app:app migrations/ ./migrations/

# Instala el proyecto en si (rapido: las dependencias ya estan)
RUN uv sync --frozen --no-group test

EXPOSE 8000

# Arranque de la API escuchando en todas las interfaces del contenedor (0.0.0.0)
CMD ["uv", "run", "uvicorn", "catering.presentation.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
