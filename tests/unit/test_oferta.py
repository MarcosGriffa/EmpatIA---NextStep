"""
test_oferta.py — Tests del contrato esquemas.Oferta y de normalize_job.

Lo que importa verificar:
  - Todo scraper que pase por normalize_job devuelve SIEMPRE las mismas
    claves, con texto (nunca None).
  - Los valores raros se corrigen en vez de hacer fallar la oferta.
  - Validar un dict que ya fue enriquecido por el pipeline (similarity,
    score, job_id...) no falla por las claves de mas.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from esquemas import Oferta  # noqa: E402
from sources.base import normalize_job  # noqa: E402

CLAVES = {"source", "title", "company", "location", "modality", "description", "url",
          "posted_at", "scraped_at"}


def test_normalize_job_devuelve_un_dict_con_todas_las_claves():
    oferta = normalize_job("computrabajo", "Analista de Datos")
    assert isinstance(oferta, dict)          # el resto del repo sigue con dicts
    assert set(oferta) == CLAVES
    assert all(isinstance(v, str) for v in oferta.values())


def test_none_se_convierte_en_texto_vacio():
    oferta = normalize_job("jooble", "Dev", company=None, description=None)  # type: ignore[arg-type]
    assert oferta["company"] == ""
    assert oferta["description"] == ""


def test_limpia_espacios():
    assert normalize_job("x", "  Mozo  ")["title"] == "Mozo"


def test_modalidad_se_normaliza():
    assert normalize_job("x", "t", modality="Remoto ")["modality"] == "remoto"
    assert normalize_job("x", "t", modality="HIBRIDO")["modality"] == "hibrido"


def test_modalidad_desconocida_queda_vacia_y_no_rompe():
    """Mejor "no se sabe" que tirar la oferta entera por un valor raro."""
    assert normalize_job("x", "t", modality="full time")["modality"] == ""


def test_validar_un_dict_enriquecido_ignora_lo_que_sobra():
    enriquecida = {**normalize_job("x", "Dev"), "similarity": 0.8, "score": 70, "job_id": "abc"}
    oferta = Oferta.model_validate(enriquecida)
    assert oferta.title == "Dev"


def test_texto_para_el_modelo_usa_el_titulo_si_no_hay_descripcion():
    """Reemplaza al `job.get("description") or job.get("title", "")` de antes."""
    texto = Oferta(title="Mozo", company="Bar").texto_para_el_modelo()
    assert "Descripcion: Mozo" in texto


def test_texto_para_el_modelo_respeta_el_recorte():
    texto = Oferta(title="t", description="x" * 2000).texto_para_el_modelo(max_descripcion=1500)
    assert "x" * 1500 in texto and "x" * 1501 not in texto
