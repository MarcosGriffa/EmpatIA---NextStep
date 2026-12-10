"""
test_explain_match.py — Tests del reintento y del respaldo en explain_match.

Prueba la LOGICA DE DECISION sin tocar la API de Groq: se reemplaza
_pedir_veredicto_al_llm por una funcion falsa que devuelve respuestas
preparadas. Asi se puede verificar los tres caminos posibles sin gastar
tokens ni depender de internet.

Los tres caminos:
  1. El modelo contesta bien de una            -> se devuelve y se cuenta.
  2. Contesta mal, se le avisa, corrige        -> se devuelve y se cuenta aparte.
  3. Contesta mal dos veces                    -> veredicto de respaldo.
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import esquemas  # noqa: E402
import semantic_match as sm  # noqa: E402

BUENA = '{"score": 75, "matches": ["Python"], "gaps": [], "explicacion": "Buen match."}'
MALA = '{"score": 150, "explicacion": "Se paso de rango."}'
NO_JSON = "Claro, aca va mi analisis del candidato..."

OFERTA = {"title": "Analista de Datos Jr", "company": "Acme", "description": "SQL y Python",
          "similarity": 0.62}


@pytest.fixture(autouse=True)
def _sin_api(monkeypatch):
    """Antes de cada test: contadores en cero y nada que llame a la API real."""
    esquemas.reiniciar_estadisticas()
    # _get_client() crearia un cliente de Groq y pediria la clave. No se usa
    # para nada en estos tests porque tambien reemplazamos la llamada.
    monkeypatch.setattr(sm, "_get_client", lambda: object())


def _respuestas(monkeypatch, *secuencia: str):
    """Hace que cada llamada al LLM devuelva el siguiente texto de la lista,
    y anota cuantas veces se llamo (para verificar que el reintento ocurre
    una sola vez y no en loop)."""
    llamadas = {"n": 0}

    def falso(_client, _mensajes):
        i = llamadas["n"]
        llamadas["n"] += 1
        return secuencia[min(i, len(secuencia) - 1)]

    monkeypatch.setattr(sm, "_pedir_veredicto_al_llm", falso)
    return llamadas


def test_camino_feliz(monkeypatch):
    llamadas = _respuestas(monkeypatch, BUENA)
    v = sm.explain_match("cv", dict(OFERTA))
    assert v["score"] == 75
    assert llamadas["n"] == 1                      # no reintento al pedo
    assert esquemas.ESTADISTICAS["validos_primer_intento"] == 1


def test_se_recupera_con_el_reintento(monkeypatch):
    """La respuesta llega mal, se le dice al modelo que fallo, y la segunda
    sale bien. El usuario nunca se entera."""
    llamadas = _respuestas(monkeypatch, MALA, BUENA)
    v = sm.explain_match("cv", dict(OFERTA))
    assert v["score"] == 75
    assert llamadas["n"] == 2
    assert esquemas.ESTADISTICAS["recuperados_con_reintento"] == 1
    assert esquemas.ESTADISTICAS["fallback_tras_reintento"] == 0


def test_el_reintento_le_dice_al_modelo_que_fallo(monkeypatch):
    """Verifica que el reintento no sea solo 'proba de nuevo': tiene que
    incluir la respuesta anterior y el detalle del campo que fallo."""
    vistos: list[list[dict]] = []

    def falso(_client, mensajes):
        vistos.append(mensajes)
        return BUENA if len(vistos) > 1 else MALA

    monkeypatch.setattr(sm, "_pedir_veredicto_al_llm", falso)
    sm.explain_match("cv", dict(OFERTA))

    segundo_pedido = vistos[1]
    assert segundo_pedido[-2]["role"] == "assistant"        # su propia respuesta
    assert segundo_pedido[-2]["content"] == MALA
    assert "score" in segundo_pedido[-1]["content"]         # que campo fallo


def test_dos_fallas_caen_al_respaldo(monkeypatch):
    """Si ni con la correccion sale bien, la busqueda NO se rompe: la oferta
    queda con el score de la etapa 1 (similarity 0.62 -> 62) y marcada."""
    llamadas = _respuestas(monkeypatch, MALA, NO_JSON)
    v = sm.explain_match("cv", dict(OFERTA))
    assert llamadas["n"] == 2                      # reintenta UNA vez, no en loop
    assert v["llm_error"] is True
    assert v["score"] == 62
    assert esquemas.ESTADISTICAS["fallback_tras_reintento"] == 1


def test_el_respaldo_recorta_scores_imposibles():
    """Si similarity viniera rara, el score se recorta a 0-100 en vez de
    hacer fallar la busqueda entera."""
    assert sm._veredicto_de_respaldo({"similarity": 9.9}, "x")["score"] == 100
    assert sm._veredicto_de_respaldo({"similarity": -5}, "x")["score"] == 0


def test_la_salida_siempre_tiene_la_misma_forma(monkeypatch):
    """Lo mas importante del escalon: gane, se recupere o falle, lo que sale
    de explain_match siempre tiene las mismas claves."""
    esperado = {"score", "matches", "gaps", "explicacion", "llm_error"}
    for secuencia in ([BUENA], [MALA, BUENA], [MALA, NO_JSON]):
        esquemas.reiniciar_estadisticas()
        _respuestas(monkeypatch, *secuencia)
        assert set(sm.explain_match("cv", dict(OFERTA))) == esperado
