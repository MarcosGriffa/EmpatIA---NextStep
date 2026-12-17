"""
esquemas.py — Contratos de datos de EmpatÍA (modelos Pydantic).

POR QUÉ EXISTE ESTE ARCHIVO
---------------------------
Hasta ahora `explain_match()` (semantic_match.py) hacía json.loads() de lo
que devolvía el LLM y retornaba ese diccionario tal cual. El try/except que
había sólo atrapaba el caso "esto ni siquiera es JSON". NO atrapaba:

  - score como texto no numérico   ->  {"score": "ochenta"}
  - score fuera de rango           ->  {"score": 150}
  - campos que faltan              ->  sin "explicacion"
  - tipos equivocados              ->  {"matches": "varias cosas"}   (string, no lista)

En cualquiera de esos casos el veredicto malformado seguía viaje hasta la
API, el frontend y el mail semanal. Y como no quedaba registro, no se sabía
con qué frecuencia pasaba.

Un modelo Pydantic es un CONTROL DE ADUANA: se declara UNA vez qué forma
tiene que tener un veredicto, y lo que no cumple se rechaza en la puerta con
un error que dice exactamente qué campo falló. Ese mensaje de error es,
además, lo que le mandamos de vuelta al modelo en el reintento.

DECISIONES TOMADAS (08/12/2026)
-------------------------------
1. El contrato va SÓLO en la salida del LLM. Las ofertas siguen siendo dict
   sueltos: se modelan cuando migremos a Pydantic AI, que va a reescribir
   esa frontera igual y haría tirar el trabajo.
2. Si la validación falla se reintenta UNA vez diciéndole al modelo qué
   estuvo mal, y recién si vuelve a fallar se cae al veredicto de respaldo.
   Todo queda contado en ESTADISTICAS para poder medir, con números, si el
   reintento vale lo que cuesta.
3. Permisivo con campos de más, estricto con los que faltan. Si el modelo
   agrega un "confianza" que nadie pidió, se ignora: romper por un campo de
   sobra sería frágil y no gana nada.
"""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


class Veredicto(BaseModel):
    """Lo que la etapa 2 (el LLM) tiene que devolver por cada oferta.

    Es el mismo esquema que ya pide EXPLAIN_SYSTEM_PROMPT en el prompt; la
    diferencia es que ahora, además de pedirlo, se verifica.
    """

    # extra="ignore" es la decisión 3: un campo que no está declarado acá se
    # descarta en silencio en vez de hacer fallar la validación.
    # str_strip_whitespace limpia espacios de más al principio y al final de
    # todos los textos, que es un ruido típico de las respuestas de un LLM.
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    # ge / le = "greater or equal" / "less or equal". Esto es lo que HOY no
    # existe: nada impedía que entrara un score de 150 o de -20 y se mostrara
    # tal cual en la web.
    #
    # Nota sobre tipos: Pydantic acepta "80" (texto numérico) y 80.0 y los
    # convierte a 80, porque son el mismo número escrito distinto. En cambio
    # "ochenta" falla. Es justo el comportamiento que queremos: tolerante
    # donde da igual, estricto donde importa.
    score: int = Field(ge=0, le=100, description="Qué tan buen match es, 0 a 100")

    # matches y gaps arrancan en lista vacía si el modelo no manda la clave.
    # Decisión deliberada: el prompt pide "0 a 3" gaps, así que un modelo que
    # no encuentra ninguno y omite la clave NO está equivocado. Forzarlo a
    # mandar [] sería gastar un reintento (y una llamada paga) en nada.
    matches: list[str] = Field(default_factory=list, description="Razones por las que sí matchea")
    gaps: list[str] = Field(default_factory=list, description="Lo que pide la oferta y no está en el CV")

    # Este sí es obligatorio y no puede venir vacío: es el texto que ve el
    # usuario en la tarjeta de resultados. Un veredicto sin explicación no
    # sirve para nada.
    explicacion: str = Field(min_length=1)

    # Lo pone _veredicto_de_respaldo() cuando el LLM no pudo contestar.
    # Se declara acá para que el veredicto de respaldo pase por el mismo
    # contrato y el resto del código vea siempre exactamente la misma forma.
    llm_error: bool = False


# ---------------------------------------------------------------------------
# Oferta (escalon 1, 17/12/2026)
# ---------------------------------------------------------------------------

Modalidad = Literal["remoto", "hibrido", "presencial", ""]
_MODALIDADES_VALIDAS = {"remoto", "hibrido", "presencial", ""}


class Oferta(BaseModel):
    """Una oferta de trabajo tal como sale de un scraper (sources/).

    POR QUE ASI (decision del escalon 1, opcion A "contrato en la frontera"):
    los 10 scrapers ya pasaban por normalize_job() en sources/base.py, que
    armaba el dict a mano. Ahora normalize_job construye una Oferta y devuelve
    .model_dump(): sale un dict comun, con la forma GARANTIZADA. No hubo que
    tocar ningun scraper, y el resto del repo (pipeline, api, geo, storage,
    mail) sigue recibiendo dicts como siempre.

    Adentro del agente de matching (semantic_match.py) la oferta SI viaja
    como objeto Oferta, tipada.

    Estricto en la FORMA, tolerante en los VALORES: todas las claves existen
    siempre y son texto, pero un valor raro (None, una modalidad que no
    conocemos) se convierte en "" en vez de hacer fallar. Un scraper nunca
    deberia tirar una oferta entera porque un campo vino vacio.

    Los campos que se le agregan DESPUES (similarity, score, job_id,
    proximity, factor_geo, score_final, applied...) no estan aca: los suman
    otros modulos sobre el dict. extra="ignore" hace que validar un dict ya
    enriquecido no falle por esas claves de mas.
    """

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    source: str = ""        # "computrabajo" | "remoteok" | ...
    title: str = ""
    company: str = ""
    location: str = ""      # ciudad/pais o "Remoto"
    modality: Modalidad = ""
    description: str = ""   # texto completo si esta disponible, si no un fragmento
    url: str = ""
    posted_at: str = ""     # fecha como texto, formato variable segun la fuente
    scraped_at: str = ""    # cuando se obtuvo

    @field_validator("*", mode="before")
    @classmethod
    def _none_a_texto_vacio(cls, v: object) -> object:
        """None -> "". Muchos portales devuelven null en campos opcionales;
        para el resto del codigo es lo mismo que "no hay dato"."""
        return "" if v is None else v

    @field_validator("modality", mode="before")
    @classmethod
    def _modalidad_conocida(cls, v: object) -> object:
        """Pasa a minusculas y, si no es una de las 4 conocidas, la deja en ""
        (= "no se sabe"; geo.py no penaliza cercania en ese caso)."""
        texto = str(v or "").strip().lower()
        return texto if texto in _MODALIDADES_VALIDAS else ""

    def texto_para_el_modelo(self, max_descripcion: int | None = None) -> str:
        """La oferta como texto, para mandarsela al LLM.

        Si no hay descripcion se usa el titulo: es lo que hacia antes
        `job.get("description") or job.get("title", "")`, ahora en un solo
        lugar en vez de repetido por el codigo.
        """
        desc = self.description or self.title
        if max_descripcion is not None:
            desc = desc[:max_descripcion]
        return (
            f"Titulo: {self.title}\n"
            f"Empresa: {self.company}\n"
            f"Descripcion: {desc}"
        )


# ---------------------------------------------------------------------------
# Contadores
# ---------------------------------------------------------------------------
# Decisión 2b: hoy no hay forma de saber con qué frecuencia el modelo devuelve
# algo inválido. Estos contadores viven en memoria durante la corrida y los
# puede leer run_evals.py (o un print al final del pipeline) para responder:
# "¿el reintento vale la pena o es plata tirada?".

ESTADISTICAS: dict[str, int] = {
    "llamadas": 0,                   # cuántas veces se pidió un veredicto
    "validos_primer_intento": 0,     # salió bien de una
    "recuperados_con_reintento": 0,  # falló, se le avisó al modelo, salió bien
    "fallback_tras_reintento": 0,    # falló dos veces -> veredicto de respaldo
    "json_invalido": 0,              # ni siquiera era JSON
}


def reiniciar_estadisticas() -> None:
    """Pone los contadores en cero. Útil entre corridas de evals."""
    for clave in ESTADISTICAS:
        ESTADISTICAS[clave] = 0


def resumen_validacion() -> str:
    """Una línea legible para imprimir al final de una corrida."""
    t = ESTADISTICAS["llamadas"]
    if not t:
        return "[validacion] sin llamadas al LLM"
    ok = ESTADISTICAS["validos_primer_intento"]
    rec = ESTADISTICAS["recuperados_con_reintento"]
    fb = ESTADISTICAS["fallback_tras_reintento"]
    return (
        f"[validacion] {t} llamadas · {ok} ok de una ({ok / t:.0%}) · "
        f"{rec} recuperadas con reintento · {fb} cayeron al respaldo"
    )


# ---------------------------------------------------------------------------
# Parseo y mensajes de corrección
# ---------------------------------------------------------------------------

class VeredictoInvalido(Exception):
    """El texto del modelo no se pudo convertir en un Veredicto válido.

    Lleva adentro `instruccion`: el texto corto y concreto que se le manda al
    modelo en el reintento para que se corrija.
    """

    def __init__(self, motivo: str, instruccion: str) -> None:
        super().__init__(motivo)
        self.motivo = motivo
        self.instruccion = instruccion


def _instruccion_desde_validation_error(error: ValidationError) -> str:
    """Traduce el error de Pydantic a una instrucción para el modelo.

    Pydantic devuelve, por cada problema, la ruta del campo y qué esperaba.
    Eso es exactamente lo que el modelo necesita escuchar para arreglarlo, así
    que en vez de mandarle el error crudo (que es largo y tiene jerga de
    Python) armamos una lista corta de frases en castellano.
    """
    partes: list[str] = []
    for e in error.errors():
        campo = ".".join(str(x) for x in e["loc"]) or "(raíz)"
        partes.append(f"- '{campo}': {e['msg']}")
    return (
        "Tu respuesta anterior no cumplió el esquema pedido. Problemas:\n"
        + "\n".join(partes)
        + "\nDevolvé SOLO el JSON corregido, con el mismo esquema."
    )


def parsear_veredicto(crudo: str) -> Veredicto:
    """Convierte el texto crudo del LLM en un Veredicto validado.

    Lanza VeredictoInvalido si no se puede. Quien lo llame decide si
    reintenta o si cae al veredicto de respaldo — acá no se toma esa
    decisión, sólo se valida.
    """
    try:
        datos = json.loads(crudo)
    except json.JSONDecodeError as e:
        ESTADISTICAS["json_invalido"] += 1
        raise VeredictoInvalido(
            f"la respuesta no es JSON válido ({e})",
            "Tu respuesta anterior no era JSON válido. Devolvé SOLO un objeto "
            "JSON con las claves score, matches, gaps y explicacion.",
        ) from e

    # El modelo a veces devuelve una lista de un elemento en vez del objeto.
    # Es un error tan común y tan barato de arreglar que lo desenvolvemos acá
    # en vez de gastar un reintento en él.
    if isinstance(datos, list) and len(datos) == 1 and isinstance(datos[0], dict):
        datos = datos[0]

    if not isinstance(datos, dict):
        raise VeredictoInvalido(
            f"el JSON es {type(datos).__name__}, no un objeto",
            "Devolvé un objeto JSON (con llaves { }), no una lista ni un valor suelto.",
        )

    try:
        return Veredicto.model_validate(datos)
    except ValidationError as e:
        raise VeredictoInvalido(
            f"no cumple el contrato: {e.error_count()} problema(s)",
            _instruccion_desde_validation_error(e),
        ) from e
