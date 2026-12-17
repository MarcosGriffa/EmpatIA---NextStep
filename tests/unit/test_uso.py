"""
test_uso.py — Tests de la medicion de gasto por oferta (paso 0 del escalon 1).

Lo que se verifica es lo que fallaba antes: que cuando hay reintento se
cuenten TODAS las llamadas al modelo, no solo la ultima. Sin esto, la
comparacion antes/despues de la migracion daria numeros falsos.

El modelo es falso (ver conftest.py): cada respuesta "cuesta" 100 tokens de
entrada y 40 de salida.
"""

from __future__ import annotations

from conftest import BUENA, MALA

import semantic_match as sm

OFERTA = {"title": "Analista de Datos Jr", "company": "Acme", "description": "SQL y Python",
          "similarity": 0.62}


def test_una_llamada_se_cuenta_una_vez(llm):
    llm(BUENA)
    sm.explain_match("cv", dict(OFERTA))
    uso = sm.uso_ultima_llamada()
    assert uso["requests"] == 1
    assert uso["tokens_in"] == 100
    assert uso["tokens_out"] == 40


def test_el_reintento_suma_las_dos_llamadas(llm):
    """El bug que arregla este paso: antes se contaba solo la segunda."""
    llm(MALA, BUENA)
    sm.explain_match("cv", dict(OFERTA))
    uso = sm.uso_ultima_llamada()
    assert uso["requests"] == 2
    assert uso["tokens_in"] == 200
    assert uso["tokens_out"] == 80


def test_el_respaldo_tambien_informa_lo_que_gasto(llm):
    """Aunque termine en el veredicto de respaldo, las dos llamadas se
    pagaron: tienen que figurar."""
    llm(MALA, MALA)
    v = sm.explain_match("cv", dict(OFERTA))
    assert v["llm_error"] is True
    assert sm.uso_ultima_llamada()["requests"] == 2


def test_cada_oferta_arranca_de_cero(llm):
    """El contador no arrastra lo de la oferta anterior."""
    llm(MALA, BUENA)
    sm.explain_match("cv", dict(OFERTA))
    llm(BUENA)
    sm.explain_match("cv", dict(OFERTA))
    assert sm.uso_ultima_llamada()["requests"] == 1
