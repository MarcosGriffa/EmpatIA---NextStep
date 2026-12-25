"""
metricas_real.py — Métricas del motor sobre el dataset REAL (avisos de los
reportes del asistente contra el CV de Marcos). Lo llama run_evals.py al
terminar una corrida con --datos; también se puede correr solo:

    python evals/metricas_real.py --datos evals/datos_privados

Qué responde, en el orden en que aparece en el reporte:
  1. Ranking de producción: de lo que la web le mostraría a Marcos (las
     finalistas ordenadas por el LLM), cuánto sirve. nDCG@10 y P@5, igual
     que con el sintético, para poder comparar.
  2. Separación: con --todas el LLM puntuó TODOS los avisos. ¿Les pone más
     puntaje a los que sí servían que a los descartados? Se mide con AUC
     (la probabilidad de que un aviso bueno al azar saque más que uno
     descartado al azar; 50% = tirar una moneda, 100% = perfecto).
     Se separa "contra Marcos" (sus elecciones reales) de "contra el
     asistente" (decisiones del asistente diario, que es otro LLM).
  3. Descartes por motivo: de los avisos que el asistente descartó por
     experiencia, inglés, título, etc., cuántos el motor igual puntúa alto.
     Ahí está dónde el motor es generoso de más.
  4. Errores concretos: los descartados con más puntaje y los buenos con
     menos, para leerlos uno por uno.
  5. Costo y latencia por aviso.

Salida: <salida>/resumen_real.json y <salida>/reporte_real.md (adentro de
datos_privados, fuera de git: tiene títulos de avisos y textos del motor).
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from metricas import PRECIO_LLM_IN, PRECIO_LLM_OUT, leer_jsonl, ndcg, p95  # noqa: E402

# Puntaje desde el que se cuenta que el motor "recomienda" un aviso. Es el
# corte del amarillo/verde del bot (bot_daily.py) y el mismo que usa
# metricas.py para marcar falsos positivos.
UMBRAL_ALTO = 60
UMBRAL_BAJO = 40

NOMBRE_FUENTE = {
    "marcos_eligio": "Marcos lo eligió",
    "marcos_no_eligio": "Marcos lo vio y pasó",
    "asistente_postulo": "El asistente se postuló",
    "asistente_propuso": "El asistente lo propuso",
    "asistente_descarto": "El asistente lo descartó",
}


def auc(positivos: list[float], negativos: list[float]) -> float | None:
    """Probabilidad de que un positivo al azar puntúe más que un negativo al
    azar (empate cuenta medio). None si falta alguno de los dos grupos."""
    if not positivos or not negativos:
        return None
    gana = sum((p > n) + 0.5 * (p == n) for p in positivos for n in negativos)
    return round(100 * gana / (len(positivos) * len(negativos)), 1)


def media(v: list[float]) -> float | None:
    return round(statistics.mean(v), 1) if v else None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--datos", default=str(HERE / "datos_privados"))
    ap.add_argument("--salida", default="")
    args = ap.parse_args()
    datos = Path(args.datos)
    out = Path(args.salida) if args.salida else datos / "salida"

    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    top_n = meta["explain_top_n"]
    show_n = meta.get("show_top_n", top_n)
    ofertas = {o["oferta_id"]: o for o in leer_jsonl(datos / "ofertas.jsonl")}
    etq = {}
    with open(datos / "etiquetas.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            etq[(r["cv_id"], r["oferta_id"])] = (int(r["relevancia"]), r["motivo"])
    etapa1 = {r["cv_id"]: r for r in leer_jsonl(out / "etapa1.jsonl")}
    llamadas = leer_jsonl(out / "etapa2.jsonl")
    llm = {(r["cv_id"], r["oferta_id"]): r for r in llamadas if r["rep"] == 0}

    resumen: dict = {"meta": meta, "n_ofertas": len(ofertas)}

    # ── 1. Ranking de producción (por CV; hoy hay uno solo) ──
    ranking = {}
    for cv_id, e1 in etapa1.items():
        orden = [oid for oid, _ in e1["ranking"]]
        todas = [etq[(cv_id, o)][0] for o in orden]
        leidas = orden[:top_n]
        final = sorted(
            leidas, key=lambda o: llm.get((cv_id, o), {}).get("score") or 0, reverse=True
        )
        mostradas = final[:show_n]
        rels = [etq[(cv_id, o)][0] for o in mostradas]
        relevantes = [o for o in orden if etq[(cv_id, o)][0] >= 2]
        ranking[cv_id] = {
            "ndcg10_final": round(100 * ndcg(rels, todas, 10), 1),
            # "todas" está en el orden de la etapa 1: es el ranking sin LLM.
            "ndcg10_solo_embeddings": round(100 * ndcg(todas, todas, 10), 1),
            "p5_final": round(100 * sum(r >= 2 for r in rels[:5]) / 5, 1),
            "p10_final": round(100 * sum(r >= 2 for r in rels[:10]) / 10, 1),
            "elegidos_por_marcos_en_mostradas": sum(r == 3 for r in rels),
            "elegidos_por_marcos_total": sum(r == 3 for r in todas),
            "descartados_en_mostradas": sum(r == 0 for r in rels),
            "recall_etapa1": round(100 * sum(o in leidas for o in relevantes) / len(relevantes), 1)
            if relevantes
            else None,
            "mostradas": [
                {
                    "oferta_id": o,
                    "titulo": ofertas[o]["titulo"],
                    "empresa": ofertas[o]["empresa"],
                    "score": llm.get((cv_id, o), {}).get("score"),
                    "fuente": ofertas[o]["fuente"],
                }
                for o in mostradas
            ],
        }
    resumen["ranking"] = ranking

    # ── 2. Separación sobre todo lo puntuado ──
    puntuados = [(k, r) for k, r in llm.items() if isinstance(r.get("score"), (int, float))]
    por_fuente: dict[str, list[float]] = defaultdict(list)
    for (_cv_id, oid), r in puntuados:
        por_fuente[ofertas[oid]["fuente"]].append(r["score"])
    rel_de = {k: etq[k][0] for k, _ in puntuados}
    buenos = [r["score"] for k, r in puntuados if rel_de[k] >= 2]
    descartados = [r["score"] for k, r in puntuados if rel_de[k] == 0]
    resumen["separacion"] = {
        "n_puntuados": len(puntuados),
        "score_medio_por_fuente": {f: media(v) for f, v in por_fuente.items()},
        "n_por_fuente": {f: len(v) for f, v in por_fuente.items()},
        "auc_buenos_vs_descartados": auc(buenos, descartados),
        # Contra Marcos: lo que eligió contra lo que vio y no eligió.
        "auc_marcos_eligio_vs_paso": auc(
            por_fuente["marcos_eligio"], por_fuente["marcos_no_eligio"]
        ),
        "auc_marcos_eligio_vs_descartados": auc(
            por_fuente["marcos_eligio"], por_fuente["asistente_descarto"]
        ),
        "diferencia_media_buenos_menos_descartados": round(media(buenos) - media(descartados), 1)
        if buenos and descartados
        else None,
        "descartados_con_score_alto_pct": round(
            100 * sum(s >= UMBRAL_ALTO for s in descartados) / len(descartados), 1
        )
        if descartados
        else None,
        "buenos_con_score_bajo_pct": round(
            100 * sum(s < UMBRAL_BAJO for s in buenos) / len(buenos), 1
        )
        if buenos
        else None,
    }

    # ── 3. Descartes por motivo ──
    por_motivo: dict[str, list[float]] = defaultdict(list)
    for (cv_id, oid), r in puntuados:
        if rel_de[(cv_id, oid)] == 0:
            for c in ofertas[oid]["categorias_motivo"] or ["otro"]:
                por_motivo[c].append(r["score"])
    resumen["descartes_por_motivo"] = {
        c: {
            "n": len(v),
            "score_medio": media(v),
            "pct_score_alto": round(100 * sum(s >= UMBRAL_ALTO for s in v) / len(v), 1),
        }
        for c, v in sorted(por_motivo.items(), key=lambda kv: -len(kv[1]))
    }

    # ── 4. Errores concretos ──
    def fila(k, r):
        o = ofertas[k[1]]
        return {
            "oferta_id": k[1],
            "titulo": o["titulo"],
            "empresa": o["empresa"],
            "score": r["score"],
            "fuente": o["fuente"],
            "motivo_asistente": etq[k][1],
            "gaps_motor": r.get("gaps", [])[:4],
            "explicacion_motor": r.get("explicacion", ""),
        }

    resumen["generosos"] = [
        fila(k, r)
        for k, r in sorted(
            (x for x in puntuados if rel_de[x[0]] == 0), key=lambda x: -x[1]["score"]
        )[:12]
    ]
    resumen["estrictos"] = [
        fila(k, r)
        for k, r in sorted(
            (x for x in puntuados if rel_de[x[0]] >= 2), key=lambda x: x[1]["score"]
        )[:8]
    ]

    # ── 5. Costo, latencia y consistencia ──
    base = [r for r in llamadas if r["rep"] == 0]
    tin = [r.get("tokens_in") or 0 for r in base]
    tout = [r.get("tokens_out") or 0 for r in base]
    lat = [r["latencia_ms"] for r in base if r.get("latencia_ms")]
    rep = {(r["cv_id"], r["oferta_id"]): r["score"] for r in llamadas if r["rep"] == 1}
    difs = [
        abs(rep[k] - llm[k]["score"])
        for k in rep
        if k in llm
        and isinstance(rep[k], (int, float))
        and isinstance(llm[k].get("score"), (int, float))
    ]
    resumen["costo"] = {
        "llamadas": len(base),
        "json_ok_pct": round(100 * sum(r.get("json_ok") for r in base) / len(base), 1)
        if base
        else None,
        "requests_por_oferta": round(statistics.mean(r.get("requests") or 1 for r in base), 2)
        if base
        else None,
        "usd_por_oferta": round(
            statistics.mean(
                i * PRECIO_LLM_IN / 1e6 + o * PRECIO_LLM_OUT / 1e6
                for i, o in zip(tin, tout, strict=True)
            ),
            6,
        )
        if base
        else None,
        "latencia_ms_mediana": round(statistics.median(lat)) if lat else None,
        "latencia_ms_p95": round(p95(lat)) if lat else None,
        "repeticion_dif_media": round(statistics.mean(difs), 1) if difs else None,
        "repeticion_n": len(difs),
    }

    (out / "resumen_real.json").write_text(
        json.dumps(resumen, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    md = armar_reporte(resumen)
    (out / "reporte_real.md").write_text(md, encoding="utf-8")
    print(md)


def armar_reporte(r: dict) -> str:
    """El mismo resumen, en un markdown para leer."""
    m, s, c = r["meta"], r["separacion"], r["costo"]
    lineas = [
        "# Motor contra avisos reales",
        "",
        f"Corrida del {m['fecha']} · modelo `{m['explain_model']}` · prompt `{m['llm_prompt']}` · "
        f"{r['n_ofertas']} avisos reales · {s['n_puntuados']} puntuados por el LLM.",
        "",
        "## 1. Lo que la web te mostraría",
    ]
    for k in r["ranking"].values():
        lineas += [
            f"- nDCG@10 **{k['ndcg10_final']}** · P@5 **{k['p5_final']}** · P@10 {k['p10_final']}",
            f"- De tus {k['elegidos_por_marcos_total']} elegidos, {k['elegidos_por_marcos_en_mostradas']} "
            f"aparecen entre los que te mostraría. Descartados que se cuelan: {k['descartados_en_mostradas']}.",
            f"- La etapa 1 (embeddings) deja pasar el {k['recall_etapa1']}% de los avisos buenos.",
            "",
            "| # | Aviso | Empresa | Score | Qué pasó en la realidad |",
            "|---|---|---|---|---|",
        ]
        for i, o in enumerate(k["mostradas"], 1):
            lineas.append(
                f"| {i} | {o['titulo']} | {o['empresa']} | {o['score']} | "
                f"{NOMBRE_FUENTE.get(o['fuente'], o['fuente'])} |"
            )
    lineas += [
        "",
        "## 2. ¿Puntúa más alto lo que servía?",
        f"- AUC buenos vs descartados: **{s['auc_buenos_vs_descartados']}%** (50% = moneda, 100% = perfecto)",
        f"- Contra vos: tus elegidos vs los que viste y pasaste: **{s['auc_marcos_eligio_vs_paso']}%**; "
        f"tus elegidos vs descartados: {s['auc_marcos_eligio_vs_descartados']}%",
        f"- Diferencia de puntaje medio (buenos − descartados): {s['diferencia_media_buenos_menos_descartados']} pts",
        f"- Descartados con {UMBRAL_ALTO}+ puntos: {s['descartados_con_score_alto_pct']}% · "
        f"buenos con menos de {UMBRAL_BAJO}: {s['buenos_con_score_bajo_pct']}%",
        "",
        "| Qué pasó | Avisos | Score medio |",
        "|---|---|---|",
    ]
    for f, v in sorted(s["score_medio_por_fuente"].items(), key=lambda kv: -(kv[1] or 0)):
        lineas.append(f"| {NOMBRE_FUENTE.get(f, f)} | {s['n_por_fuente'][f]} | {v} |")
    lineas += [
        "",
        "## 3. Descartes por motivo",
        "",
        f"| Motivo del descarte | Avisos | Score medio | % con {UMBRAL_ALTO}+ |",
        "|---|---|---|---|",
    ]
    for cat, v in r["descartes_por_motivo"].items():
        lineas.append(f"| {cat} | {v['n']} | {v['score_medio']} | {v['pct_score_alto']}% |")
    lineas += ["", "## 4. Donde el motor es generoso de más (descartados con más puntaje)", ""]
    for g in r["generosos"]:
        lineas.append(
            f"- **{g['score']}** · {g['titulo']} ({g['empresa']}): el asistente lo descartó por "
            f'"{g["motivo_asistente"][:160]}". Gaps que vio el motor: {", ".join(g["gaps_motor"]) or "—"}'
        )
    lineas += ["", "## 4b. Donde es estricto de más (buenos con menos puntaje)", ""]
    for g in r["estrictos"]:
        lineas.append(
            f"- **{g['score']}** · {g['titulo']} ({g['empresa']}) — "
            f"{NOMBRE_FUENTE.get(g['fuente'], g['fuente'])}. Gaps: {', '.join(g['gaps_motor']) or '—'}"
        )
    lineas += [
        "",
        "## 5. Costo y latencia",
        f"- {c['llamadas']} llamadas · JSON ok {c['json_ok_pct']}% · {c['requests_por_oferta']} requests por aviso",
        f"- US$ {c['usd_por_oferta']} por aviso · latencia mediana {c['latencia_ms_mediana']} ms, "
        f"p95 {c['latencia_ms_p95']} ms",
        f"- Mismo aviso dos veces: difiere {c['repeticion_dif_media']} pts en promedio ({c['repeticion_n']} pares)",
        "",
        "Notas: las etiquetas 2 y 0 son decisiones del asistente diario (otro LLM), no tuyas; "
        "las tuyas son las 3 (elegiste) y 1 (viste y pasaste). Todo se compara contra tu CV actual, "
        "aunque los avisos de septiembre se decidieron con una versión anterior.",
    ]
    return "\n".join(lineas) + "\n"


if __name__ == "__main__":
    main()
