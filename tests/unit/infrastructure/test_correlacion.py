"""Contexto de correlación (H3): validación del id, contexto por tarea y filtro de logging."""
import logging

import pytest

from catering.infrastructure.correlacion import (
    CABECERA,
    FiltroDeCorrelacion,
    actual,
    es_valido,
    establecer,
    nuevo,
    valido_o_nuevo,
)


def test_la_cabecera_es_x_correlation_id():
    # Arrange / Act / Assert
    assert CABECERA == "X-Correlation-Id"


@pytest.mark.parametrize("valor", ["abc", "a.b_c-1", "A" * 64, "0f3e9c2a4b5d6e7f8091a2b3c4d5e6f7"])
def test_es_valido_acepta_letras_digitos_punto_guion_y_guion_bajo_hasta_64(valor):
    # Arrange / Act / Assert
    assert es_valido(valor)


@pytest.mark.parametrize("valor", [None, "", "con espacio", "A" * 65, "ñandú", "a/b", "x\n"])
def test_es_valido_rechaza_vacio_largo_o_con_caracteres_fuera_del_patron(valor):
    # Arrange / Act / Assert
    assert not es_valido(valor)


def test_nuevo_genera_32_hexadecimales_distintos_cada_vez():
    # Arrange / Act
    primero, segundo = nuevo(), nuevo()

    # Assert
    assert len(primero) == 32 and int(primero, 16) >= 0
    assert primero != segundo


def test_valido_o_nuevo_conserva_un_id_valido():
    # Arrange / Act / Assert
    assert valido_o_nuevo("pedido-123") == "pedido-123"


def test_valido_o_nuevo_reemplaza_un_id_invalido_por_uno_nuevo():
    # Arrange / Act
    resultado = valido_o_nuevo("no válido")

    # Assert
    assert resultado != "no válido"
    assert es_valido(resultado)


def test_sin_contexto_actual_es_none():
    # Arrange / Act / Assert
    assert actual() is None


def test_establecer_fija_el_id_dentro_del_bloque():
    # Arrange / Act
    with establecer("id-1"):
        dentro = actual()

    # Assert
    assert dentro == "id-1"


def test_establecer_restaura_el_valor_anterior_al_salir():
    # Arrange
    with establecer("exterior"):
        # Act
        with establecer("interior"):
            pass
        despues = actual()

    # Assert
    assert despues == "exterior"
    assert actual() is None


def _registro() -> logging.LogRecord:
    return logging.LogRecord("prueba", logging.INFO, __file__, 1, "mensaje", None, None)


def test_filtro_agrega_el_id_del_contexto_al_registro():
    # Arrange
    registro = _registro()

    # Act
    with establecer("id-log"):
        FiltroDeCorrelacion().filter(registro)

    # Assert
    assert registro.correlation_id == "id-log"


def test_filtro_sin_contexto_pone_un_guion():
    # Arrange
    registro = _registro()

    # Act
    deja_pasar = FiltroDeCorrelacion().filter(registro)

    # Assert
    assert deja_pasar
    assert registro.correlation_id == "-"
