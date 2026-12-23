"""
semantic_match.py — Matching semántico CV vs. ofertas, en dos etapas.

Etapa 1 (barata, corre sobre TODAS las ofertas): embeddings + similitud
coseno. Convierte el CV y cada oferta en un vector de significado y
rankea por cercanía — así "Analista de Datos" matchea con "Data Analyst Jr"
aunque no compartan palabras. Usa la API de Cohere (modelo multilingüe);
cuesta centavos por búsqueda. Ver el comentario en EMBEDDING_MODEL para
por qué dejó de correr local.

Etapa 2 (más cara, corre SOLO sobre el top N finalistas): un LLM (Groq,
modelo grande) lee el CV completo + la descripción completa de cada oferta
finalista y genera una explicación real de por qué matchea o no — esto es
lo que da "entendimiento", no solo cercanía de tema.

Desde el 17/12/2026 (escalón 1) la etapa 2 es un agente de Pydantic AI: la
librería se encarga de pedirle al modelo la estructura del veredicto,
validarla y hacerlo corregir si no cumple. Ver la sección "Etapa 2 como
agente" más abajo.

Ver conversación de costos: la etapa 1 es prácticamente gratis y filtra
las ofertas irrelevantes; la etapa 2 solo se aplica a un puñado de avisos
por usuario, así que el costo total sigue siendo de centavos.
"""

from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, cast

# Pydantic AI, al importarse, imprime un cartel de bienvenida y una vez por
# dia consulta internet para ver si hay version nueva. En un servidor ninguna
# de las dos cosas sirve (y la segunda es una conexion saliente que nadie
# pidio), asi que se apagan ANTES del import. setdefault: si alguien las
# quiere prender, lo puede hacer desde el entorno.
os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")

import numpy as np  # noqa: E402
from dotenv import load_dotenv  # noqa: E402
from pydantic_ai import Agent, NativeOutput, ToolOutput  # noqa: E402
from pydantic_ai.exceptions import UnexpectedModelBehavior  # noqa: E402
from pydantic_ai.messages import (  # noqa: E402
    RetryFeedbackPart,
    RetryPromptPart,
    ToolReturnPart,
)
from pydantic_ai.settings import ModelSettings  # noqa: E402
from pydantic_ai.usage import RunUsage  # noqa: E402

# Contratos de datos (ver esquemas.py). Veredicto desde el 08/12/2026 (la
# salida del LLM se valida antes de salir de este modulo); Oferta desde el
# 17/12/2026 (la entrada al agente viaja tipada).
from esquemas import (  # noqa: E402
    ESTADISTICAS,
    Oferta,
    Veredicto,
    VeredictoLLM,
)

load_dotenv()

# Filtro semántico (etapa 1). Migrado a la API de Cohere el 17/08/2026.
#
# Antes corría un modelo local (sentence-transformers + torch). Funcionaba,
# pero arrastraba 800 MB de librerías, bajaba 400 MB de modelo en cada
# arranque, y el motor llegaba a 768 MB de RAM en una búsqueda — no entraba
# en los 512 MB de un servidor gratuito, que es donde queremos publicarlo.
#
# Cohere se eligió sobre OpenAI por tres razones: tiene clave gratuita sin
# tarjeta, su modelo multilingüe está entrenado explícitamente para español,
# y distingue "consulta" de "documento" (acá el CV es la consulta y los
# avisos los documentos), lo que se ajusta mejor a este tipo de búsqueda que
# tratar a los dos textos igual.
#
# Toda la dependencia de Cohere vive en este archivo: cambiar de proveedor
# es reescribir _embed() y nada más.
EMBEDDING_MODEL = "embed-multilingual-v3.0"
EMBED_BATCH = 90  # la API acepta hasta 96 textos por llamada
# Modelo grande, para el análisis fino del match. Cambiado el 17/08/2026:
# Groq dio de baja `llama-3.3-70b-versatile` junto con toda la línea Llama.
EXPLAIN_MODEL = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")
# Temperatura 0 desde el 13/10/2026: con 0.3, el mismo CV + la misma oferta
# daban scores distintos al repetir (±4,6 puntos en promedio, hasta 35 en un
# caso — ver evals/). Para un ranking queremos el mismo veredicto siempre.
EXPLAIN_TEMPERATURE = 0
# Cuántas llamadas al LLM en paralelo por búsqueda. Antes iban en serie
# (10 × ~2,5 s = 25 s de espera). Configurable porque el límite de pedidos
# por minuto de Groq depende del plan: si aparecen 429, bajar este número.
LLM_MAX_PARALLEL = int(os.getenv("LLM_MAX_PARALLEL", "6"))
# gpt-oss "piensa" antes de responder y esos tokens de razonamiento se
# cobran y cuentan para el cupo de Groq: eran ~60% de cada llamada (~345 de
# salida contra ~550 de entrada). Para puntuar un match alcanza con
# razonamiento corto. Medido con evals/ antes de dejarlo fijo.
EXPLAIN_REASONING_EFFORT = os.getenv("EXPLAIN_REASONING_EFFORT", "low")

_cohere_client = None


# ---------------------------------------------------------------------------
# Medicion de uso por oferta (paso 0 del escalon 1, 17/12/2026)
# ---------------------------------------------------------------------------
# Por que existe: hasta ahora evals/run_evals.py media el costo metiendose en
# el cliente de Groq y guardando "la ultima llamada" de cada hilo. Eso tenia
# dos problemas:
#   1. Desde el escalon 0 contaba de menos: si habia reintento, la segunda
#      llamada pisaba a la primera y solo se cobraba una.
#   2. Al migrar a Pydantic AI ese cliente deja de usarse y el medidor iba a
#      marcar cero -- justo cuando queremos comparar antes y despues.
#
# La solucion: que el propio motor anote cuanto gasto cada oferta, SUMANDO
# todas las llamadas que hizo (primer intento + reintento, y mas adelante las
# vueltas por tools). Quien mide (evals, logs) lo lee con
# uso_ultima_llamada() sin importar que libreria hay por debajo.
#
# Es "por hilo" (threading.local) porque explain_many corre varias ofertas a
# la vez: cada hilo tiene su propio contador y no se mezclan.
_uso_hilo = threading.local()


def _reiniciar_uso() -> None:
    """Pone el contador del hilo en cero. Se llama al empezar cada oferta."""
    _uso_hilo.uso = {
        "requests": 0,             # cuantas veces se le pregunto al modelo
        "tool_calls": 0,           # cuantas tools uso (hoy 0; existe para despues)
        "tokens_in": 0,            # tokens de entrada, sumados entre requests
        "tokens_out": 0,           # tokens de salida (INCLUYE los de razonamiento)
        "tokens_razonamiento": 0,  # de los de salida, cuantos fueron "pensar"
        "modelo": EXPLAIN_MODEL,
    }


def _sumar_uso(requests: int = 0, tool_calls: int = 0, tokens_in: int = 0,
               tokens_out: int = 0, tokens_razonamiento: int = 0) -> None:
    """Suma al contador del hilo lo que gasto una llamada."""
    if not hasattr(_uso_hilo, "uso"):
        _reiniciar_uso()
    u = _uso_hilo.uso
    u["requests"] += requests
    u["tool_calls"] += tool_calls
    u["tokens_in"] += tokens_in or 0
    u["tokens_out"] += tokens_out or 0
    u["tokens_razonamiento"] += tokens_razonamiento or 0


def uso_ultima_llamada() -> dict:
    """Lo que gasto la ultima oferta que proceso ESTE hilo (copia).

    Pensado para evals/run_evals.py: llama a explain_match y justo despues,
    en el mismo hilo, lee esto."""
    return dict(getattr(_uso_hilo, "uso", {}) or {})


def _get_cohere():
    global _cohere_client
    if _cohere_client is None:
        import cohere

        api_key = os.getenv("COHERE_API_KEY")
        if not api_key:
            raise RuntimeError(
                "Falta COHERE_API_KEY en el .env. Sacá una gratis (sin tarjeta) "
                "en dashboard.cohere.com — ver .env.example."
            )
        _cohere_client = cohere.ClientV2(api_key)
    return _cohere_client


def _embed(textos: list[str], tipo: str) -> np.ndarray:
    """Convierte textos en vectores. `tipo` es "search_query" (lo que se
    busca: el CV) o "search_document" (lo que se tiene: los avisos)."""
    co = _get_cohere()
    vectores: list[list[float]] = []
    for i in range(0, len(textos), EMBED_BATCH):
        lote = textos[i : i + EMBED_BATCH]
        resp = co.embed(
            texts=lote,
            model=EMBEDDING_MODEL,
            input_type=tipo,
            embedding_types=["float"],
        )
        vectores.extend(resp.embeddings.float_)
    return np.array(vectores, dtype=np.float32)


def prefilter_by_embeddings(cv_text: str, jobs: list[dict], top_k: int = 30) -> list[dict]:
    """
    Etapa 1: rankea todas las ofertas por similitud semántica con el CV
    y devuelve las top_k más cercanas. Le agrega el campo "similarity" a cada oferta.

    Si la API de Cohere falla, no se corta la búsqueda: se dejan pasar las
    primeras `top_k` ofertas tal como vinieron para que la etapa 2 (la IA)
    haga su trabajo igual. Se pierde calidad de preselección, no el servicio.
    """
    if not jobs:
        return []

    job_texts = [f"{j['title']} — {j.get('description', '')}"[:1000] for j in jobs]

    try:
        cv_vec = _embed([cv_text[:3000]], "search_query")[0]
        job_vecs = _embed(job_texts, "search_document")
    except Exception as e:
        print(f"    [embeddings] ERROR ({e}) — se sigue sin preselección semántica.")
        for job in jobs:
            job["similarity"] = 0.0
        return jobs[:top_k]

    # Similitud del coseno: como los vectores de Cohere vienen normalizados,
    # alcanza con el producto punto, pero normalizamos igual por las dudas.
    cv_norm = cv_vec / (np.linalg.norm(cv_vec) + 1e-9)
    job_norms = job_vecs / (np.linalg.norm(job_vecs, axis=1, keepdims=True) + 1e-9)
    similarities = job_norms @ cv_norm

    for job, sim in zip(jobs, similarities, strict=True):
        job["similarity"] = round(float(sim), 4)

    ranked = sorted(jobs, key=lambda j: j["similarity"], reverse=True)
    return ranked[:top_k]


# ---------------------------------------------------------------------------
# Etapa 2 como agente de Pydantic AI (escalon 1, 17/12/2026)
# ---------------------------------------------------------------------------
# QUE CAMBIO Y POR QUE
# Hasta el escalon 0 la llamada se armaba a mano: lista de mensajes,
# response_format json_object, json.loads, validar contra Veredicto, y si
# fallaba, otra llamada con el error pegado. Pydantic AI hace todo eso solo:
# le decis que la salida tiene que ser un VeredictoLLM y se encarga de pedir
# el formato, validar la respuesta y, si no cumple, devolverle al modelo el
# error exacto para que corrija.
#
# DECISIONES (elegidas por Marcos el 17/12/2026):
#   - Forma de salida: ToolOutput (la que viene por defecto). El modelo
#     "llama" a una herramienta final_result cuyos argumentos son el
#     veredicto. Es la que mejor combina con las tools que vienen despues.
#   - Reintentos: 1, igual que en el escalon 0. Si tras el reintento sigue
#     mal, Pydantic AI levanta UnexpectedModelBehavior y caemos al respaldo.
#   - Paralelismo: se mantiene ThreadPoolExecutor (ver explain_many). Cada
#     hilo llama run_sync(). Un cambio por vez: si el numero de las evals
#     cambia, sabemos que fue por la migracion y no por el async.
#   - El texto que se le manda al modelo es IGUAL al de antes (mismos
#     recortes de 3000 y 1500 caracteres). Lo unico que cambio del prompt es
#     el final: ya no se le pide "devolve SOLO un JSON", porque ahora la
#     estructura la pide Pydantic AI por su lado.

def _crear_modelo():
    """Arma el modelo de la etapa 2. Mismos dos caminos que tenia
    _get_client() en el escalon 0:
      - por defecto, Groq directo (GROQ_API_KEY);
      - si en el .env esta LLM_BASE_URL, cualquier proveedor compatible con
        la API de OpenAI (OpenRouter, DeepInfra...) con LLM_API_KEY. Se
        agrego el 16/10/2026 porque el plan pago de Groq no estaba disponible.
    Los imports van aca adentro para que importar semantic_match no cargue
    las dos librerias si solo se usa una."""
    base_url = os.getenv("LLM_BASE_URL")
    if base_url:
        from openai import AsyncOpenAI
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider

        api_key = os.getenv("LLM_API_KEY")
        if not api_key:
            raise RuntimeError("Falta LLM_API_KEY en el .env (está LLM_BASE_URL).")
        # max_retries=3: reintentos de RED (un 502, un timeout), que es otra
        # cosa que el reintento por respuesta invalida. Ya estaba asi.
        cliente = AsyncOpenAI(base_url=base_url, api_key=api_key, max_retries=3)
        return OpenAIChatModel(EXPLAIN_MODEL, provider=OpenAIProvider(openai_client=cliente))

    from pydantic_ai.models.groq import GroqModel
    from pydantic_ai.providers.groq import GroqProvider

    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("Falta GROQ_API_KEY en el .env.")
    return GroqModel(EXPLAIN_MODEL, provider=GroqProvider(api_key=api_key))


# El modelo se crea UNA vez por hilo (threading.local), no uno global.
# Por que: Pydantic AI usa por debajo clientes HTTP asincronicos, y run_sync()
# levanta su propio "event loop" en cada hilo. Un cliente asincronico queda
# atado al loop donde se uso por primera vez; compartirlo entre hilos puede
# dar errores raros ("Event loop is closed") que solo aparecen bajo carga.
# Con uno por hilo eso no puede pasar, y como el pool tiene 6 hilos, son a lo
# sumo 6 clientes: no cuesta nada.
_modelo_hilo = threading.local()


def _get_modelo():
    """El modelo de este hilo (lo crea la primera vez). Los tests y el modo
    --mock de evals reemplazan esta funcion por un modelo falso."""
    modelo = getattr(_modelo_hilo, "modelo", None)
    if modelo is None:
        modelo = _modelo_hilo.modelo = _crear_modelo()
    return modelo


def _ajustes_del_modelo() -> ModelSettings:
    """Temperatura, razonamiento y proveedor fijo. Los nombres de los ajustes
    cambian segun el camino (Groq u OpenAI-compatible), pero el efecto es el
    mismo que en el escalon 0."""
    ajustes: dict = {"temperature": EXPLAIN_TEMPERATURE}
    if os.getenv("LLM_BASE_URL"):
        ajustes["openai_reasoning_effort"] = EXPLAIN_REASONING_EFFORT
        ajustes.update(_extra_proveedor())  # agrega extra_body si hay LLM_PROVIDER
    else:
        ajustes["groq_reasoning_effort"] = EXPLAIN_REASONING_EFFORT
    # "Framing announcement": con gpt-oss, Pydantic AI agrega por defecto un
    # mensaje de sistema fijo (~690 caracteres, unos 150 tokens) que le
    # explica al modelo como leer ciertas etiquetas. Lo hace porque gpt-oss
    # sigue peor el prompt de sistema sin eso. En una charla de un solo turno
    # como la nuestra probablemente no haga falta, pero sacarlo puede cambiar
    # la calidad, asi que NO lo decidimos a ojo: queda el default de la
    # libreria y se puede probar en evals con LLM_FRAMING=when_needed (solo
    # lo agrega si hace falta, ej. en el reintento) o LLM_FRAMING=never.
    framing = os.getenv("LLM_FRAMING")
    if framing:
        ajustes["framing_announcement"] = framing
    # cast: los ajustes propios de cada proveedor (groq_*, openai_*) no estan
    # en el tipo generico ModelSettings, pero Pydantic AI los acepta igual.
    return cast(ModelSettings, ajustes)


EXPLAIN_SYSTEM_PROMPT = """\
Sos un reclutador experto. Vas a recibir un CV y la descripción de una
oferta de trabajo. Tu tarea es evaluar si la persona del CV es un buen
candidato para esa oferta, leyendo y entendiendo ambos textos (no solo
comparando palabras sueltas).

Criterios:
- Lo central es si el PUESTO es el mismo o equivalente, aunque el título
  esté escrito distinto ("Mozo" y "Personal de Salón", "Encargado de local"
  y "Gerente de local"). Palabras técnicas sueltas en la descripción de la
  empresa no convierten un puesto en otro.
- Tené en cuenta el seniority: si la oferta pide bastante más experiencia
  de la que muestra el CV, o la persona está claramente sobrecalificada,
  bajá el score aunque las habilidades coincidan.
- Usá toda la escala: 85-100 mismo puesto y nivel, cumple casi todo;
  60-84 mismo puesto con faltantes o un nivel de diferencia; 30-59 puesto
  relacionado o desajuste fuerte de nivel; 0-29 otro rubro.

"""

# ---------------------------------------------------------------------------
# Bloques opcionales del prompt (escalon 1, 23/12/2026)
# ---------------------------------------------------------------------------
# Las mediciones mostraron que, despues de migrar, el modelo infla el score
# de las ofertas que NO sirven (~17-20 pts a ofertas de otro rubro, contra
# ~15 del motor viejo). Estos dos bloques atacan eso y se prenden con
# LLM_PROMPT (ver _config_salida): se miden en evals antes de dejarlos fijos.

# "estricto": reglas explicitas para los casos que hoy sobrepuntua.
_REGLAS_ESTRICTAS = """Reglas para no inflar el score:
- Las habilidades blandas o genéricas (atención al público, trabajo en
  equipo, responsabilidad, proactividad, manejo de PC básico) NO cuentan
  como match: casi cualquier CV y cualquier oferta las comparten.
- Si el puesto de la oferta es de otra función u otro rubro, el score va
  entre 0 y 20, aunque compartan habilidades blandas.
- Si el puesto es relacionado pero no el mismo (comparte algunas tareas
  concretas), el score no pasa de 59.
- Si dudás entre dos rangos, elegí el más bajo.

"""

# "ejemplos": tres casos resueltos (inventados, no salen del dataset de
# evals) que muestran la escala en la practica: mismo puesto, relacionado,
# otro rubro con habilidades blandas en comun. Cuestan ~400 tokens de
# entrada por llamada. Riesgo conocido: el modelo puede "copiar" los
# puntajes de los ejemplos; por eso son de casos bien distintos entre si.
_EJEMPLOS = """Ejemplos de cómo puntuar:

1) CV: cocinero de línea, 3 años en parrilla, manejo de plancha y cámara
   de frío. Oferta: "Cocinero/a para restaurante, experiencia en parrilla
   excluyente". -> score 88: mismo puesto y nivel, cumple lo excluyente.

2) CV: recepcionista de clínica, 2 años, agenda de turnos y atención
   telefónica. Oferta: "Asistente administrativo/a con facturación y Excel
   avanzado". -> score 45: comparte tareas administrativas, pero no muestra
   facturación ni Excel avanzado, que son el centro del puesto.

3) CV: vendedor de salón en tienda de ropa, atención al público, cierre de
   caja. Oferta: "Operario/a de producción en planta alimenticia, turno
   rotativo". -> score 12: otro rubro y otra función; lo único en común son
   habilidades blandas, que no cuentan.

"""

# El final: la lista de campos de la respuesta, en el mismo orden que el
# esquema (score primero; la variante "analisis primero" se probo el
# 22/12/2026 y empeoro todo -- ver evals/salida_e1_reporte.md).
_CAMPOS = """Devolvé tu veredicto con estos campos:
- score: número entero 0-100 — qué tan buen match es
- matches: 2 a 4 razones concretas por las que sí matchea
- gaps: 0 a 3 cosas que pide la oferta y no se ven en el CV
- explicacion: 1-2 frases en español, tono directo, explicando el veredicto
"""


def _extra_proveedor() -> dict:
    """OpenRouter reparte los pedidos entre varios servidores del mismo
    modelo, y cada uno da scores un poco distintos (en las evals, la
    variación al repetir subió de ±2,6 a ±4,8). LLM_PROVIDER fija uno solo
    (ej. "deepinfra" o "groq") para que el ranking sea estable."""
    prov = os.getenv("LLM_PROVIDER")
    if not prov or not os.getenv("LLM_BASE_URL"):
        return {}
    return {"extra_body": {"provider": {"order": [prov], "allow_fallbacks": True}}}


# ---------------------------------------------------------------------------
# Configuracion del agente (escalon 1)
# ---------------------------------------------------------------------------
# Dos perillas por variable de entorno. Los defaults son lo que se midio como
# mejor; las otras opciones quedan para poder volver a medir.
#
#   LLM_OUTPUT_MODE = native (default desde el 23/12/2026) el modelo devuelve
#                             un JSON que cumple el esquema (response_format
#                             json_schema) y Pydantic AI lo valida.
#                   | tool    el modelo "llama" a una herramienta final_result.
#     Medido el 22/12/2026 (evals/salida_e1_variantes.txt): con "tool" el
#     modelo razona la mitad (15 vs 28 tokens) y le pone ~5 pts mas a las
#     ofertas que no sirven. "native" recupera el razonamiento y la
#     calibracion, y ademas lee ~140 tokens menos por llamada.
#
#   LLM_PROMPT = base     (default) los criterios de siempre.
#              | estricto base + _REGLAS_ESTRICTAS.
#              | ejemplos base + _REGLAS_ESTRICTAS + _EJEMPLOS.
#
# (Otras perillas: EXPLAIN_REASONING_EFFORT mas arriba, LLM_FRAMING en
# _ajustes_del_modelo.)
_MODOS_SALIDA = ("native", "tool")
_PROMPTS = ("base", "estricto", "ejemplos")


def _config_salida() -> tuple[str, str]:
    """Lee LLM_OUTPUT_MODE y LLM_PROMPT. Un valor mal escrito corta con un
    error claro en vez de caer en silencio al default (seria medir una
    variante creyendo que es otra)."""
    modo = os.getenv("LLM_OUTPUT_MODE", "native").strip().lower()
    prompt = os.getenv("LLM_PROMPT", "base").strip().lower()
    if modo not in _MODOS_SALIDA:
        raise ValueError(f"LLM_OUTPUT_MODE={modo!r}: tiene que ser uno de {_MODOS_SALIDA}")
    if prompt not in _PROMPTS:
        raise ValueError(f"LLM_PROMPT={prompt!r}: tiene que ser uno de {_PROMPTS}")
    return modo, prompt


def _instrucciones(prompt: str) -> str:
    """Arma el prompt de sistema: criterios + bloques opcionales + campos."""
    texto = EXPLAIN_SYSTEM_PROMPT
    if prompt in ("estricto", "ejemplos"):
        texto += _REGLAS_ESTRICTAS
    if prompt == "ejemplos":
        texto += _EJEMPLOS
    return texto + _CAMPOS


def _crear_agente(modo: str, prompt: str) -> Agent[None, Any]:
    """Arma el agente para una combinacion de modo de salida y prompt.

    Se crea SIN modelo: el modelo se le pasa en cada corrida (ver
    explain_match), asi cada hilo usa el suyo y los tests pueden poner uno
    falso.
      - output_type: la forma que tiene que tener la respuesta. Es Veredicto
        SIN el campo llm_error: ese lo pone nuestro codigo, y si estuviera en
        el esquema el modelo lo veria y podria completarlo.
      - NativeOutput: el JSON viene en el texto de la respuesta.
        ToolOutput(..., name="final_result"): fija el nombre de la
        herramienta, que usa _contar_reintentos.
      - El texto que ve el modelo como descripcion es el docstring de
        VeredictoLLM (ver el comentario en esquemas.py).
      - retries: 1 reintento por respuesta invalida (y 1 por tool, para
        cuando haya tools).
    """
    salida = (NativeOutput(VeredictoLLM, name="veredicto") if modo == "native"
              else ToolOutput(VeredictoLLM, name="final_result"))
    return Agent(
        output_type=salida,
        instructions=_instrucciones(prompt),
        retries={"output": 1, "tools": 1},
        name="matcher",
    )


# Un agente por combinacion, creado la primera vez que se pide. El candado
# evita que dos hilos lo creen a la vez en el arranque de explain_many.
_agentes: dict[tuple[str, str], Agent[None, Any]] = {}
_agentes_candado = threading.Lock()


def _get_agente() -> Agent[None, Any]:
    clave = _config_salida()
    with _agentes_candado:
        if clave not in _agentes:
            _agentes[clave] = _crear_agente(*clave)
        return _agentes[clave]


def _armar_pedido(cv_text: str, oferta: Oferta) -> str:
    """El texto que lee el modelo. Identico al del escalon 0 (mismos recortes)
    para que la comparacion de evals mida la migracion y nada mas."""
    return f"CV:\n{cv_text[:3000]}\n\nOFERTA:\n{oferta.texto_para_el_modelo(max_descripcion=1500)}"


def _contar_reintentos(mensajes: list) -> int:
    """Cuantas veces se le pidio al modelo que corrigiera su respuesta.

    Pydantic AI deja registrada cada correccion en el historial de la
    corrida, de tres formas posibles segun que fallo:
      - llamo a final_result con datos invalidos -> la respuesta de esa tool
        queda marcada como "retried" (ToolReturnPart);
      - contesto texto suelto en vez de usar la tool -> RetryFeedbackPart
        ("Please include your response in a tool call");
      - otros casos de la libreria -> RetryPromptPart.
    Contamos solo los de la SALIDA (final_result), no los de otras tools."""
    n = 0
    for mensaje in mensajes:
        for parte in getattr(mensaje, "parts", []):
            if isinstance(parte, RetryFeedbackPart):
                n += 1
            elif isinstance(parte, RetryPromptPart):
                nombre = parte.tool_name or ""
                if not nombre or nombre.startswith("final_result"):
                    n += 1
            elif (isinstance(parte, ToolReturnPart)
                  and getattr(parte, "outcome", None) == "retried"
                  and parte.tool_name.startswith("final_result")):
                n += 1
    return n


def _volcar_uso(uso: RunUsage) -> None:
    """Pasa el gasto que conto Pydantic AI a nuestro contador por oferta
    (ver uso_ultima_llamada). RunUsage ya viene sumado entre todas las
    llamadas de la corrida, reintentos incluidos."""
    _sumar_uso(
        requests=uso.requests,
        tool_calls=uso.tool_calls,
        tokens_in=uso.input_tokens,
        tokens_out=uso.output_tokens,
        tokens_razonamiento=getattr(uso, "output_reasoning_tokens", 0) or 0,
    )


def explain_match(cv_text: str, job: dict) -> dict:
    """
    Etapa 2: el agente lee CV + oferta y devuelve score + explicacion real.
    Se llama solo sobre las ofertas finalistas (despues del prefiltro de embeddings).

    Tres caminos posibles, y los tres se cuentan en ESTADISTICAS:
      1. El modelo contesta bien de una            -> validos_primer_intento
      2. Contesta mal, Pydantic AI le pide que
         corrija y la segunda sale bien             -> recuperados_con_reintento
      3. Sigue mal despues del reintento            -> fallback_tras_reintento
         (veredicto de respaldo con el score de la etapa 1)

    Devuelve un dict, no un Veredicto, A PROPOSITO: todo lo que consume esto
    --api/, pipeline.py, evals/-- trabaja con diccionarios. La validacion
    ocurre aca adentro y lo que sale ya esta garantizado.

    Si falla la RED o la API (no la respuesta), la excepcion sube: la atrapa
    explain_many y pone el veredicto de respaldo, igual que antes.
    """
    _reiniciar_uso()
    # La oferta entra al agente tipada. Los dicts que llegan ya pasaron por
    # normalize_job (scrapers) o los arma evals; extra="ignore" tolera las
    # claves que agrega el pipeline (similarity, etc.).
    oferta = Oferta.model_validate(job)
    ESTADISTICAS["llamadas"] += 1

    # Le pasamos un RunUsage vacio para que Pydantic AI lo vaya llenando: asi
    # tenemos el gasto aunque la corrida termine en excepcion (si lo
    # leyeramos de result.usage, en el camino 3 no habria result).
    uso = RunUsage()
    try:
        resultado = _get_agente().run_sync(
            _armar_pedido(cv_text, oferta),
            model=_get_modelo(),
            model_settings=_ajustes_del_modelo(),
            usage=uso,
        )
    except UnexpectedModelBehavior as fallo:
        # Camino 3: ni con la correccion cumplio el contrato.
        _volcar_uso(uso)
        ESTADISTICAS["fallback_tras_reintento"] += 1
        print(f"    [validacion] '{oferta.title[:40]}': {fallo}")
        return _veredicto_de_respaldo(job, "respuesta del modelo invalida")
    except Exception:
        _volcar_uso(uso)
        raise

    _volcar_uso(uso)
    if _contar_reintentos(resultado.all_messages()) == 0:
        ESTADISTICAS["validos_primer_intento"] += 1          # camino 1
    else:
        ESTADISTICAS["recuperados_con_reintento"] += 1       # camino 2

    # Pasamos por Veredicto (que agrega llm_error=False) para que la forma de
    # salida sea exactamente la misma que la del veredicto de respaldo.
    return Veredicto(**resultado.output.model_dump()).model_dump()


def _veredicto_de_respaldo(job: dict, motivo: str) -> dict:
    """Si el LLM falla para UNA oferta (limite de Groq, timeout, respuesta
    invalida), la busqueda sigue: esa oferta queda con el score de la etapa 1
    y una aclaracion.

    Pasa por el MISMO contrato que el veredicto normal, para que el resto del
    codigo vea siempre la misma forma. El max/min de abajo es porque
    similarity podria venir rara y el contrato exige 0-100: preferimos
    recortar el numero antes que hacer fallar una busqueda entera por el
    camino de error.
    """
    score_etapa_1 = max(0, min(100, int(job.get("similarity", 0) * 100)))
    return Veredicto(
        score=score_etapa_1,
        matches=[],
        gaps=[],
        explicacion=f"No se pudo generar la explicacion ({motivo}).",
        llm_error=True,
    ).model_dump()


# Fuentes cuyo listado no trae descripción y de las que se puede traer el
# aviso completo. Hoy sólo Computrabajo (ver sources/computrabajo.py).
DESCRIPCION_MAX_PARALLEL = 3


def completar_descripciones(jobs: list[dict]) -> int:
    """Trae la descripción completa de las finalistas que llegaron sin ella,
    ANTES de que las lea el LLM. Agregado el 22/10/2026: en producción, 9 de
    las 10 ofertas mostradas eran de Computrabajo sin descripción, o sea que
    el LLM las puntuaba sólo por el título. Se hace sólo con las finalistas
    (no con las ~250 ofertas del listado) para no sumar demasiado tiempo ni
    pegarle de más al sitio. Devuelve cuántas se completaron."""
    faltan = [j for j in jobs if not (j.get("description") or "").strip()
              and j.get("source") == "computrabajo" and j.get("url")]
    if not faltan:
        return 0
    from sources.computrabajo import fetch_full_description

    def _traer(job):
        try:
            return fetch_full_description(job["url"])
        except Exception as e:  # noqa: BLE001
            print(f"    [descripciones] error en {job.get('url')}: {e}")
            return ""

    with ThreadPoolExecutor(max_workers=DESCRIPCION_MAX_PARALLEL) as pool:
        textos = list(pool.map(_traer, faltan))
    completadas = 0
    for job, texto in zip(faltan, textos, strict=True):
        if texto:
            job["description"] = texto
            completadas += 1
    return completadas


def explain_many(cv_text: str, jobs: list[dict], max_workers: int | None = None) -> list[dict]:
    """explain_match sobre varias ofertas EN PARALELO. Devuelve los veredictos
    en el mismo orden que `jobs`. Un error en una oferta no tumba al resto."""
    if not jobs:
        return []
    workers = max(1, min(max_workers or LLM_MAX_PARALLEL, len(jobs)))

    def _uno(job):
        try:
            return explain_match(cv_text, job)
        except Exception as e:  # noqa: BLE001 — cualquier falla de la API
            print(f"    [LLM] error en '{job.get('title', '')[:40]}': {e}")
            return _veredicto_de_respaldo(job, type(e).__name__)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(_uno, jobs))


def rank_and_explain(
    cv_text: str,
    jobs: list[dict],
    embedding_top_k: int = 30,
    explain_top_n: int = 30,
    show_top_n: int | None = None,
    cand_location=None,
) -> list[dict]:
    """
    Pipeline completo de matching: prefiltro por embeddings + análisis LLM
    sobre los finalistas. Devuelve la lista final ordenada, con "similarity"
    (etapa 1) y "score"/"matches"/"gaps"/"explicacion" (etapa 2).

    explain_top_n: cuántas finalistas LEE el LLM.
    show_top_n:    cuántas se DEVUELVEN, las mejores según el LLM (None = todas).

    Separar las dos cosas es el cambio del 13/10/2026: antes el LLM leía sólo
    las 10 que se mostraban, así que una oferta buena que los embeddings
    dejaban en el puesto 15 nunca llegaba al usuario. Las evals mostraron que
    eso pasaba con ~13% de las ofertas relevantes (ver evals/).

    cand_location: un geo.Location, una lista de ellos (la persona eligió
    varios lugares: cuenta el más cercano), o None. Si viene, cada oferta se anota
    con la cercanía candidato↔oferta y el orden final usa el score YA
    ajustado por cercanía (score_final = score * factor_geo). El "score" del
    LLM queda intacto para mostrarlo y para BI; la penalización sólo aplica
    a ofertas presenciales/híbridas con ubicación conocida de ambos lados
    (nunca a remotas, ni a modalidad/ubicación desconocida). Ver geo.py.
    """
    import time as _time
    from collections import Counter

    t0 = _time.perf_counter()
    finalists = prefilter_by_embeddings(cv_text, jobs, top_k=embedding_top_k)
    t_emb = _time.perf_counter() - t0
    print(f"Prefiltro por embeddings: {len(jobs)} → {len(finalists)} finalistas ({t_emb:.1f}s)")

    to_explain = finalists[:explain_top_n]
    print(f"Analizando con IA {len(to_explain)} ofertas finalistas "
          f"({min(LLM_MAX_PARALLEL, max(1, len(to_explain)))} en paralelo)...")

    t0 = _time.perf_counter()
    n_completadas = completar_descripciones(to_explain)
    sin_desc = sum(1 for j in to_explain if not (j.get("description") or "").strip())
    print(f"[descripciones] {n_completadas} completadas en {_time.perf_counter() - t0:.1f}s | siguen sin descripción: {sin_desc}")

    t0 = _time.perf_counter()
    veredictos = explain_many(cv_text, to_explain)
    print(f"[LLM] {len(to_explain)} ofertas en {_time.perf_counter() - t0:.1f}s")
    results = []
    for job, verdict in zip(to_explain, veredictos, strict=True):
        job.update(verdict)
        results.append(job)

    if cand_location is not None:
        import geo

        for job in results:
            geo.annotate_job(job, cand_location)
        results.sort(key=geo.sort_key_score_final, reverse=True)
    else:
        results.sort(key=lambda j: j.get("score", 0), reverse=True)
    final = results[:show_top_n] if show_top_n else results
    # De qué portales salen las ofertas que se muestran (diagnóstico en logs)
    print("[fuentes del resultado] " + ", ".join(f"{k} {v}" for k, v in Counter(j.get("source", "?") for j in final).most_common())
          + f" | sin descripción: {sum(1 for j in final if not j.get('description'))}")
    return final
