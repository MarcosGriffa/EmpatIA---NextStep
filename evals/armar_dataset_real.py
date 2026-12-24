"""
armar_dataset_real.py — Escalón 2, paso 1: inventario de avisos reales.

Lee los reportes de búsqueda diaria/semanal (carpeta "Asistente
Profesional/Reportes") y arma un inventario de los avisos que aparecen ahí,
con la etiqueta que les corresponde. Es el primer paso del dataset real: el
texto completo de cada aviso se rescata después (ver rescatar_descripciones).

QUÉ ETIQUETA SE USA Y POR QUÉ
Hay dos tipos de señal en los reportes, y no valen lo mismo:
  - Señal de Marcos ("oro"): en los archivos Estado_postulaciones_*.md queda
    escrito qué oportunidades pidió postular de cada lista semanal
    ("postulame a 1, 2, 3 y 6"). Esa es una decisión suya.
  - Señal del asistente ("plata"): los motivos de descarte ("pide 3 años",
    "inglés C1") y las postulaciones que el asistente mandó solo los
    escribió/decidió el asistente automático, no Marcos. Sirven, pero miden
    coincidencia con otra IA.
Por eso cada aviso guarda DE DÓNDE sale su etiqueta (campo "fuente"), y las
evals pueden filtrar por fuente.

Relevancia (misma escala que evals/datos/etiquetas.csv):
  3  Marcos pidió postular (oro)
  2  el asistente lo postuló o lo propuso como oportunidad (plata)
  0  el asistente lo descartó por un motivo (plata)
  Propuestos que Marcos NO eligió quedan como None: no sabemos si fue por
  el puesto o por otra cosa (tiempo, ya había postulado...), así que no
  cuentan como negativos.

PRIVACIDAD: los reportes tienen datos personales (teléfono, mail, fecha de
nacimiento, pretensión salarial). Este script NO los copia: del reporte
sólo toma título, empresa, portal, link, prioridad y motivo/razón. Igual, la
salida va a evals/datos_privados/, que git ignora: el repo es público.

Uso:
    python evals/armar_dataset_real.py "C:/.../Asistente Profesional/Reportes"
Salida: evals/datos_privados/inventario.json
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
SALIDA = RAIZ / "datos_privados" / "inventario.json"

# Qué lista semanal eligió Marcos en cada archivo de estado. Se armó a mano
# leyendo cada Estado_postulaciones_*.md (la frase "Pedido de Marcos: ...").
# Clave: el reporte cuya lista numerada se usó. Valor: números elegidos.
ELECCIONES_DE_MARCOS: dict[str, list[int]] = {
    "Reporte_2026-09-25.md": [1, 2, 3, 6],
    "Reporte_2026-10-02.md": [1, 2, 3, 4],  # Estado del 05/10
    "Reporte_2026-10-09.md": [1, 2, 3, 4],
    "Reporte_2026-10-16.md": [1, 2, 3, 4, 5, 6],
    "Reporte_2026-10-31.md": [1, 2, 3, 4, 5, 6, 7, 8],  # Estado del 02/11
    "Reporte_2026-11-20.md": [1, 2, 4, 5, 6, 7, 8],
}

# Tipo de sección según su título. El orden importa: se prueba de arriba a
# abajo y gana la primera que coincide.
TIPOS_SECCION = [
    ("descartada", ("afuera", "descart")),
    ("postulada", ("postulaciones enviadas", "me postulé", "postulé hoy")),
    ("oportunidad", ("oportunidades",)),
]

# Categorías de motivo de descarte, para analizar después si el matcher
# detecta los mismos faltantes. Palabras clave simples, revisables.
CATEGORIAS_MOTIVO = [
    ("ingles", ("inglés", "ingles", "english", "c1", "bilingüe", "fluent")),
    ("experiencia", ("años", "anos", "year", "senior", "ssr", "semi senior", "experiencia previa")),
    (
        "titulo",
        ("graduad", "título", "titulo", "recibid", "degree", "bachelor", "formación de grado"),
    ),
    (
        "rubro",
        (
            "no es análisis",
            "no es datos",
            "otro rubro",
            "núcleo es",
            "nucleo es",
            "no es el suyo",
            "soporte",
            "ventas",
            "marketing",
            "comercial",
        ),
    ),
    ("ubicacion", ("presencial", "santiago", "chile", "méxico", "mexico", "españa", "lejos")),
    ("salario", ("$", "salari", "pretensión", "pretension", "usd")),
]

_LINK = re.compile(r"https?://[^\s)\]|>]+")


def _limpiar(texto: str) -> str:
    """Saca negritas/itálicas de markdown y espacios de más."""
    return re.sub(r"\s+", " ", re.sub(r"[*_`]+", "", texto)).strip()


def _normalizar_link(link: str) -> str:
    """Un mismo aviso aparece con links distintos (con/sin www, con
    parámetros, con / final). Se normaliza para poder deduplicar. En
    LinkedIn el id del aviso alcanza."""
    link = link.strip().rstrip(".,;")
    m = re.search(r"linkedin\.com/jobs/view/(\d+)", link)
    if m:
        return f"https://www.linkedin.com/jobs/view/{m.group(1)}/"
    return re.sub(r"^https?://(www\.)?", "https://", link).rstrip("/")


def _tipo_de_seccion(titulo: str) -> str | None:
    t = titulo.lower()
    for tipo, claves in TIPOS_SECCION:
        if any(c in t for c in claves):
            return tipo
    return None


def _columna(encabezados: list[str], *nombres: str) -> int | None:
    """Índice de la primera columna cuyo encabezado contiene alguno de los
    nombres (los reportes no usan siempre los mismos encabezados)."""
    for i, h in enumerate(encabezados):
        if any(n in h.lower() for n in nombres):
            return i
    return None


def categorizar_motivo(motivo: str) -> list[str]:
    m = motivo.lower()
    return [cat for cat, claves in CATEGORIAS_MOTIVO if any(c in m for c in claves)]


def leer_reporte(ruta: Path) -> list[dict]:
    """Extrae las filas de tablas de avisos de un reporte."""
    filas: list[dict] = []
    tipo = None
    encabezados: list[str] | None = None
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        if linea.startswith("#"):
            tipo = _tipo_de_seccion(linea)
            encabezados = None
            continue
        if not tipo or not linea.startswith("|"):
            if not linea.startswith("|"):
                encabezados = None
            continue
        celdas = [c.strip() for c in linea.strip().strip("|").split("|")]
        if encabezados is None:
            encabezados = celdas
            continue
        if all(re.fullmatch(r":?-+:?", c) or not c for c in celdas):
            continue  # la fila separadora |---|---|
        # posición de cada columna según el encabezado de esta tabla
        i_puesto = _columna(encabezados, "puesto")
        i_empresa = _columna(encabezados, "empresa")
        i_portal = _columna(encabezados, "portal")
        i_motivo = _columna(encabezados, "motivo", "por qué", "por que")
        i_num = _columna(encabezados, "#")
        i_prio = _columna(encabezados, "prioridad")
        texto_fila = " ".join(celdas)
        links = _LINK.findall(texto_fila)
        fila = {
            "reporte": ruta.name,
            "seccion": tipo,
            "numero": None,
            "titulo": _limpiar(celdas[i_puesto])
            if i_puesto is not None and i_puesto < len(celdas)
            else "",
            "empresa": _limpiar(celdas[i_empresa])
            if i_empresa is not None and i_empresa < len(celdas)
            else "",
            "portal": _limpiar(celdas[i_portal])
            if i_portal is not None and i_portal < len(celdas)
            else "",
            "link": _normalizar_link(links[0]) if links else "",
            "motivo": _limpiar(celdas[i_motivo])
            if i_motivo is not None and i_motivo < len(celdas)
            else "",
            "prioridad": _limpiar(celdas[i_prio])
            if i_prio is not None and i_prio < len(celdas)
            else "",
        }
        if i_num is not None and i_num < len(celdas):
            m = re.match(r"\s*(\d+)", celdas[i_num])
            fila["numero"] = int(m.group(1)) if m else None
        if fila["titulo"]:
            filas.append(fila)
    return filas


def etiquetar(fila: dict) -> tuple[int | None, str]:
    """(relevancia, fuente) de una fila. Ver la explicación al principio."""
    elegidos = ELECCIONES_DE_MARCOS.get(fila["reporte"])
    if fila["seccion"] == "oportunidad" and elegidos is not None and fila["numero"]:
        if fila["numero"] in elegidos:
            return 3, "marcos_eligio"
        return None, "marcos_no_eligio"
    if fila["seccion"] in ("postulada", "oportunidad"):
        return 2, "asistente_propuso" if fila["seccion"] == "oportunidad" else "asistente_postulo"
    return 0, "asistente_descarto"


# Prioridad de fuentes cuando un mismo aviso aparece varias veces: manda la
# señal de Marcos, después la del asistente más reciente.
_PESO_FUENTE = {
    "marcos_eligio": 4,
    "marcos_no_eligio": 3,
    "asistente_postulo": 2,
    "asistente_propuso": 2,
    "asistente_descarto": 1,
}


def armar_inventario(carpeta: Path) -> list[dict]:
    por_clave: dict[str, dict] = {}
    for ruta in sorted(carpeta.glob("Reporte_*.md")):
        for fila in leer_reporte(ruta):
            relevancia, fuente = etiquetar(fila)
            fila.update(
                relevancia=relevancia,
                fuente=fuente,
                categorias_motivo=categorizar_motivo(fila["motivo"])
                if fuente == "asistente_descarto"
                else [],
            )
            # Sin link, la clave es título+empresa (no se va a poder rescatar
            # la descripción, pero queda registrado).
            clave = fila["link"] or f"{fila['titulo'].lower()}|{fila['empresa'].lower()}"
            previa = por_clave.get(clave)
            if previa is None or _PESO_FUENTE[fuente] >= _PESO_FUENTE[previa["fuente"]]:
                fila["apariciones"] = (previa or {}).get("apariciones", 0) + 1
                por_clave[clave] = fila
            else:
                previa["apariciones"] += 1
    return list(por_clave.values())


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    inventario = armar_inventario(Path(sys.argv[1]))
    SALIDA.parent.mkdir(parents=True, exist_ok=True)
    SALIDA.write_text(json.dumps(inventario, ensure_ascii=False, indent=1), encoding="utf-8")

    con_link = [a for a in inventario if a["link"]]
    print(f"{len(inventario)} avisos únicos ({len(con_link)} con link) -> {SALIDA}")
    print("Por fuente:", dict(Counter(a["fuente"] for a in inventario)))
    print("Con link, por fuente:", dict(Counter(a["fuente"] for a in con_link)))
    print(
        "Dominios:",
        Counter(re.sub(r"https://([^/]+).*", r"\1", a["link"]) for a in con_link).most_common(8),
    )
    print(
        "Motivos de descarte:",
        Counter(c for a in inventario for c in a["categorias_motivo"]).most_common(),
    )


if __name__ == "__main__":
    main()
