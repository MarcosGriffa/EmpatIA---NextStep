"""
conftest.py — Piezas compartidas por los tests de tests/unit/.

pytest carga este archivo solo antes de correr los tests de esta carpeta.
Lo que hay aca es el "LLM de mentira" que usan los tests del agente: un
FunctionModel de Pydantic AI que, en vez de llamar a Groq, devuelve las
respuestas que el test le prepara. Asi se prueba la logica completa del
agente (validacion, reintento, respaldo, conteo de gasto) sin internet y
sin gastar tokens.
"""

from __future__ import annotations

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart  # noqa: E402
from pydantic_ai.models.function import AgentInfo, FunctionModel  # noqa: E402
from pydantic_ai.usage import RequestUsage  # noqa: E402

import esquemas  # noqa: E402
import semantic_match as sm  # noqa: E402

# Respuestas tipicas que puede dar el modelo. Cada una es lo que el modelo
# mandaria como argumentos de la herramienta final_result, salvo TEXTO_SUELTO,
# que imita al modelo contestando con texto en vez de usar la herramienta.
BUENA = {"score": 75, "matches": ["Python"], "gaps": [], "explicacion": "Buen match."}
MALA = {"score": 150, "explicacion": "Se paso de rango."}
TEXTO_SUELTO = "Claro, aca va mi analisis del candidato..."


class LLMFalso:
    """Devuelve, en orden, las respuestas que se le pasan (repite la ultima
    si se le pide mas). Guarda cada pedido que recibio, para que el test
    pueda mirar que le llego al modelo. Cada respuesta "cuesta" 100 tokens de
    entrada y 40 de salida."""

    def __init__(self, *respuestas):
        self.respuestas = list(respuestas)
        self.pedidos: list[list] = []

    def __call__(self, mensajes, info: AgentInfo) -> ModelResponse:
        self.pedidos.append(list(mensajes))
        r = self.respuestas[min(len(self.pedidos) - 1, len(self.respuestas) - 1)]
        if isinstance(r, Exception):
            raise r
        uso = RequestUsage(input_tokens=100, output_tokens=40)
        if isinstance(r, str):
            return ModelResponse(parts=[TextPart(r)], usage=uso)
        if not info.output_tools:
            # Variante LLM_OUTPUT_MODE=native: el agente espera el JSON como
            # texto, no una llamada a herramienta.
            return ModelResponse(parts=[TextPart(json.dumps(r))], usage=uso)
        return ModelResponse(
            parts=[ToolCallPart(tool_name=info.output_tools[0].name, args=r)], usage=uso
        )

    @property
    def llamadas(self) -> int:
        return len(self.pedidos)


@pytest.fixture
def llm(monkeypatch):
    """Uso en un test:  falso = llm(BUENA)  o  llm(MALA, BUENA).
    Reemplaza el modelo real por uno falso y devuelve el LLMFalso para
    poder inspeccionarlo despues."""

    def preparar(*respuestas) -> LLMFalso:
        falso = LLMFalso(*respuestas)
        modelo = FunctionModel(falso)
        monkeypatch.setattr(sm, "_get_modelo", lambda: modelo)
        return falso

    return preparar


@pytest.fixture(autouse=True)
def _contadores_en_cero():
    """Antes de cada test, los contadores de validacion arrancan en cero."""
    esquemas.reiniciar_estadisticas()
