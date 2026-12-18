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

QUÉ CAMBIÓ EN EL ESCALÓN 1 (17/12/2026)
---------------------------------------
- El parseo y el reintento hechos a mano (parsear_veredicto,
  VeredictoInvalido) se sacaron: ahora los hace Pydantic AI, que usa
  VeredictoLLM como contrato de salida. Las decisiones 2 y 3 siguen en pie.
- Se agregó Oferta: el contrato de lo que devuelven los scrapers (decisión 1
  cumplida: las ofertas se modelaron junto con la migración).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


# VeredictoLLM: lo que la etapa 2 (el LLM) tiene que devolver por cada oferta.
#
# Desde el escalon 1 (17/12/2026) es el `output_type` del agente de Pydantic AI
# (ver semantic_match.py): Pydantic AI le muestra al modelo este esquema
# --incluidas las `description` de cada campo, que funcionan como
# instrucciones--, valida la respuesta contra el y, si no cumple, le devuelve
# el error para que corrija.
#
# OJO con el docstring de la clase: Pydantic AI se lo MANDA AL MODELO como
# descripcion de la herramienta final_result. Por eso es una frase corta
# dirigida al modelo, y la documentacion para nosotros va en estos
# comentarios (que no salen del archivo ni cuestan tokens).
#
# Esta separado de Veredicto (abajo) a proposito: el modelo solo tiene que ver
# los campos que le toca completar. llm_error lo pone nuestro codigo.
class VeredictoLLM(BaseModel):
    """Tu veredicto sobre qué tan bien matchea el CV con la oferta."""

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
    matches: list[str] = Field(
        default_factory=list, description="2 a 4 razones concretas por las que sí matchea"
    )
    gaps: list[str] = Field(
        default_factory=list, description="0 a 3 cosas que pide la oferta y no se ven en el CV"
    )

    # Este sí es obligatorio y no puede venir vacío: es el texto que ve el
    # usuario en la tarjeta de resultados. Un veredicto sin explicación no
    # sirve para nada.
    explicacion: str = Field(
        min_length=1,
        description="1-2 frases en español, tono directo, explicando el veredicto",
    )


# VeredictoLLMAnalisisPrimero: los MISMOS campos y reglas, en otro orden.
#
# Variante experimental (18/12/2026), se elige con LLM_ORDEN_CAMPOS en
# semantic_match.py. Por que existe: el modelo escribe su respuesta en orden,
# campo por campo. Con VeredictoLLM arranca por el score y despues lo
# justifica; aca primero escribe matches, gaps y explicacion, y recien al
# final pone el numero, que asi sale de un analisis ya escrito. En la
# medicion del escalon 1 el modelo resulto ~5 pts mas generoso con ofertas
# malas despues de migrar; esta variante ataca ese sintoma.
#
# Los campos se repiten (no se hereda) porque en Pydantic el orden de los
# campos es el orden en que se declaran, y una subclase no puede reordenar
# los de su padre. Los tests verifican que las dos clases aceptan y rechazan
# exactamente lo mismo.
class VeredictoLLMAnalisisPrimero(BaseModel):
    """Tu veredicto sobre qué tan bien matchea el CV con la oferta."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    matches: list[str] = Field(
        default_factory=list, description="2 a 4 razones concretas por las que sí matchea"
    )
    gaps: list[str] = Field(
        default_factory=list, description="0 a 3 cosas que pide la oferta y no se ven en el CV"
    )
    explicacion: str = Field(
        min_length=1,
        description="1-2 frases en español, tono directo, explicando el veredicto",
    )
    score: int = Field(
        ge=0, le=100,
        description="Qué tan buen match es, 0 a 100. Decidilo DESPUÉS de los campos anteriores.",
    )


class Veredicto(VeredictoLLM):
    """El veredicto tal como sale de semantic_match.explain_match: lo que
    devolvio el modelo, mas la marca de si hubo que usar el respaldo."""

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
