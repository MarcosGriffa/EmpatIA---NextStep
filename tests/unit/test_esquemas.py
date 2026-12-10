"""
test_esquemas.py — Tests del contrato Veredicto (esquemas.py).

Estos SI usan pytest, a diferencia de los tests viejos de tests/, que son
scripts que se corren a mano con `python tests/test_x.py`. Por eso viven en
tests/unit/: los de tests/ ejecutan codigo al importarse (no tienen guarda
`if __name__ == "__main__"`), asi que apuntar pytest a tests/ los dispararia
solos. No se tocaron; cuando convenga, se migran de a uno.

Corré:  pytest
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from esquemas import (  # noqa: E402
    ESTADISTICAS,
    Veredicto,
    VeredictoInvalido,
    parsear_veredicto,
    reiniciar_estadisticas,
    resumen_validacion,
)

# Una respuesta bien formada, como la que devuelve el modelo cuando todo va bien.
VALIDO = """
{"score": 82, "matches": ["Usa Python y SQL a diario"], "gaps": ["No menciona Power BI"],
 "explicacion": "Buen match: mismo puesto y nivel junior."}
"""


# ---------------------------------------------------------------------------
# Lo que ya andaba: que siga andando
# ---------------------------------------------------------------------------

def test_respuesta_valida_se_parsea():
    v = parsear_veredicto(VALIDO)
    assert v.score == 82
    assert v.matches == ["Usa Python y SQL a diario"]
    assert v.explicacion.startswith("Buen match")
    assert v.llm_error is False


# ---------------------------------------------------------------------------
# Los cuatro agujeros que motivaron todo esto
# ---------------------------------------------------------------------------

def test_score_no_numerico_es_rechazado():
    """Antes esto pasaba derecho a la web. 'ochenta' no es un numero."""
    with pytest.raises(VeredictoInvalido):
        parsear_veredicto('{"score": "ochenta", "explicacion": "x"}')


@pytest.mark.parametrize("fuera_de_rango", [150, -20, 101])
def test_score_fuera_de_rango_es_rechazado(fuera_de_rango):
    """No habia NADA que limitara el score a 0-100."""
    with pytest.raises(VeredictoInvalido):
        parsear_veredicto(f'{{"score": {fuera_de_rango}, "explicacion": "x"}}')


def test_falta_explicacion_es_rechazado():
    """explicacion es el texto que ve el usuario: sin eso el veredicto no sirve."""
    with pytest.raises(VeredictoInvalido):
        parsear_veredicto('{"score": 70, "matches": [], "gaps": []}')


def test_explicacion_vacia_es_rechazada():
    with pytest.raises(VeredictoInvalido):
        parsear_veredicto('{"score": 70, "explicacion": "   "}')


def test_matches_como_texto_es_rechazado():
    """El modelo a veces manda un string donde el esquema pide una lista."""
    with pytest.raises(VeredictoInvalido):
        parsear_veredicto('{"score": 70, "matches": "varias cosas", "explicacion": "x"}')


def test_texto_que_no_es_json_es_rechazado():
    with pytest.raises(VeredictoInvalido):
        parsear_veredicto("Claro! Aca va el analisis del candidato...")


# ---------------------------------------------------------------------------
# Decisiones 2 y 3: permisividad y mensajes de correccion
# ---------------------------------------------------------------------------

def test_campos_de_mas_se_ignoran():
    """Decision 3: permisivo con lo que sobra. Un 'confianza' extra no rompe."""
    v = parsear_veredicto(
        '{"score": 60, "explicacion": "ok", "confianza": 0.9, "modelo": "llama-3.3"}'
    )
    assert v.score == 60
    assert not hasattr(v, "confianza")


def test_matches_y_gaps_ausentes_quedan_vacios():
    """El prompt pide '0 a 3' gaps: omitir la clave NO es un error, y forzar
    un reintento por eso seria gastar una llamada paga al pedo."""
    v = parsear_veredicto('{"score": 45, "explicacion": "Puesto relacionado."}')
    assert v.matches == []
    assert v.gaps == []


def test_score_numerico_como_texto_se_convierte():
    """'80' y 80.0 son el mismo numero escrito distinto: toleramos eso."""
    assert parsear_veredicto('{"score": "80", "explicacion": "x"}').score == 80
    assert parsear_veredicto('{"score": 80.0, "explicacion": "x"}').score == 80


def test_lista_de_un_elemento_se_desenvuelve():
    """Error comun y barato de arreglar: el modelo envuelve el objeto en una
    lista. Lo desarmamos en vez de gastar un reintento."""
    v = parsear_veredicto('[{"score": 90, "explicacion": "Excelente match."}]')
    assert v.score == 90


def test_el_error_trae_instruccion_para_el_modelo():
    """Lo que hace util al reintento: el mensaje de error se convierte en una
    instruccion concreta, en castellano, que nombra el campo que fallo."""
    with pytest.raises(VeredictoInvalido) as exc:
        parsear_veredicto('{"score": 150, "explicacion": "x"}')
    instruccion = exc.value.instruccion
    assert "score" in instruccion
    assert "JSON" in instruccion


# ---------------------------------------------------------------------------
# Contadores (decision 2b)
# ---------------------------------------------------------------------------

def test_contadores_registran_json_invalido():
    reiniciar_estadisticas()
    with pytest.raises(VeredictoInvalido):
        parsear_veredicto("no soy json")
    assert ESTADISTICAS["json_invalido"] == 1


def test_resumen_sin_llamadas_no_rompe():
    reiniciar_estadisticas()
    assert "sin llamadas" in resumen_validacion()


def test_veredicto_de_respaldo_cumple_el_contrato():
    """El veredicto de respaldo pasa por el mismo modelo, asi que el resto
    del codigo siempre ve la misma forma."""
    v = Veredicto(score=0, explicacion="No se pudo generar.", llm_error=True)
    d = v.model_dump()
    assert set(d) == {"score", "matches", "gaps", "explicacion", "llm_error"}
    assert d["llm_error"] is True
