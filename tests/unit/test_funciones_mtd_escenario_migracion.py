"""Migración 0015 (reglas del MTD: truncamiento y escenario excluyente): coherencia sin base de datos."""

import importlib.util
import re
from pathlib import Path
from types import ModuleType

RAIZ = Path(__file__).resolve().parents[2]
SQL = RAIZ / "bd" / "sql"
ARCHIVO_SQL = SQL / "24_funciones_mtd_escenario.sql"
MIGRACION = RAIZ / "migrations" / "versions" / "0015_funciones_mtd_escenario.py"


def _cargar(ruta: Path, nombre: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(nombre, ruta)
    assert spec is not None
    assert spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_cadena_de_revisiones() -> None:
    m = _cargar(MIGRACION, "migracion_0015")
    assert (m.revision, m.down_revision) == ("0015", "0014")
    assert m.ARCHIVO == ARCHIVO_SQL


def test_es_la_unica_cabeza() -> None:
    """Ninguna otra revisión cuelga de la 0014 (evita dos cabezas de Alembic)."""
    hijos = [
        m.revision
        for m in (_cargar(a, "rev_" + a.stem) for a in (RAIZ / "migrations" / "versions").glob("*.py"))
        if m.down_revision == "0014"
    ]
    assert hijos == ["0015"]


def test_no_es_destructiva_y_esta_registrada() -> None:
    """Mismo chequeo que la CI (scripts/revisar_migraciones.py)."""
    revisor = _cargar(RAIZ / "scripts" / "revisar_migraciones.py", "revisar_migraciones")
    destructivas, problemas = revisor.revisar(
        ["migrations/versions/0015_funciones_mtd_escenario.py", "bd/sql/24_funciones_mtd_escenario.sql"]
    )
    assert destructivas == []
    assert problemas == []


def test_instalacion_por_psql_incluye_el_archivo_despues_de_las_vistas_de_informe() -> None:
    lineas = [x.strip() for x in (SQL / "00_instalar_todo.sql").read_text(encoding="utf-8").splitlines()]
    assert lineas.index(r"\ir 24_funciones_mtd_escenario.sql") > lineas.index(
        r"\ir 17_vistas_informe_local.sql"
    )


def test_el_sql_solo_agrega_las_tres_funciones() -> None:
    texto = re.sub(r"--.*", "", ARCHIVO_SQL.read_text(encoding="utf-8"))
    fuera = re.sub(r"\$\$.*?\$\$", "$$", texto, flags=re.S)
    assert re.findall(r"CREATE OR REPLACE FUNCTION (sigat\.\w+)", fuera) == [
        "sigat.fn_dias_exposicion",
        "sigat.fn_mtd_truncado",
        "sigat.fn_escenario_mtd",
    ]
    assert not re.search(
        r"\b(DROP|ALTER|TRUNCATE|CREATE\s+(?:TABLE|INDEX|UNIQUE|OR\s+REPLACE\s+VIEW))\b", fuera
    )
    assert not re.search(r"\bINSERT\s+INTO\b|\bUPDATE\s+[\w.\"]+\s+SET\b|\bDELETE\s+FROM\b", texto, re.I)


def test_trunca_y_no_redondea() -> None:
    """Decisión del Owner: cuatro decimales por truncamiento, desde los componentes (no desde indi_valor)."""
    texto = ARCHIVO_SQL.read_text(encoding="utf-8")
    cuerpo = texto.split("FUNCTION sigat.fn_mtd_truncado", 1)[1].split("$$", 2)[1]
    assert "trunc(" in cuerpo
    assert "round(" not in cuerpo
    assert "indi_valor" not in cuerpo


def test_d_es_la_diferencia_de_fechas_sin_sumar_uno() -> None:
    """Decisión del Owner: del 1 al 7 de marzo son 6 días (D = peri_fin - peri_inicio)."""
    texto = ARCHIVO_SQL.read_text(encoding="utf-8")
    cuerpo = texto.split("FUNCTION sigat.fn_dias_exposicion", 1)[1].split("$$", 2)[1]
    assert "p_fin - p_inicio" in cuerpo
    assert "+ 1" not in cuerpo
