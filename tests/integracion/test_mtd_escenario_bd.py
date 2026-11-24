"""Reglas del MTD (migración 0015, ``bd/sql/24_funciones_mtd_escenario.sql``) contra PostgreSQL REAL.

Requiere ``SIGAT_DB_URL_PRUEBAS`` (ver ``conftest.py``). Usa una base TEMPORAL que se borra al final.

Decisiones del Owner (2026-11-24): cuatro decimales por truncamiento; escenarios excluyentes con las
desigualdades de la ET §2.1.1 sobre el catálogo (1,0 es Supresión); HU-03: MTD 0,36 -> Supresión.
D (decisión del Owner): días calendario, ``peri_fin - peri_inicio`` sin sumar 1 (1 al 7 de marzo = 6).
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


# ------------------------------------------------------------------ días de exposición (D)
@pytest.mark.parametrize(
    ("inicio", "fin", "esperado"),
    [
        ("2026-03-01", "2026-03-07", 6),  # decisión del Owner: 6, no 7
        ("2026-02-25", "2026-03-04", 7),  # días calendario, cruza el fin de mes
        ("2028-02-28", "2028-03-01", 2),  # año bisiesto: incluye el 29 de febrero
        ("2026-03-01", "2026-03-01", 0),  # periodo de un solo día
        ("2026-03-07", "2026-03-01", None),  # fin anterior al inicio: inválido
    ],
)
def test_dias_de_exposicion(h: SimpleNamespace, bd: str, inicio: str, fin: str, esperado: int | None) -> None:
    sql = f"SELECT sigat.fn_dias_exposicion(DATE '{inicio}', DATE '{fin}')"
    assert _valor(h, bd, sql) == esperado


def test_dias_con_fechas_nulas(h: SimpleNamespace, bd: str) -> None:
    assert _valor(h, bd, "SELECT sigat.fn_dias_exposicion(NULL, DATE '2026-03-07')") is None
    assert _valor(h, bd, "SELECT sigat.fn_dias_exposicion(DATE '2026-03-01', NULL)") is None


def test_periodo_de_un_dia_no_produce_mtd(h: SimpleNamespace, bd: str) -> None:
    """D = 0: la división no se intenta (no hay error de división entre cero) y no hay MTD ni escenario."""
    fila = h.consulta(
        bd,
        "SELECT sigat.fn_mtd_truncado(4, 2, sigat.fn_dias_exposicion(DATE '2026-03-01', DATE '2026-03-01')),"
        "       sigat.fn_escenario_mtd(sigat.fn_mtd_truncado(4, 2, 0))",
    )
    assert fila == [(None, None)]


def test_la_tabla_rechaza_periodos_con_fechas_invertidas(h: SimpleNamespace, bd: str) -> None:
    r = h.psql(
        bd,
        "-c",
        # Sin disparadores (fn_periodo_valida se ejecutaría antes): se aísla el CHECK de fechas, que sigue activo.
        "SET session_replication_role = replica;"
        " INSERT INTO sigat.periodo_trampeo (lote_id, vigi_id, prog_id, peri_inicio, peri_fin)"
        " VALUES (1, 1, 1, DATE '2026-03-07', DATE '2026-03-01')",
    )
    assert r.returncode != 0
    assert "periodo_trampeo_rango_valido" in r.stderr


# ------------------------------------------------------------------ truncamiento a cuatro decimales
@pytest.mark.parametrize(
    ("moscas", "trampas", "dias", "esperado"),
    [
        (9, 5, "5", Decimal("0.3600")),  # HU-03: 9 / (5 × 5) = 0,36 exacto
        (2, 3, "1", Decimal("0.6666")),  # redondeado sería 0,6667
        (1, 3, "1", Decimal("0.3333")),
        (0, 5, "7", Decimal("0.0000")),  # sin capturas: MTD 0, no nulo
        (999996, 1000, "10000", Decimal("0.0999")),  # 0,0999996: round(…, 6) daría 0,100000
        (5, 0, "7", None),  # sin trampas: no hay MTD
        (5, 4, "0", None),  # sin días: no hay MTD
    ],
)
def test_mtd_truncado_a_cuatro_decimales(
    h: SimpleNamespace, bd: str, moscas: int, trampas: int, dias: str, esperado: Decimal | None
) -> None:
    sql = f"SELECT sigat.fn_mtd_truncado({moscas}, {trampas}, CAST('{dias}' AS numeric))"
    assert _valor(h, bd, sql) == esperado


def test_truncar_desde_los_componentes_y_no_desde_el_valor_redondeado(h: SimpleNamespace, bd: str) -> None:
    """indice_mtd.indi_valor (round 6) truncado daría 0,1000 (Erradicación por el borde); desde los
    componentes es 0,0999."""
    assert _valor(h, bd, "SELECT trunc(round(999996::numeric / (1000 * 10000), 6), 4)") == Decimal("0.1000")
    assert _valor(h, bd, "SELECT sigat.fn_mtd_truncado(999996, 1000, 10000)") == Decimal("0.0999")


# ------------------------------------------------------------------ escenarios excluyentes
@pytest.mark.parametrize(
    ("mtd", "escenario"),
    [
        ("0", "Exclusión"),
        ("0.0001", "Erradicación"),
        ("0.1", "Erradicación"),  # borde: 0 < MTD <= 0,1
        ("0.1001", "Supresión"),
        ("0.36", "Supresión"),  # HU-03
        ("1.0", "Supresión"),  # borde: decisión del Owner (igual al umbral de Supresión -> Supresión)
        ("1.0001", "Área infestada"),
        ("250", "Área infestada"),  # sin techo
    ],
)
def test_escenario_por_valor_y_bordes(h: SimpleNamespace, bd: str, mtd: str, escenario: str) -> None:
    assert _escenario(h, bd, mtd) == escenario


def test_sin_mtd_no_hay_escenario(h: SimpleNamespace, bd: str) -> None:
    assert _valor(h, bd, "SELECT sigat.fn_escenario_mtd(NULL)") is None


def test_los_escenarios_no_se_solapan_en_todo_el_rango(h: SimpleNamespace, bd: str) -> None:
    """Cada valor de 0,0000 a 2,0000 (paso 0,0001) cae en EXACTAMENTE un escenario (la función devuelve
    NULL si hubiera cero o más de uno)."""
    sin_unico = _valor(
        h,
        bd,
        "SELECT count(*) FROM generate_series(0, 20000) i WHERE sigat.fn_escenario_mtd(i / 10000.0) IS NULL",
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


# ------------------------------------------------------------------ HU-03
def test_hu03_mtd_036_es_supresion(h: SimpleNamespace, bd: str) -> None:
    """HU-03 (PW02b): periodo del 2026-03-01 al 2026-03-06 (D = 5), 9 especímenes, 5 trampas
    -> MTD 9 / (5 × 5) = 0,3600 -> Supresión. Las tres reglas encadenadas desde las fechas del periodo."""
    fila = h.consulta(
        bd,
        "SELECT x.d, x.mtd, e.esce_descripcion"
        "  FROM (SELECT d, sigat.fn_mtd_truncado(9, 5, d) AS mtd"
        "          FROM sigat.fn_dias_exposicion(DATE '2026-03-01', DATE '2026-03-06') AS d) x"
        "  LEFT JOIN sigat.escenario_trampeo e ON e.esce_id = sigat.fn_escenario_mtd(x.mtd)",
    )
    assert fila == [(5, Decimal("0.3600"), "Supresión")]
