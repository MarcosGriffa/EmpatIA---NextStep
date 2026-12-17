"""
test_uso.py — Tests de la medicion de gasto por oferta (paso 0 del escalon 1).

Lo que se verifica es lo que fallaba antes: que cuando hay reintento se
cuenten LAS DOS llamadas al modelo, no solo la ultima. Sin esto, la
comparacion antes/despues de la migracion daria numeros falsos.

No toca ninguna API: se reemplaza el cliente de Groq por uno falso que
devuelve respuestas preparadas con su consumo de tokens.
"""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import esquemas  # noqa: E402
import semantic_match as sm  # noqa: E402

BUENA = '{"score": 75, "matches": ["Python"], "gaps": [], "explicacion": "Buen match."}'
MALA = '{"score": 150, "explicacion": "Se paso de rango."}'
OFERTA = {"title": "Analista de Datos Jr", "company": "Acme", "description": "SQL y Python",
          "similarity": 0.62}


class ClienteFalso:
    """Imita client.chat.completions.create(...) de Groq: devuelve, en orden,
    las respuestas que se le pasan, cada una con 100 tokens de entrada, 40 de
    salida y 10 de razonamiento."""

    def __init__(self, *respuestas: str):
        self.chat = self
        self.completions = self
        self._respuestas = list(respuestas)

    def create(self, **_kw):
        texto = self._respuestas.pop(0)
        uso = SimpleNamespace(
            prompt_tokens=100, completion_tokens=40,
            completion_tokens_details=SimpleNamespace(reasoning_tokens=10),
        )
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=texto))], usage=uso,
        )


@pytest.fixture(autouse=True)
def _limpio():
    esquemas.reiniciar_estadisticas()


def test_una_llamada_se_cuenta_una_vez(monkeypatch):
    monkeypatch.setattr(sm, "_get_client", lambda: ClienteFalso(BUENA))
    sm.explain_match("cv", dict(OFERTA))
    uso = sm.uso_ultima_llamada()
    assert uso["requests"] == 1
    assert uso["tokens_in"] == 100
    assert uso["tokens_out"] == 40
    assert uso["tokens_razonamiento"] == 10


def test_el_reintento_suma_las_dos_llamadas(monkeypatch):
    """El bug que arregla este paso: antes se contaba solo la segunda."""
    monkeypatch.setattr(sm, "_get_client", lambda: ClienteFalso(MALA, BUENA))
    sm.explain_match("cv", dict(OFERTA))
    uso = sm.uso_ultima_llamada()
    assert uso["requests"] == 2
    assert uso["tokens_in"] == 200
    assert uso["tokens_out"] == 80


def test_cada_oferta_arranca_de_cero(monkeypatch):
    """El contador no arrastra lo de la oferta anterior."""
    monkeypatch.setattr(sm, "_get_client", lambda: ClienteFalso(MALA, BUENA))
    sm.explain_match("cv", dict(OFERTA))
    monkeypatch.setattr(sm, "_get_client", lambda: ClienteFalso(BUENA))
    sm.explain_match("cv", dict(OFERTA))
    assert sm.uso_ultima_llamada()["requests"] == 1
