"""
test_ubicaciones.py — Tests de "elegir más de un lugar" (23/12/2026).

Lo que se verifica:
  - Se pueden guardar y leer varios lugares en profile["ubicacion"].
  - Una oferta cuenta como cerca si está cerca de CUALQUIERA de los lugares.
  - Lo que la persona elige en la web manda sobre lo que dice el CV.
  - Las ofertas 100% remotas nunca se penalizan por ubicación.
  - Quien elige una provincia del interior ("Córdoba") tiene las ofertas de
    esa provincia como "su zona", sin penalidad.
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import geo  # noqa: E402


def _anotar(ubicacion, location: str, modality: str = "presencial", score: int = 80) -> dict:
    """Anota una oferta para un candidato y devuelve el dict resultante."""
    oferta = {"location": location, "modality": modality, "score": score}
    geo.annotate_job(oferta, geo.parse_candidate_locations(ubicacion) or None)
    return oferta


# ---------------------------------------------------------------------------
# Guardar y leer varios lugares
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("valor, esperadas", [
    (None, []),
    ("", []),
    ([], []),
    ("Vicente López, Buenos Aires", ["Buenos Aires"]),     # perfiles viejos: un lugar
    ("CABA | Córdoba", ["CABA", "Córdoba"]),
    (["CABA", "Córdoba"], ["CABA", "Córdoba"]),
    ("CABA |  ", ["CABA"]),                                 # partes vacias se descartan
])
def test_parse_candidate_locations(valor, esperadas):
    assert [loc.provincia for loc in geo.parse_candidate_locations(valor)] == esperadas


def test_normalizar_saca_repetidos_y_vacios():
    assert geo.normalize_candidate_locations(["CABA", "", "Córdoba", "CABA"]) == ["CABA", "Córdoba"]


# ---------------------------------------------------------------------------
# Lo que se elige manda sobre el CV
# ---------------------------------------------------------------------------

def test_lo_elegido_manda_sobre_el_cv():
    ubic, origen = geo.ubicacion_del_candidato("Palermo, CABA", ["Córdoba"])
    assert ubic == "Córdoba" and origen == "elegida"


def test_varios_elegidos_se_guardan_juntos():
    ubic, origen = geo.ubicacion_del_candidato(None, ["CABA", "Córdoba"])
    assert ubic == "CABA | Córdoba" and origen == "elegida"


def test_sin_eleccion_se_usa_el_cv():
    assert geo.ubicacion_del_candidato("Palermo, CABA", ["", ""]) == ("Palermo, CABA", "cv")


def test_sin_nada_queda_vacio():
    assert geo.ubicacion_del_candidato(None, []) == (None, None)


# ---------------------------------------------------------------------------
# Cercanía con varios lugares
# ---------------------------------------------------------------------------

def test_cuenta_el_lugar_mas_cercano():
    """Con CABA y Córdoba, una oferta en Córdoba no se penaliza aunque
    quede lejos de CABA."""
    oferta = _anotar("CABA | Córdoba", "Nueva Córdoba, Córdoba")
    assert oferta["factor_geo"] == 1.0 and oferta["score_final"] == 80
    assert "Nueva Córdoba" in oferta["proximity_label"]


def test_un_lugar_no_elegido_si_se_penaliza():
    oferta = _anotar("CABA | Córdoba", "Rosario, Santa Fe")
    assert oferta["factor_geo"] < 1.0


@pytest.mark.parametrize("ubicacion", [None, "CABA", "CABA | Córdoba"])
def test_las_remotas_nunca_se_penalizan(ubicacion):
    oferta = _anotar(ubicacion, "Remoto", modality="")
    assert oferta["factor_geo"] == 1.0 and oferta["score_final"] == 80
    assert oferta["proximity_label"] == "Remoto"


def test_sin_ubicacion_no_se_penaliza_nada():
    oferta = _anotar(None, "Rosario, Santa Fe")
    assert oferta["factor_geo"] == 1.0


# ---------------------------------------------------------------------------
# Provincias del interior elegidas en el selector
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("oferta", ["Córdoba, Córdoba", "Río Cuarto, Córdoba"])
def test_elegir_cordoba_hace_de_cordoba_su_zona(oferta):
    assert _anotar("Córdoba", oferta)["factor_geo"] == 1.0


def test_buenos_aires_provincia_no_cuenta_como_una_sola_zona():
    """En Buenos Aires hay zonas finas: elegir "GBA Norte" no hace "su zona"
    a una oferta en Mar del Plata."""
    assert _anotar("GBA Norte", "Mar del Plata, Buenos Aires")["factor_geo"] < 1.0
