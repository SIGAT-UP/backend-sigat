"""Sprint 5 — ``operacion_sync`` idempotente, por la API real (POST /sincronizacion/lotes) contra PostgreSQL.

Solo pruebas: no modifica el módulo de sincronización. Requiere ``SIGAT_DB_URL_PRUEBAS``; base TEMPORAL.

Contrato vigente (HU-02, decisión D1): el lote responde 207 con un resultado por operación. La clave de
idempotencia es (``disp_id``, ``cliente_id``):
* mismo identificador y misma huella  -> ``idempotente_repetida``: mismo ``oper_id``, sin efectos nuevos;
  el reenvío queda en ``recepcion_sync``.
* mismo identificador y otra huella    -> ``conflicto_contenido``: no se crea nada.

El técnico (usua 1) ve el lote 11 porque tiene una actividad pendiente asignada sobre él.
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from fastapi.testclient import TestClient

from sigat_api.compartido.tipos import Cliente, RolCodigo
from sigat_api.modules.sincronizacion import huella

pytestmark = pytest.mark.integracion

P = "/api/v1"
TECNICO = 1
DISP = "00000000-0000-0000-0000-0000000000d1"

DATOS = r"""
SET search_path = sigat, public;
INSERT INTO region (regi_id, regi_descripcion) VALUES (1, 'Región de prueba');
INSERT INTO departamento (depa_id, depa_descripcion, regi_id, depa_codigo) VALUES (1, 'Depto', 1, '99');
INSERT INTO municipio (muni_id, muni_descripcion, depa_id, muni_codigo) VALUES (1, 'Muni', 1, '001');
INSERT INTO centro_acopio (cent_id, cent_descripcion, depa_id) VALUES (1, 'Centro', 1);
INSERT INTO persona (pers_cc, pers_nombre, pers_apellido) VALUES
  (1001, 'Adela', 'Admin'), (1002, 'Tomás', 'Técnico'), (2001, 'Ana', 'Productora'), (3001, 'Gloria', 'Agrónoma');
INSERT INTO administrador (admi_id, pers_cc, cent_id) VALUES (1, 1001, 1);
INSERT INTO tecnico (tecn_id, pers_cc, cent_id, admi_id, tecn_fecha_registro, esta_id)
  VALUES (1, 1002, 1, 1, DATE '2026-01-01', (SELECT esta_id FROM estado_registro WHERE esta_descripcion = 'activo'));
INSERT INTO productor (pers_cc, prod_fecha_registro, prod_tecnico_registro_id, muni_id)
  VALUES (2001, DATE '2026-01-01', 1, 1);
INSERT INTO usuario (usua_id, pers_cc, usua_usuario, usua_requiere_reinicio, rol_id, esta_id)
SELECT v.id, v.cc, v.usu, true, r.rol_id, e.esta_id
  FROM (VALUES (1, 1002::bigint, 'tecnico.prueba', 'TECNICO'),
               (2, 2001::bigint, 'ana.prueba', 'PRODUCTOR'),
               (4, 3001::bigint, 'gloria.prueba', 'AGRONOMO_SUPERVISOR')) v(id, cc, usu, rol)
  JOIN rol r ON r.rol_codigo = v.rol
  JOIN estado_registro e ON e.esta_descripcion = 'activo';
INSERT INTO predio (pred_id, pred_nombre, muni_id, pred_area, pers_cc, pred_fecha_registro, pred_tecnico_registro_id)
  VALUES (1, 'Predio Ana', 1, 10, 2001, DATE '2026-01-01', 1);
INSERT INTO usuario_predio (usua_id, pred_id, usup_desde) VALUES (4, 1, DATE '2026-01-01'), (1, 1, DATE '2026-01-01');
INSERT INTO lote (lote_id, lote_codigo, lote_descripcion, lote_area, pred_id, lote_fecha_registro, lote_tecnico_registro_id)
  VALUES (11, 'L11', 'Lote 1', 2, 1, DATE '2026-01-01', 1);
INSERT INTO dispositivo (disp_id, disp_plataforma) VALUES ('00000000-0000-0000-0000-0000000000d1', 'android');

-- Asignación del técnico al lote 11: Gloria propone, Ana aprueba y Gloria asigna la actividad al técnico
-- (cadena real con el disparador fn_planificacion_valida activo).
SELECT set_config('sigat.usuario_actual', '4', true);
INSERT INTO planificacion (plan_id, usua_id_destinatario, usua_id_creador, plan_actividad, plan_fecha_inicio, plan_estado)
  VALUES ('00000000-0000-0000-0000-0000000000a1', 2, 4, 'Monitoreo', DATE '2026-01-01', 'pendiente');
INSERT INTO planificacion_lote (plan_id, lote_id) VALUES ('00000000-0000-0000-0000-0000000000a1', 11);
SELECT set_config('sigat.usuario_actual', '2', true);
UPDATE planificacion SET plan_estado = 'aceptada' WHERE plan_id = '00000000-0000-0000-0000-0000000000a1';
SELECT set_config('sigat.usuario_actual', '4', true);
INSERT INTO planificacion (plan_id, usua_id_destinatario, usua_id_creador, plan_actividad, plan_fecha_inicio,
                           plan_estado, plan_id_origen)
  VALUES ('00000000-0000-0000-0000-0000000000a2', 1, 4, 'Lectura', DATE '2026-01-01', 'pendiente',
          '00000000-0000-0000-0000-0000000000a1');
INSERT INTO planificacion_lote (plan_id, lote_id) VALUES ('00000000-0000-0000-0000-0000000000a2', 11);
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


@pytest.fixture(scope="module")
def api(bd: str, h: SimpleNamespace) -> Iterator[TestClient]:
    from sigat_api.config import obtener_configuracion
    from sigat_api.infra.db import motor

    mp = pytest.MonkeyPatch()
    mp.setenv("SIGAT_DB_URL", h.url(bd))
    obtener_configuracion.cache_clear()
    motor._motor = None
    from sigat_api.main import crear_app

    with TestClient(crear_app()) as c:
        yield c
    mp.undo()
    obtener_configuracion.cache_clear()
    motor._motor = None


def _token() -> dict[str, str]:
    from sigat_api.config import obtener_configuracion
    from sigat_api.infra.seguridad.tokens import ServicioTokens

    jwt, _ = ServicioTokens(obtener_configuracion()).emitir_acceso(
        TECNICO, RolCodigo.TECNICO, UUID(DISP), Cliente.MOVIL
    )
    return {"Authorization": f"Bearer {jwt}"}


def _visita(cliente_id: str, visi_id: str, minutos_atras: int = 120) -> dict[str, Any]:
    """Operación 'visita' versión 1 con su huella canónica (la misma función que usa el servidor)."""
    ahora = datetime.now(UTC)
    inicio = ahora - timedelta(minutes=minutos_atras)
    fin = inicio + timedelta(minutes=30)

    op = SimpleNamespace(
        entidad="visita",
        accion="crear",
        registro_id=visi_id,
        version=1,
        linaje=None,
        t_observacion=inicio,
        datos={
            "pred_id": 1,
            "lote_ids": [11],
            "visi_t_inicio_obs": inicio.isoformat(),
            "visi_t_fin_obs": fin.isoformat(),
        },
    )

    return {
        "cliente_id": cliente_id,
        "entidad": "visita",
        "accion": "crear",
        "registro_id": visi_id,
        "version": 1,
        "linaje": None,
        "t_observacion": inicio.isoformat(),
        "t_captura": (fin + timedelta(minutes=1)).isoformat(),
        "hash_contenido": huella.calcular(huella.contenido_canonico(op)),
        "datos": op.datos,
    }


def _enviar(api: TestClient, *ops: dict[str, Any]) -> Any:
    r = api.post(
        f"{P}/sincronizacion/lotes",
        json={"disp_id": DISP, "enviado_en": datetime.now(UTC).isoformat(), "operaciones": list(ops)},
        headers=_token(),
    )
    assert r.status_code == 207, r.text  # contrato aprobado: 207 Multi-Status
    return r.json()["resultados"]


def _conteos(h: SimpleNamespace, bd: str, cliente_id: str, visi_id: str) -> tuple[Any, ...]:
    [fila] = h.consulta(
        bd,
        "SELECT (SELECT count(*) FROM sigat.operacion_sync WHERE oper_cliente_id = '"  # noqa: S608 (UUID de la prueba)
        + cliente_id
        + "'::uuid),"
        " (SELECT count(*) FROM sigat.visita WHERE visi_id = '" + visi_id + "'::uuid),"
        " (SELECT count(*) FROM sigat.recepcion_sync r JOIN sigat.operacion_sync o USING (oper_id)"
        "   WHERE o.oper_cliente_id = '" + cliente_id + "'::uuid)",
    )
    return fila


def test_reenviar_la_misma_operacion_no_duplica_nada(api: TestClient, h: SimpleNamespace, bd: str) -> None:
    cliente, visi = str(uuid4()), str(uuid4())
    op = _visita(cliente, visi)

    [primero] = _enviar(api, op)
    assert primero["resultado"] == "alta_nueva", primero
    oper_id = primero["oper_id"]
    assert _conteos(h, bd, cliente, visi)[:2] == (1, 1)

    for _ in range(2):  # dos reintentos idénticos (p. ej. sin respuesta por red)
        [repetido] = _enviar(api, op)
        assert repetido["resultado"] == "idempotente_repetida"
        assert repetido["oper_id"] == oper_id  # la MISMA operación
    operaciones, visitas, recepciones = _conteos(h, bd, cliente, visi)
    assert (operaciones, visitas) == (1, 1)  # sin efectos duplicados
    assert recepciones >= 2  # los reenvíos quedan registrados


def test_mismo_identificador_con_otro_contenido_es_conflicto(
    api: TestClient, h: SimpleNamespace, bd: str
) -> None:
    cliente, visi = str(uuid4()), str(uuid4())
    [primero] = _enviar(api, _visita(cliente, visi, minutos_atras=200))
    assert primero["resultado"] == "alta_nueva"

    distinto = _visita(cliente, visi, minutos_atras=190)  # mismo cliente_id, otra hora -> otra huella
    [conflicto] = _enviar(api, distinto)
    assert conflicto["resultado"] == "conflicto_contenido"
    assert conflicto["oper_id"] == primero["oper_id"]
    assert _conteos(h, bd, cliente, visi)[:2] == (1, 1)  # no se creó nada nuevo


def test_lote_mixto_responde_207_con_un_resultado_por_operacion(
    api: TestClient, h: SimpleNamespace, bd: str
) -> None:
    repetida_c, repetida_v = str(uuid4()), str(uuid4())
    repetida = _visita(repetida_c, repetida_v, minutos_atras=300)
    _enviar(api, repetida)
    nueva_c, nueva_v = str(uuid4()), str(uuid4())

    resultados = _enviar(api, repetida, _visita(nueva_c, nueva_v, minutos_atras=280))
    assert [(r["cliente_id"], r["resultado"]) for r in resultados] == [
        (repetida_c, "idempotente_repetida"),
        (nueva_c, "alta_nueva"),
    ]
    assert _conteos(h, bd, repetida_c, repetida_v)[:2] == (1, 1)
    assert _conteos(h, bd, nueva_c, nueva_v)[:2] == (1, 1)
