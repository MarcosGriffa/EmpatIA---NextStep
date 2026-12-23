"""
test_explain_match.py — Tests del agente de la etapa 2 (explain_match).

Desde el escalon 1 explain_match es un agente de Pydantic AI. Estos tests
verifican que la migracion mantiene EXACTAMENTE el comportamiento del
escalon 0, sin tocar la API de Groq (el modelo se reemplaza por uno falso,
ver conftest.py).

Los tres caminos de siempre:
  1. El modelo contesta bien de una            -> se devuelve y se cuenta.
  2. Contesta mal, se le avisa, corrige        -> se devuelve y se cuenta aparte.
  3. Contesta mal dos veces                    -> veredicto de respaldo.
"""

from __future__ import annotations

import pytest
from conftest import BUENA, MALA, TEXTO_SUELTO
from pydantic_ai.messages import RetryPromptPart, ToolReturnPart, UserPromptPart

import esquemas
import semantic_match as sm

OFERTA = {"title": "Analista de Datos Jr", "company": "Acme", "description": "SQL y Python",
          "similarity": 0.62}


def test_camino_feliz(llm):
    falso = llm(BUENA)
    v = sm.explain_match("cv", dict(OFERTA))
    assert v["score"] == 75
    assert falso.llamadas == 1                      # no reintenta al pedo
    assert esquemas.ESTADISTICAS["validos_primer_intento"] == 1


def test_se_recupera_con_el_reintento(llm):
    """La respuesta llega mal, se le dice al modelo que fallo, y la segunda
    sale bien. El usuario nunca se entera."""
    falso = llm(MALA, BUENA)
    v = sm.explain_match("cv", dict(OFERTA))
    assert v["score"] == 75
    assert falso.llamadas == 2
    assert esquemas.ESTADISTICAS["recuperados_con_reintento"] == 1
    assert esquemas.ESTADISTICAS["fallback_tras_reintento"] == 0


def test_el_reintento_le_dice_al_modelo_que_fallo(llm):
    """El reintento no es 'proba de nuevo': el segundo pedido tiene que
    incluir el detalle del campo que fallo (lo arma Pydantic AI)."""
    falso = llm(MALA, BUENA)
    sm.explain_match("cv", dict(OFERTA))

    # El aviso llega como respuesta de la herramienta (modo tool) o como un
    # mensaje de usuario automatico (modo native): en los dos casos tiene que
    # nombrar el campo que fallo.
    ultimo = falso.pedidos[1][-1]
    avisos = [p for p in ultimo.parts
              if isinstance(p, (ToolReturnPart, RetryPromptPart, UserPromptPart))]
    assert avisos, "el segundo pedido no trae el aviso del error"
    assert "score" in str(avisos[-1].content)       # que campo fallo


def test_si_contesta_con_texto_se_le_pide_usar_la_herramienta(monkeypatch, llm):
    """Con ToolOutput el modelo tiene que llamar a final_result. Si contesta
    texto suelto, Pydantic AI se lo hace notar: cuenta como reintento."""
    monkeypatch.setenv("LLM_OUTPUT_MODE", "tool")
    falso = llm(TEXTO_SUELTO, BUENA)
    v = sm.explain_match("cv", dict(OFERTA))
    assert v["score"] == 75
    assert falso.llamadas == 2
    assert esquemas.ESTADISTICAS["recuperados_con_reintento"] == 1


def test_dos_fallas_caen_al_respaldo(llm):
    """Si ni con la correccion sale bien, la busqueda NO se rompe: la oferta
    queda con el score de la etapa 1 (similarity 0.62 -> 62) y marcada."""
    falso = llm(MALA, MALA, BUENA)
    v = sm.explain_match("cv", dict(OFERTA))
    assert falso.llamadas == 2                      # reintenta UNA vez, no en loop
    assert v["llm_error"] is True
    assert v["score"] == 62
    assert esquemas.ESTADISTICAS["fallback_tras_reintento"] == 1


def test_un_error_de_red_sube_y_explain_many_lo_cubre(llm):
    """Si se cae la API (no una respuesta invalida), explain_match deja subir
    la excepcion -- igual que antes -- y explain_many pone el respaldo para
    esa oferta sin cortar las demas."""
    llm(ConnectionError("se cayo internet"))
    with pytest.raises(ConnectionError):
        sm.explain_match("cv", dict(OFERTA))
    [v] = sm.explain_many("cv", [dict(OFERTA)])
    assert v["llm_error"] is True and v["score"] == 62


def test_el_respaldo_recorta_scores_imposibles():
    """Si similarity viniera rara, el score se recorta a 0-100 en vez de
    hacer fallar la busqueda entera."""
    assert sm._veredicto_de_respaldo({"similarity": 9.9}, "x")["score"] == 100
    assert sm._veredicto_de_respaldo({"similarity": -5}, "x")["score"] == 0


def test_la_salida_siempre_tiene_la_misma_forma(llm):
    """Lo mas importante: gane, se recupere o falle, lo que sale de
    explain_match siempre tiene las mismas claves que en el escalon 0."""
    esperado = {"score", "matches", "gaps", "explicacion", "llm_error"}
    for secuencia in ([BUENA], [MALA, BUENA], [MALA, MALA]):
        esquemas.reiniciar_estadisticas()
        llm(*secuencia)
        assert set(sm.explain_match("cv", dict(OFERTA))) == esperado


@pytest.mark.parametrize("modo", ["native", "tool"])
def test_el_modelo_no_ve_el_campo_llm_error(monkeypatch, llm, modo):
    """llm_error lo pone nuestro codigo; si estuviera en el esquema que ve el
    modelo, este podria completarlo."""
    monkeypatch.setenv("LLM_OUTPUT_MODE", modo)
    esquema = _esquema_que_ve_el_modelo(monkeypatch, llm)
    assert "llm_error" not in esquema["properties"]
    assert "score" in esquema["properties"]


def test_el_pedido_es_el_mismo_que_en_el_escalon_0(llm):
    """La migracion no tiene que cambiar lo que lee el modelo: mismos
    recortes (CV a 3000, descripcion a 1500) y mismo formato. Si esto
    cambia, la comparacion de evals deja de medir solo la migracion."""
    falso = llm(BUENA)
    cv = "c" * 5000
    oferta = {"title": "Dev", "company": "Acme", "description": "d" * 4000}
    sm.explain_match(cv, oferta)

    texto = next(p.content for m in falso.pedidos[0] for p in m.parts
                 if isinstance(p, UserPromptPart))
    esperado = (
        f"CV:\n{'c' * 3000}\n\n"
        f"OFERTA:\nTitulo: Dev\nEmpresa: Acme\nDescripcion: {'d' * 1500}"
    )
    assert texto == esperado


def test_sin_descripcion_usa_el_titulo(llm):
    """Como antes: si la oferta no trae descripcion, el modelo lee el titulo."""
    falso = llm(BUENA)
    sm.explain_match("cv", {"title": "Mozo", "description": ""})
    texto = next(p.content for m in falso.pedidos[0] for p in m.parts
                 if isinstance(p, UserPromptPart))
    assert texto.endswith("Descripcion: Mozo")


# ---------------------------------------------------------------------------
# Configuracion del agente (LLM_OUTPUT_MODE / LLM_PROMPT)
# ---------------------------------------------------------------------------

def _esquema_que_ve_el_modelo(monkeypatch, llm) -> dict:
    """Corre una oferta y devuelve el esquema de salida que recibio el modelo,
    venga como herramienta (tool) o como formato de respuesta (native)."""
    from pydantic_ai.models.function import FunctionModel

    visto: dict = {}
    falso = llm(BUENA)

    def mirar(mensajes, info):
        if info.output_tools:
            visto["esquema"] = info.output_tools[0].parameters_json_schema
        else:
            visto["esquema"] = info.model_request_parameters.output_object.json_schema
        return falso(mensajes, info)

    monkeypatch.setattr(sm, "_get_modelo", lambda: FunctionModel(mirar))
    sm.explain_match("cv", dict(OFERTA))
    return visto["esquema"]


def _prompt_que_ve_el_modelo(llm) -> str:
    from pydantic_ai.messages import SystemPromptPart

    falso = llm(BUENA)
    sm.explain_match("cv", dict(OFERTA))
    return "\n".join(p.content for m in falso.pedidos[0] for p in m.parts
                     if isinstance(p, SystemPromptPart)) or str(falso.pedidos[0][0].instructions)


def test_por_defecto_es_json_nativo(monkeypatch, llm):
    """Desde el 23/12/2026 el default es native: el agente NO le ofrece una
    herramienta de salida al modelo, le pide el JSON directo."""
    from pydantic_ai.models.function import FunctionModel

    monkeypatch.delenv("LLM_OUTPUT_MODE", raising=False)
    visto = {}
    falso = llm(BUENA)

    def mirar(mensajes, info):
        visto["herramientas"] = list(info.output_tools)
        return falso(mensajes, info)

    monkeypatch.setattr(sm, "_get_modelo", lambda: FunctionModel(mirar))
    sm.explain_match("cv", dict(OFERTA))
    assert visto["herramientas"] == []


def test_el_score_va_primero_en_el_esquema(monkeypatch, llm):
    """La variante "analisis primero" se midio y empeoro todo: el orden es
    score, matches, gaps, explicacion."""
    esquema = _esquema_que_ve_el_modelo(monkeypatch, llm)
    assert list(esquema["properties"]) == ["score", "matches", "gaps", "explicacion"]


@pytest.mark.parametrize("prompt, reglas, ejemplos", [
    ("base", False, False), ("estricto", True, False), ("ejemplos", True, True),
])
def test_las_variantes_de_prompt_agregan_sus_bloques(monkeypatch, prompt, reglas, ejemplos):
    monkeypatch.setenv("LLM_PROMPT", prompt)
    texto = sm._instrucciones(sm._config_salida()[1])
    assert ("Reglas para no inflar el score" in texto) is reglas
    assert ("Ejemplos de cómo puntuar" in texto) is ejemplos
    assert texto.rstrip().endswith("explicando el veredicto")   # los campos, siempre al final


def test_el_prompt_elegido_llega_al_modelo(monkeypatch, llm):
    monkeypatch.setenv("LLM_PROMPT", "ejemplos")
    assert "Ejemplos de cómo puntuar" in _prompt_que_ve_el_modelo(llm)


def test_en_modo_native_el_reintento_se_cuenta(monkeypatch, llm):
    monkeypatch.setenv("LLM_OUTPUT_MODE", "native")
    falso = llm(MALA, BUENA)
    assert sm.explain_match("cv", dict(OFERTA))["score"] == 75
    assert falso.llamadas == 2
    assert esquemas.ESTADISTICAS["recuperados_con_reintento"] == 1


def test_modo_tool_devuelve_lo_mismo(monkeypatch, llm):
    """El modo herramienta sigue disponible (para medir) y la salida es
    identica."""
    monkeypatch.setenv("LLM_OUTPUT_MODE", "tool")
    falso = llm(BUENA)
    v = sm.explain_match("cv", dict(OFERTA))
    assert v == {**BUENA, "llm_error": False}
    assert falso.llamadas == 1


def test_una_variante_mal_escrita_corta_con_error_claro(monkeypatch):
    """Medir una variante creyendo que es otra seria peor que fallar."""
    monkeypatch.setenv("LLM_OUTPUT_MODE", "nativ")
    with pytest.raises(ValueError, match="LLM_OUTPUT_MODE"):
        sm._config_salida()
    monkeypatch.setenv("LLM_OUTPUT_MODE", "native")
    monkeypatch.setenv("LLM_PROMPT", "estrico")
    with pytest.raises(ValueError, match="LLM_PROMPT"):
        sm._config_salida()
