"""R-10: `/docs`, `/redoc` y `/openapi.json` solo se publican con `APP_ENV=development`.

En el compose el servicio corre con `APP_ENV=docker` y su puerto directo (8020) queda
sin documentación anónima; el camino normal es el gateway.
"""

import pytest

from catering.presentation.api.documentacion import opciones_de_documentacion


def test_en_development_se_publican_las_rutas_por_defecto():
    # Act
    opciones = opciones_de_documentacion("development")

    # Assert
    assert opciones == {}


@pytest.mark.parametrize("entorno", ["docker", "production", ""])
def test_fuera_de_development_no_se_publica_ninguna_ruta_de_documentacion(entorno):
    # Act
    opciones = opciones_de_documentacion(entorno)

    # Assert
    assert opciones == {"docs_url": None, "redoc_url": None, "openapi_url": None}
