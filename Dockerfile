# --- Base ---
# Fijada por digest: un rebuild no cambia la base sin aviso.
# Para actualizarla: docker buildx imagetools inspect python:3.12-slim → copiar el Digest.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# --- Herramientas ---
COPY --from=ghcr.io/astral-sh/uv:0.12.7 /uv /uvx /bin/

# --- Usuario de runtime ---
# La imagen se construye como root y corre como `app` (uid 10001), que solo lee lo que se copió.
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

WORKDIR /app

# .venv/bin en el PATH: uvicorn y alembic se ejecutan sin `uv run`, que podría sincronizar al arrancar.
# El bytecode se compila en el build; en runtime no se escribe nada (todo es solo lectura para `app`).
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1

# --- Dependencias (capa cacheada: no se invalida al editar el código) ---
# --frozen: versiones exactas de uv.lock. --no-build: ninguna dependencia se compila desde sdist.
# Sin --no-dev a propósito: alembic vive en el grupo dev y `catering_migrate` lo necesita.
# El grupo `test` (pytest, pact-python) se excluye.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-build --no-install-project --no-group test

# --- Código y migraciones ---
COPY src/ ./src/
COPY main.py alembic.ini ./
COPY migrations/ ./migrations/

# --- Proyecto (rápido: las dependencias ya están) ---
RUN uv sync --frozen --no-build --no-group test

# --- Runtime ---
USER app

EXPOSE 8000

CMD ["uvicorn", "catering.presentation.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
