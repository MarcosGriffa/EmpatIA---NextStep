"""
preparar_dataset_real.py — Convierte el inventario de avisos REALES en un
dataset con el mismo formato que el sintético (cvs.jsonl, ofertas.jsonl,
etiquetas.csv), para que run_evals.py lo pueda correr con --datos.

De dónde sale cada cosa (todo dentro de evals/datos_privados/, que git
ignora porque el repo es público):
  inventario.json        avisos de los reportes del asistente, con la
                         decisión de cada uno (lo arma armar_dataset_real.py)
  rescate_*.json         el texto completo de cada aviso, rescatado del
                         portal con el navegador (uno por portal; es el
                         localStorage de la página, link -> {desc, title, ...})
  Dataset_avisos.jsonl   (opcional) lo que guarda el asistente diario desde
                         el 25/12/2026: aviso completo + decisión
  CV_Marcos_Griffa.pdf   el CV con el que se compara todo

Etiquetas (escala 0-3, como el sintético; "relevante" = 2 o más):
  3  Marcos lo eligió para postularse
  2  el asistente se postuló o lo propuso
  1  Marcos lo vio y no lo eligió
  0  el asistente lo descartó (con motivo)

Quedan afuera los avisos freelance (Workana, Upwork, Freelancer): son
proyectos, no puestos, y el motor no está pensado para eso. También los que
no tienen descripción: sin texto no hay nada que comparar.

Uso:
    python evals/preparar_dataset_real.py
    python evals/preparar_dataset_real.py --sin-rescates   # sólo con Dataset_avisos.jsonl
Salida: evals/datos_privados/{cvs.jsonl, ofertas.jsonl, etiquetas.csv}
"""

from __future__ import annotations

import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PRIV = HERE / "datos_privados"
sys.path.insert(0, str(ROOT))

# Id fijo del único CV: es el de Marcos.
CV_ID = "MARCOS"

# Portales de freelance: se excluyen (ver docstring).
_FREELANCE = ("workana.com", "upwork.com", "freelancer.com", "soyfreelancer", "domestika")

# Fuente -> relevancia. "marcos_no_eligio" viene como None en el inventario
# (Marcos lo vio y pasó): acá se le pone 1, "visto y no elegido".
_RELEVANCIA = {
    "marcos_eligio": 3,
    "asistente_postulo": 2,
    "asistente_propuso": 2,
    "marcos_no_eligio": 1,
    "asistente_descarto": 0,
}

# Texto que los portales agregan después de la descripción (avisos
# relacionados, botones, advertencias). Se corta en el primero que aparezca.
_FIN_DE_DESCRIPCION = (
    "Ver más avisos de la empresa",
    "Empleos relacionados",
    "Avísame con ofertas similares",
    "Denunciar empleo",
    "Ningún reclutador te pedirá",
    "Bumeran nunca",
    "\nPostularme",
    "\nmostrar menos",
    "\nVer menos",
    "\nShow less",
)


def clave(link: str) -> str:
    """Clave para cruzar links de distintas fuentes: sin www, sin barra final
    ni parámetros (LinkedIn y Bumeran aparecen con y sin www)."""
    link = link.strip().lower().split("?")[0].split("#")[0].rstrip("/")
    return re.sub(r"^https?://(www\.)?", "", link)


def portal_del_link(link: str) -> str:
    """El portal sale del link: en los reportes la columna viene con texto
    libre ("LinkedIn (Solicitud sencilla)", links en markdown, etc.)."""
    k = clave(link)
    for dominio, nombre in (
        ("linkedin.com", "LinkedIn"),
        ("lnkd.in", "LinkedIn"),
        ("computrabajo", "Computrabajo"),
        ("bumeran", "Bumeran"),
        ("zonajobs", "ZonaJobs"),
        ("revistaempleo", "Revista Empleo"),
    ):
        if dominio in k:
            return nombre
    return k.split("/")[0]


def limpiar_empresa(texto: str) -> str:
    """En los reportes la empresa a veces trae lugar o sueldo pegados
    ("ASYTEC — Benavídez (full time) · $..."): se queda con el nombre."""
    return re.split(r" — | · ", texto, maxsplit=1)[0].strip()


def limpiar_descripcion(texto: str) -> str:
    """Saca el encabezado del portal ("Acerca del empleo", "Descripción de la
    oferta"...) y lo que viene después de la descripción."""
    t = texto.strip()
    for encabezado in (
        "Acerca del empleo",
        "About the job",
        "Descripción de la oferta",
        "Descripción del puesto",
    ):
        if t.startswith(encabezado):
            t = t[len(encabezado) :].lstrip()
            break
    corte = len(t)
    for marca in _FIN_DE_DESCRIPCION:
        i = t.find(marca, 200)  # nunca cortar en los primeros 200 caracteres
        if i != -1:
            corte = min(corte, i)
    t = t[:corte]
    # Colapsar renglones vacíos repetidos y espacios al final de línea.
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def leer_rescates() -> dict[str, dict]:
    """Junta todos los rescate_*.json: clave(link) -> datos del aviso."""
    rescates: dict[str, dict] = {}
    for ruta in sorted(PRIV.glob("rescate_*.json")):
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        for link, r in datos.items():
            if r.get("desc"):
                rescates[clave(link)] = r
        print(
            f"  {ruta.name}: {sum(1 for r in datos.values() if r.get('desc'))} con texto de {len(datos)}"
        )
    return rescates


def leer_dataset_asistente() -> list[dict]:
    """Avisos que guardó el asistente diario (Dataset_avisos.jsonl), pasados
    al formato del inventario. Si no está el archivo, lista vacía."""
    ruta = PRIV / "Dataset_avisos.jsonl"
    if not ruta.exists():
        return []
    fuente_por_decision = {
        "ENVIADA": "asistente_postulo",
        "PENDIENTE": "asistente_propuso",
        "DESCARTADA": "asistente_descarto",
    }
    filas = []
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        if not linea.strip():
            continue
        try:
            a = json.loads(linea)
        except json.JSONDecodeError:
            continue  # una línea rota no frena el resto
        fuente = fuente_por_decision.get(str(a.get("decision", "")).upper())
        if not fuente or not a.get("link"):
            continue
        filas.append(
            {
                "reporte": f"Dataset_avisos {a.get('fecha', '')}",
                "titulo": a.get("puesto", ""),
                "empresa": a.get("empresa", ""),
                "portal": a.get("portal", ""),
                "link": a["link"],
                "motivo": a.get("motivo", ""),
                "fuente": fuente,
                "descripcion": a.get("descripcion", ""),
                "ubicacion": a.get("ubicacion", ""),
                "modalidad": a.get("modalidad", ""),
            }
        )
    return filas


def texto_del_cv() -> str:
    """Mismo extractor que usa la web (cv_profile.extract_cv_text)."""
    from cv_profile import extract_cv_text

    pdf = PRIV / "CV_Marcos_Griffa.pdf"
    if not pdf.exists():
        sys.exit(f"Falta {pdf}: copiá ahí tu CV actual.")
    return extract_cv_text(pdf)


def main() -> None:
    inventario = json.loads((PRIV / "inventario.json").read_text(encoding="utf-8"))
    print("Rescates:")
    rescates = leer_rescates()
    # Sin los textos rescatados el dataset queda en una fracción (25/12/2026:
    # se corrió sin ellos y salieron 23 avisos en vez de ~190). Se frena
    # antes de gastar llamadas, salvo que se pida a propósito.
    if not rescates and "--sin-rescates" not in sys.argv:
        sys.exit(
            f"No hay ningún rescate_*.json con texto en {PRIV}.\n"
            "Copialos ahí (el navegador los baja a Descargas) y volvé a correr.\n"
            "Si de verdad querés seguir sin ellos: --sin-rescates"
        )
    del_asistente = leer_dataset_asistente()
    print(f"Dataset del asistente diario: {len(del_asistente)} avisos")

    # Se recorren primero los del inventario (tienen las decisiones de
    # Marcos) y después los del asistente diario que no estaban.
    vistos: set[str] = set()
    ofertas, etiquetas = [], []
    excluidos: Counter = Counter()
    from armar_dataset_real import categorizar_motivo

    for a in [*inventario, *del_asistente]:
        link = a.get("link", "")
        if not link:
            excluidos["sin link"] += 1
            continue
        k = clave(link)
        if k in vistos:
            continue
        if any(f in k for f in _FREELANCE):
            excluidos["freelance"] += 1
            continue
        r = rescates.get(k, {})
        desc = limpiar_descripcion(a.get("descripcion") or r.get("desc", ""))
        if len(desc) < 150:
            excluidos["sin descripción"] += 1
            continue
        vistos.add(k)
        oid = f"R{len(ofertas) + 1:03d}"
        cats = a.get("categorias_motivo")
        if cats is None:
            cats = categorizar_motivo(a["motivo"]) if a["fuente"] == "asistente_descarto" else []
        ofertas.append(
            {
                "oferta_id": oid,
                "titulo": a.get("titulo", "") or r.get("title", ""),
                "empresa": limpiar_empresa(a.get("empresa", "")),
                "zona": a.get("ubicacion", ""),
                "modalidad": a.get("modalidad", ""),
                "source": portal_del_link(link),
                "link": link,
                "descripcion": desc,
                "fuente": a["fuente"],
                "categorias_motivo": cats,
                "reporte": a.get("reporte", ""),
                "aviso_cerrado": bool(r.get("cerrado")),
            }
        )
        etiquetas.append(
            {
                "cv_id": CV_ID,
                "oferta_id": oid,
                "relevancia": _RELEVANCIA[a["fuente"]],
                "motivo": a.get("motivo", ""),
            }
        )

    cv = {"cv_id": CV_ID, "nombre": "Marcos", "texto": texto_del_cv()}
    (PRIV / "cvs.jsonl").write_text(json.dumps(cv, ensure_ascii=False) + "\n", encoding="utf-8")
    with open(PRIV / "ofertas.jsonl", "w", encoding="utf-8") as f:
        for o in ofertas:
            f.write(json.dumps(o, ensure_ascii=False) + "\n")
    with open(PRIV / "etiquetas.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["cv_id", "oferta_id", "relevancia", "motivo"])
        w.writeheader()
        w.writerows(etiquetas)

    print(f"\nOfertas en el dataset: {len(ofertas)}")
    print("Por fuente:", dict(Counter(o["fuente"] for o in ofertas)))
    print("Por portal:", dict(Counter(o["source"] for o in ofertas)))
    print("Excluidos:", dict(excluidos))
    print(f"CV: {len(cv['texto'])} caracteres")


if __name__ == "__main__":
    main()
