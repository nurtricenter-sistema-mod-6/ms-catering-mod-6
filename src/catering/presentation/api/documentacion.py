"""Documentación OpenAPI solo en desarrollo (R-10).

`/docs`, `/redoc` y `/openapi.json` son anónimos: fuera de `APP_ENV=development` no se
publican, así el puerto directo del contenedor no expone el contrato sin token.
`app.openapi()` sigue generando el esquema (lo usan los tests de composición).
"""

ENTORNO_DE_DESARROLLO = "development"


def opciones_de_documentacion(app_env: str) -> dict[str, None]:
    """Argumentos de `FastAPI(...)` que apagan la documentación fuera de desarrollo."""
    if app_env == ENTORNO_DE_DESARROLLO:
        return {}
    return {"docs_url": None, "redoc_url": None, "openapi_url": None}
