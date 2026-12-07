"""Escenario excluyente del MTD (migración 0015, ``bd/sql/24_funciones_mtd_escenario.sql``) contra PostgreSQL REAL.

Requiere ``SIGAT_DB_URL_PRUEBAS`` (ver ``conftest.py``). Usa una base TEMPORAL que se borra al final.

Precisión del MTD: la INSTITUCIONAL ya fusionada (``indice_mtd.indi_valor`` = ``round(…, 6)`` y el motor de
``registro.mtd``). Estas pruebas clasifican valores con esa precisión; la revisión ya no agrega
truncamiento a cuatro decimales ni otra definición de D.

Decisión del Owner (2026-11-24): escenarios excluyentes con las desigualdades de la ET §2.1.1 sobre el
catálogo (1,0 es Supresión); HU-03: MTD 0,36 -> Supresión.
"""

from collections.abc import Iterator
from decimal import Decimal
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.integracion


@pytest.fixture(scope="module")
def bd(h: SimpleNamespace) -> Iterator[str]:
    nombre = h.crear_bd()
    try:
        r = h.alembic(nombre, "upgrade", "head")
        assert r.returncode == 0, r.stderr
        yield nombre
    finally:
        h.borrar_bd(nombre)


def _valor(h: SimpleNamespace, bd: str, sql: str) -> object:
    filas = h.consulta(bd, sql)
    assert len(filas) == 1
    return filas[0][0]


def _escenario(h: SimpleNamespace, bd: str, mtd: str) -> object:
    valor = f"CAST('{mtd}' AS numeric)"
    sql = f"SELECT e.esce_descripcion FROM sigat.escenario_trampeo e WHERE e.esce_id = sigat.fn_escenario_mtd({valor})"  # noqa: S608 (constantes de la prueba)
    filas = h.consulta(bd, sql)
    return filas[0][0] if filas else None


# ------------------------------------------------------------------ la revisión no redefine el MTD
def test_no_existen_funciones_de_otra_precision_ni_de_otro_d(h: SimpleNamespace, bd: str) -> None:
    sql = (
        "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
        " WHERE n.nspname = 'sigat' AND p.proname IN ('fn_mtd_truncado', 'fn_dias_exposicion')"
    )
    assert _valor(h, bd, sql) == 0


def test_la_columna_oficial_tiene_seis_decimales(h: SimpleNamespace, bd: str) -> None:
    """La referencia es indice_mtd.indi_valor: numeric(14,6), generada con round(…, 6)."""
    sql = (
        "SELECT numeric_precision, numeric_scale FROM information_schema.columns"
        " WHERE table_schema = 'sigat' AND table_name = 'indice_mtd' AND column_name = 'indi_valor'"
    )
    assert h.consulta(bd, sql) == [(14, 6)]


# ------------------------------------------------------------------ escenarios excluyentes (6 decimales)
@pytest.mark.parametrize(
    ("mtd", "escenario"),
    [
        ("0", "Exclusión"),
        ("0.000000", "Exclusión"),
        ("0.000001", "Erradicación"),  # el menor valor positivo con la precisión oficial
        ("0.100000", "Erradicación"),  # borde: 0 < MTD <= 0,1
        ("0.100001", "Supresión"),
        ("0.199999", "Supresión"),
        ("0.200000", "Supresión"),  # umbral de exportación: el escenario no depende del umbral
        ("0.360000", "Supresión"),  # HU-03
        ("1.000000", "Supresión"),  # borde: decisión del Owner (1,0 es Supresión)
        ("1.000001", "Área infestada"),
        ("250", "Área infestada"),  # sin techo
    ],
)
def test_escenario_por_valor_y_bordes(h: SimpleNamespace, bd: str, mtd: str, escenario: str) -> None:
    assert _escenario(h, bd, mtd) == escenario


def test_sin_mtd_no_hay_escenario(h: SimpleNamespace, bd: str) -> None:
    assert _valor(h, bd, "SELECT sigat.fn_escenario_mtd(NULL)") is None


def test_los_escenarios_no_se_solapan(h: SimpleNamespace, bd: str) -> None:
    """Cada valor cae en EXACTAMENTE un escenario: de 0 a 2 con paso 0,0001 y, alrededor de cada borde, con
    el paso de la precisión oficial (0,000001)."""
    sin_unico = _valor(
        h,
        bd,
        "SELECT count(*) FROM ("
        "  SELECT i / 10000.0 AS v FROM generate_series(0, 20000) i"
        "  UNION ALL SELECT b + d / 1000000.0 FROM unnest(ARRAY[0.1, 1.0]) b, generate_series(-50, 50) d"
        ") x WHERE x.v >= 0 AND sigat.fn_escenario_mtd(x.v) IS NULL",
    )
    assert sin_unico == 0


def test_catalogo_con_solape_no_elige_escenario(h: SimpleNamespace) -> None:
    """Si alguien cargara un catálogo con intervalos solapados, el valor no se asigna arbitrariamente."""
    nombre = h.crear_bd()
    try:
        assert h.alembic(nombre, "upgrade", "head").returncode == 0
        h.psql(
            nombre,
            "-c",
            "INSERT INTO sigat.escenario_trampeo (esce_descripcion, esce_orden, esce_mtd_desde_defecto,"
            " esce_mtd_hasta_defecto, esce_fuente) VALUES ('Solapado', 9, 0.3, 0.4, 'prueba')",
        )
        assert _valor(h, nombre, "SELECT sigat.fn_escenario_mtd(0.36)") is None
        assert _escenario(h, nombre, "0.5") == "Supresión"  # fuera del solape sigue asignándose
    finally:
        h.borrar_bd(nombre)


# ------------------------------------------------------------------ HU-03 con el valor oficial
def test_hu03_mtd_oficial_036_es_supresion(h: SimpleNamespace, bd: str) -> None:
    """HU-03 (PW02b): 9 especímenes, 5 trampas, D = 5 -> valor oficial round(9 / 25, 6) = 0,360000 ->
    Supresión. Se clasifica el valor con la misma expresión que genera indice_mtd.indi_valor."""
    fila = h.consulta(
        bd,
        "SELECT x.mtd, e.esce_descripcion"
        "  FROM (SELECT round(9::numeric / NULLIF(5 * 5::numeric, 0), 6) AS mtd) x"
        "  LEFT JOIN sigat.escenario_trampeo e ON e.esce_id = sigat.fn_escenario_mtd(x.mtd)",
    )
    assert fila == [(Decimal("0.360000"), "Supresión")]
