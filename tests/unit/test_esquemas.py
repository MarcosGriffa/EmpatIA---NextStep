"""
test_esquemas.py — Tests del contrato del veredicto (esquemas.py).

Estos SI usan pytest, a diferencia de los tests viejos de tests/, que son
scripts que se corren a mano con `python tests/test_x.py`. Por eso viven en
tests/unit/: los de tests/ ejecutan codigo al importarse (no tienen guarda
`if __name__ == "__main__"`), asi que apuntar pytest a tests/ los dispararia
solos.

Cambio del escalon 1 (17/12/2026): el parseo del texto del modelo
(parsear_veredicto) se saco, porque ahora lo hace Pydantic AI. Lo que se
sigue probando aca es el CONTRATO en si: que reglas tiene un veredicto
valido. Es el mismo contrato que Pydantic AI le aplica a la respuesta del
modelo, asi que si estos tests pasan, esas reglas se cumplen en produccion.

Corré:  pytest
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from esquemas import Veredicto, VeredictoLLM, reiniciar_estadisticas, resumen_validacion

VALIDO = {
    "score": 82,
    "matches": ["Usa Python y SQL a diario"],
    "gaps": ["No menciona Power BI"],
    "explicacion": "Buen match: mismo puesto y nivel junior.",
}


# ---------------------------------------------------------------------------
# Lo que ya andaba: que siga andando
# ---------------------------------------------------------------------------

def test_respuesta_valida_se_acepta():
    v = VeredictoLLM.model_validate(VALIDO)
    assert v.score == 82
    assert v.matches == ["Usa Python y SQL a diario"]
    assert v.explicacion.startswith("Buen match")


# ---------------------------------------------------------------------------
# Los cuatro agujeros que motivaron el escalon 0
# ---------------------------------------------------------------------------

def test_score_no_numerico_es_rechazado():
    """'ochenta' no es un numero."""
    with pytest.raises(ValidationError):
        VeredictoLLM.model_validate({"score": "ochenta", "explicacion": "x"})


@pytest.mark.parametrize("fuera_de_rango", [150, -20, 101])
def test_score_fuera_de_rango_es_rechazado(fuera_de_rango):
    with pytest.raises(ValidationError):
        VeredictoLLM.model_validate({"score": fuera_de_rango, "explicacion": "x"})


def test_falta_explicacion_es_rechazado():
    with pytest.raises(ValidationError):
        VeredictoLLM.model_validate({"score": 70, "matches": [], "gaps": []})


def test_explicacion_vacia_es_rechazada():
    """Solo espacios cuenta como vacia (str_strip_whitespace los saca)."""
    with pytest.raises(ValidationError):
        VeredictoLLM.model_validate({"score": 70, "explicacion": "   "})


def test_matches_como_texto_es_rechazado():
    with pytest.raises(ValidationError):
        VeredictoLLM.model_validate({"score": 70, "matches": "varias cosas", "explicacion": "x"})


# ---------------------------------------------------------------------------
# Lo que se tolera a proposito (decision 3)
# ---------------------------------------------------------------------------

def test_campos_de_mas_se_ignoran():
    v = VeredictoLLM.model_validate({**VALIDO, "confianza": "alta"})
    assert not hasattr(v, "confianza")


def test_matches_y_gaps_ausentes_quedan_vacios():
    """El prompt pide '0 a 3' gaps: omitirlos no es un error."""
    v = VeredictoLLM.model_validate({"score": 45, "explicacion": "Puesto relacionado."})
    assert v.matches == [] and v.gaps == []


def test_score_numerico_como_texto_se_convierte():
    """'80' y 80.0 son el mismo numero escrito distinto: se aceptan."""
    assert VeredictoLLM.model_validate({"score": "80", "explicacion": "x"}).score == 80
    assert VeredictoLLM.model_validate({"score": 80.0, "explicacion": "x"}).score == 80


# ---------------------------------------------------------------------------
# Lo que ve el modelo vs. lo que sale del motor
# ---------------------------------------------------------------------------

def test_el_esquema_del_modelo_no_incluye_llm_error():
    assert "llm_error" not in VeredictoLLM.model_json_schema()["properties"]


def test_las_descripciones_llegan_al_esquema():
    """Las description de cada campo son instrucciones para el modelo: el
    esquema que Pydantic AI le manda tiene que traerlas."""
    props = VeredictoLLM.model_json_schema()["properties"]
    assert "2 a 4" in props["matches"]["description"]
    assert "0 a 3" in props["gaps"]["description"]


def test_veredicto_de_respaldo_cumple_el_contrato():
    """El veredicto de respaldo pasa por el mismo modelo, asi que el resto
    del codigo siempre ve la misma forma."""
    v = Veredicto(score=0, explicacion="No se pudo generar.", llm_error=True)
    d = v.model_dump()
    assert set(d) == {"score", "matches", "gaps", "explicacion", "llm_error"}
    assert d["llm_error"] is True


# ---------------------------------------------------------------------------
# Contadores
# ---------------------------------------------------------------------------

def test_resumen_sin_llamadas_no_rompe():
    reiniciar_estadisticas()
    assert "sin llamadas" in resumen_validacion()


# ---------------------------------------------------------------------------
# La variante con los campos en otro orden (18/12/2026)
# ---------------------------------------------------------------------------

_CASOS = [
    VALIDO,
    {"score": "80", "explicacion": "x"},
    {"score": 150, "explicacion": "x"},
    {"score": "ochenta", "explicacion": "x"},
    {"score": 70, "explicacion": "   "},
    {"score": 70, "matches": "texto", "explicacion": "x"},
    {"score": 45, "explicacion": "ok", "confianza": "alta"},
]


@pytest.mark.parametrize("caso", _CASOS)
def test_las_dos_variantes_aceptan_y_rechazan_lo_mismo(caso):
    """Cambiar el orden de los campos no puede cambiar las reglas."""
    from esquemas import VeredictoLLMAnalisisPrimero

    def resultado(clase):
        try:
            return clase.model_validate(caso).model_dump()
        except ValidationError:
            return "rechazado"

    assert resultado(VeredictoLLM) == resultado(VeredictoLLMAnalisisPrimero)
