"""Sprint 5 — ``fn_planificacion_valida`` (disparador de ``planificacion``, bd/sql/08_ajustes_v8.sql) contra
PostgreSQL REAL. Solo pruebas: no modifica la función ni el módulo de planificación.

Requiere ``SIGAT_DB_URL_PRUEBAS`` (ver ``conftest.py``). Base TEMPORAL que se borra al final. Cada caso corre
en su propia transacción, que se revierte, con ``sigat.usuario_actual`` = actor (como la API). Así se prueba
la regla en la BD aunque el servicio también valide antes (defensa en profundidad).

Actores: Gloria (agrónoma, usua 4) crea; Ana (productora, 2) responde; Tomás (técnico, 1) ejecuta; Bruno
(productor, 3) es ajeno a las planificaciones de Ana.
"""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from types import SimpleNamespace
from typing import Any

import asyncpg
import pytest

pytestmark = pytest.mark.integracion

TECNICO, ANA, BRUNO, GLORIA = 1, 2, 3, 4
PLAN_PENDIENTE = "00000000-0000-0000-0000-0000000000a1"
PLAN_ACEPTADA = "00000000-0000-0000-0000-0000000000a2"

DATOS = r"""
SET search_path = sigat, public;
INSERT INTO region (regi_id, regi_descripcion) VALUES (1, 'Región de prueba');
INSERT INTO departamento (depa_id, depa_descripcion, regi_id, depa_codigo) VALUES (1, 'Depto', 1, '99');
INSERT INTO municipio (muni_id, muni_descripcion, depa_id, muni_codigo) VALUES (1, 'Muni', 1, '001');
INSERT INTO centro_acopio (cent_id, cent_descripcion, depa_id) VALUES (1, 'Centro', 1);
INSERT INTO persona (pers_cc, pers_nombre, pers_apellido) VALUES
  (1001, 'Adela', 'Admin'), (1002, 'Tomás', 'Técnico'), (2001, 'Ana', 'Productora'),
  (2002, 'Bruno', 'Productor'), (3001, 'Gloria', 'Agrónoma');
INSERT INTO administrador (admi_id, pers_cc, cent_id) VALUES (1, 1001, 1);
INSERT INTO tecnico (tecn_id, pers_cc, cent_id, admi_id, tecn_fecha_registro, esta_id)
  VALUES (1, 1002, 1, 1, DATE '2026-01-01', (SELECT esta_id FROM estado_registro WHERE esta_descripcion = 'activo'));
INSERT INTO productor (pers_cc, prod_fecha_registro, prod_tecnico_registro_id, muni_id) VALUES
  (2001, DATE '2026-01-01', 1, 1), (2002, DATE '2026-01-01', 1, 1);
INSERT INTO usuario (usua_id, pers_cc, usua_usuario, usua_requiere_reinicio, rol_id, esta_id)
SELECT v.id, v.cc, v.usu, true, r.rol_id, e.esta_id
  FROM (VALUES (1, 1002::bigint, 'tecnico.prueba', 'TECNICO'),
               (2, 2001::bigint, 'ana.prueba', 'PRODUCTOR'),
               (3, 2002::bigint, 'bruno.prueba', 'PRODUCTOR'),
               (4, 3001::bigint, 'gloria.prueba', 'AGRONOMO_SUPERVISOR'),
               (5, 1001::bigint, 'admin.prueba', 'ADMINISTRADOR')) v(id, cc, usu, rol)
  JOIN rol r ON r.rol_codigo = v.rol
  JOIN estado_registro e ON e.esta_descripcion = 'activo';
INSERT INTO predio (pred_id, pred_nombre, muni_id, pred_area, pers_cc, pred_fecha_registro, pred_tecnico_registro_id)
  VALUES (1, 'Predio Ana', 1, 10, 2001, DATE '2026-01-01', 1);
INSERT INTO usuario_predio (usua_id, pred_id, usup_desde) VALUES (4, 1, DATE '2026-01-01');
INSERT INTO lote (lote_id, lote_codigo, lote_descripcion, lote_area, pred_id, lote_fecha_registro, lote_tecnico_registro_id)
  VALUES (11, 'L11', 'Lote 1', 2, 1, DATE '2026-01-01', 1);

-- Dos planificaciones de Gloria para Ana, creadas por la vía normal (con el disparador activo).
SELECT set_config('sigat.usuario_actual', '4', true);
INSERT INTO planificacion (plan_id, usua_id_destinatario, usua_id_creador, plan_actividad, plan_fecha_inicio,
                           plan_fecha_fin, plan_estado)
  VALUES ('00000000-0000-0000-0000-0000000000a1', 2, 4, 'Muestreo', DATE '2026-03-01', DATE '2026-03-10', 'pendiente'),
         ('00000000-0000-0000-0000-0000000000a2', 2, 4, 'Poda', DATE '2026-03-01', DATE '2026-03-10', 'pendiente');
INSERT INTO planificacion_lote (plan_id, lote_id) VALUES
  ('00000000-0000-0000-0000-0000000000a1', 11), ('00000000-0000-0000-0000-0000000000a2', 11);
-- Ana acepta la segunda (el destinatario responde).
SELECT set_config('sigat.usuario_actual', '2', true);
UPDATE planificacion SET plan_estado = 'aceptada' WHERE plan_id = '00000000-0000-0000-0000-0000000000a2';
"""


def _dsn(h: SimpleNamespace, nombre: str) -> str:
    return str(h.url(nombre)).replace("postgresql+asyncpg://", "postgresql://", 1)


@pytest.fixture(scope="module")
def bd(h: SimpleNamespace) -> Iterator[str]:
    nombre = h.crear_bd()
    try:
        r = h.alembic(nombre, "upgrade", "head")
        assert r.returncode == 0, r.stderr

        async def _cargar() -> None:
            con = await asyncpg.connect(_dsn(h, nombre))
            try:
                async with con.transaction():
                    await con.execute(DATOS)
            finally:
                await con.close()

        asyncio.run(_cargar())
        yield nombre
    finally:
        h.borrar_bd(nombre)


class _Revertir(Exception):
    """Fuerza el ROLLBACK de la transacción de cada caso."""


def como(
    h: SimpleNamespace, bd: str, actor: int, trabajo: Callable[[asyncpg.Connection], Awaitable[Any]]
) -> Any:
    """Ejecuta ``trabajo`` en una transacción con ``sigat.usuario_actual`` = actor y la revierte siempre."""
    resultado: list[Any] = []

    async def _correr() -> None:
        con = await asyncpg.connect(_dsn(h, bd))
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('sigat.usuario_actual', $1, true)", str(actor))
                resultado.append(await trabajo(con))
                raise _Revertir
        except _Revertir:
            pass
        finally:
            await con.close()

    asyncio.run(_correr())
    return resultado[0] if resultado else None


def rechaza(h: SimpleNamespace, bd: str, actor: int, sql: str, *args: Any) -> asyncpg.PostgresError:
    """El SQL debe fallar en la BD; devuelve el error para revisar código y mensaje."""

    async def _t(con: asyncpg.Connection) -> asyncpg.PostgresError:
        with pytest.raises(asyncpg.PostgresError) as e:
            await con.execute(sql, *args)
        return e.value

    error: asyncpg.PostgresError = como(h, bd, actor, _t)
    return error


NUEVA = """
INSERT INTO sigat.planificacion (usua_id_destinatario, usua_id_creador, plan_actividad, plan_fecha_inicio,
                                 plan_fecha_fin, plan_estado, plan_id_origen)
VALUES ($1, $2, 'Actividad', $3::text::date, $4::text::date, $5, $6::text::uuid)
"""


# ------------------------------------------------------------------ creación
def test_el_agronomo_crea_una_planificacion_pendiente_para_el_productor(h: SimpleNamespace, bd: str) -> None:
    async def _t(con: asyncpg.Connection) -> str:
        await con.execute(NUEVA, ANA, GLORIA, "2026-04-01", "2026-04-05", "pendiente", None)
        estado: str = await con.fetchval(
            "SELECT plan_estado FROM sigat.planificacion WHERE plan_actividad = 'Actividad'"
        )
        return estado

    assert como(h, bd, GLORIA, _t) == "pendiente"


def test_el_creador_debe_ser_el_usuario_autenticado(h: SimpleNamespace, bd: str) -> None:
    e = rechaza(h, bd, ANA, NUEVA, ANA, GLORIA, "2026-04-01", None, "pendiente", None)
    assert e.sqlstate == "42501"  # insufficient_privilege
    assert "El creador debe coincidir con el usuario autenticado" in str(e)


def test_solo_un_agronomo_crea_planificaciones(h: SimpleNamespace, bd: str) -> None:
    e = rechaza(h, bd, BRUNO, NUEVA, ANA, BRUNO, "2026-04-01", None, "pendiente", None)
    assert "Solo un Agrónomo/Supervisor crea planificaciones" in str(e)


@pytest.mark.parametrize("destinatario", [GLORIA, 5])  # otra agrónoma (ella misma) o un administrador
def test_el_destinatario_debe_ser_tecnico_o_productor(h: SimpleNamespace, bd: str, destinatario: int) -> None:
    e = rechaza(h, bd, GLORIA, NUEVA, destinatario, GLORIA, "2026-04-01", None, "pendiente", None)
    assert e.sqlstate in {"23000", "23514"}  # regla del disparador o CHECK planificacion_distintas_personas


def test_toda_planificacion_nace_pendiente(h: SimpleNamespace, bd: str) -> None:
    e = rechaza(h, bd, GLORIA, NUEVA, ANA, GLORIA, "2026-04-01", None, "aceptada", None)
    assert "Toda planificación nace pendiente" in str(e)


def test_la_del_productor_no_sale_de_otra_planificacion(h: SimpleNamespace, bd: str) -> None:
    e = rechaza(h, bd, GLORIA, NUEVA, ANA, GLORIA, "2026-03-02", None, "pendiente", PLAN_ACEPTADA)
    assert "no sale de otra planificación" in str(e)


def test_la_actividad_del_tecnico_sale_de_una_planificacion_aceptada(h: SimpleNamespace, bd: str) -> None:
    sin_origen = rechaza(h, bd, GLORIA, NUEVA, TECNICO, GLORIA, "2026-03-02", None, "pendiente", None)
    assert "debe salir de una planificación aprobada" in str(sin_origen)
    origen_pendiente = rechaza(
        h, bd, GLORIA, NUEVA, TECNICO, GLORIA, "2026-03-02", None, "pendiente", PLAN_PENDIENTE
    )
    assert "no está aprobada por el productor" in str(origen_pendiente)

    async def _valida(con: asyncpg.Connection) -> str:
        await con.execute(NUEVA, TECNICO, GLORIA, "2026-03-02", "2026-03-05", "pendiente", PLAN_ACEPTADA)
        return "ok"

    assert como(h, bd, GLORIA, _valida) == "ok"


def test_las_fechas_de_la_actividad_quedan_dentro_de_la_aprobada(h: SimpleNamespace, bd: str) -> None:
    antes = rechaza(h, bd, GLORIA, NUEVA, TECNICO, GLORIA, "2026-02-28", None, "pendiente", PLAN_ACEPTADA)
    assert "deben estar dentro de las de la planificación aprobada" in str(antes)
    despues = rechaza(
        h, bd, GLORIA, NUEVA, TECNICO, GLORIA, "2026-03-05", "2026-03-15", "pendiente", PLAN_ACEPTADA
    )
    assert "deben estar dentro de las de la planificación aprobada" in str(despues)


# ------------------------------------------------------------------ respuesta y transiciones
def test_la_solicitud_es_inmutable(h: SimpleNamespace, bd: str) -> None:
    e = rechaza(
        h,
        bd,
        ANA,
        "UPDATE sigat.planificacion SET plan_actividad = 'Otra' WHERE plan_id = $1::text::uuid",
        PLAN_PENDIENTE,
    )
    assert "La solicitud de una planificación es inmutable" in str(e)


def test_solo_el_destinatario_responde(h: SimpleNamespace, bd: str) -> None:
    sql = "UPDATE sigat.planificacion SET plan_estado = 'aceptada' WHERE plan_id = $1::text::uuid"
    for intruso in (BRUNO, GLORIA):
        e = rechaza(h, bd, intruso, sql, PLAN_PENDIENTE)
        assert "Solo el destinatario responde la planificación" in str(e)


def test_el_productor_acepta_y_la_bd_registra_quien_y_cuando(h: SimpleNamespace, bd: str) -> None:
    async def _t(con: asyncpg.Connection) -> tuple[Any, ...]:
        await con.execute(
            "UPDATE sigat.planificacion SET plan_estado = 'aceptada' WHERE plan_id = $1::text::uuid",
            PLAN_PENDIENTE,
        )
        fila = await con.fetchrow(
            "SELECT plan_estado, usua_id_respuesta, plan_respondida_en IS NOT NULL AS fecha"
            "  FROM sigat.planificacion WHERE plan_id = $1::text::uuid",
            PLAN_PENDIENTE,
        )
        return tuple(fila)

    assert como(h, bd, ANA, _t) == ("aceptada", ANA, True)


def test_el_rechazo_exige_motivo(h: SimpleNamespace, bd: str) -> None:
    sin_motivo = rechaza(
        h,
        bd,
        ANA,
        "UPDATE sigat.planificacion SET plan_estado = 'rechazada' WHERE plan_id = $1::text::uuid",
        PLAN_PENDIENTE,
    )
    assert sin_motivo.sqlstate == "23514"
    assert sin_motivo.constraint_name == "planificacion_rechazo_con_observacion"

    async def _con_motivo(con: asyncpg.Connection) -> str:
        await con.execute(
            "UPDATE sigat.planificacion SET plan_estado = 'rechazada', plan_observacion_respuesta = 'No se puede esa semana'"
            " WHERE plan_id = $1::text::uuid",
            PLAN_PENDIENTE,
        )
        estado: str = await con.fetchval(
            "SELECT plan_estado FROM sigat.planificacion WHERE plan_id = $1::text::uuid", PLAN_PENDIENTE
        )
        return estado

    assert como(h, bd, ANA, _con_motivo) == "rechazada"


@pytest.mark.parametrize(("plan", "nuevo"), [(PLAN_PENDIENTE, "completada"), (PLAN_ACEPTADA, "rechazada")])
def test_transiciones_no_permitidas(h: SimpleNamespace, bd: str, plan: str, nuevo: str) -> None:
    sql = (
        "UPDATE sigat.planificacion SET plan_estado = $2, plan_observacion_respuesta = 'Motivo de prueba'"
        " WHERE plan_id = $1::text::uuid"
    )
    e = rechaza(h, bd, ANA, sql, plan, nuevo)
    assert "no permitida para el rol PRODUCTOR" in str(e)


def test_no_se_completa_con_actividades_del_tecnico_pendientes(h: SimpleNamespace, bd: str) -> None:
    async def _t(con: asyncpg.Connection) -> str:
        await con.execute("SELECT set_config('sigat.usuario_actual', $1, true)", str(GLORIA))
        await con.execute(NUEVA, TECNICO, GLORIA, "2026-03-02", "2026-03-05", "pendiente", PLAN_ACEPTADA)
        await con.execute("SELECT set_config('sigat.usuario_actual', $1, true)", str(ANA))
        with pytest.raises(asyncpg.PostgresError) as e:
            await con.execute(
                "UPDATE sigat.planificacion SET plan_estado = 'completada' WHERE plan_id = $1::text::uuid",
                PLAN_ACEPTADA,
            )
        return str(e.value)

    assert "aún tiene actividades de técnicos sin completar" in como(h, bd, ANA, _t)
