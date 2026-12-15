"""Sprint 5 — catálogos que consume el portal Productor (PW03/PW04), por la API real contra PostgreSQL.

Solo pruebas: no modifica el módulo de catálogos. Requiere ``SIGAT_DB_URL_PRUEBAS``; base TEMPORAL.

No se cargan valores en catálogos oficiales: se usan los que siembra el DDL institucional (p. ej.
``unidad_medida``). ``producto_fitosanitario`` y ``plaga_enfermedad`` siguen vacíos hasta que el ICA los cargue
(informe de consumo §12): aquí solo se comprueba que el productor puede consultarlos.
"""

import asyncio
import json
from collections.abc import Iterator
from types import SimpleNamespace
from uuid import UUID

import asyncpg
import pytest
from fastapi.testclient import TestClient

from sigat_api.compartido.tipos import Cliente, RolCodigo

pytestmark = pytest.mark.integracion

P = "/api/v1"
ANA = 2
DISP = "00000000-0000-0000-0000-0000000000d2"

DATOS = r"""
SET search_path = sigat, public;
INSERT INTO region (regi_id, regi_descripcion) VALUES (1, 'Región de prueba');
INSERT INTO departamento (depa_id, depa_descripcion, regi_id, depa_codigo) VALUES (1, 'Depto', 1, '99');
INSERT INTO municipio (muni_id, muni_descripcion, depa_id, muni_codigo) VALUES (1, 'Muni', 1, '001');
INSERT INTO centro_acopio (cent_id, cent_descripcion, depa_id) VALUES (1, 'Centro', 1);
INSERT INTO persona (pers_cc, pers_nombre, pers_apellido) VALUES
  (1001, 'Adela', 'Admin'), (1002, 'Tomás', 'Técnico'), (2001, 'Ana', 'Productora');
INSERT INTO administrador (admi_id, pers_cc, cent_id) VALUES (1, 1001, 1);
INSERT INTO tecnico (tecn_id, pers_cc, cent_id, admi_id, tecn_fecha_registro, esta_id)
  VALUES (1, 1002, 1, 1, DATE '2026-01-01', (SELECT esta_id FROM estado_registro WHERE esta_descripcion = 'activo'));
INSERT INTO productor (pers_cc, prod_fecha_registro, prod_tecnico_registro_id, muni_id)
  VALUES (2001, DATE '2026-01-01', 1, 1);
INSERT INTO usuario (usua_id, pers_cc, usua_usuario, usua_requiere_reinicio, rol_id, esta_id)
SELECT 2, 2001, 'ana.prueba', true, r.rol_id, e.esta_id FROM rol r, estado_registro e
 WHERE r.rol_codigo = 'PRODUCTOR' AND e.esta_descripcion = 'activo';
INSERT INTO dispositivo (disp_id, disp_plataforma) VALUES ('00000000-0000-0000-0000-0000000000d2', 'otro');
"""


@pytest.fixture(scope="module")
def bd(h: SimpleNamespace) -> Iterator[str]:
    nombre = h.crear_bd()
    try:
        r = h.alembic(nombre, "upgrade", "head")
        assert r.returncode == 0, r.stderr

        async def _cargar() -> None:
            con = await asyncpg.connect(
                str(h.url(nombre)).replace("postgresql+asyncpg://", "postgresql://", 1)
            )
            try:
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


def _ana() -> dict[str, str]:
    from sigat_api.config import obtener_configuracion
    from sigat_api.infra.seguridad.tokens import ServicioTokens

    jwt, _ = ServicioTokens(obtener_configuracion()).emitir_acceso(
        ANA, RolCodigo.PRODUCTOR, UUID(DISP), Cliente.WEB
    )
    return {"Authorization": f"Bearer {jwt}"}


def test_el_productor_ve_los_catalogos_que_usan_sus_formularios(api: TestClient) -> None:
    r = api.get(f"{P}/catalogos", headers=_ana())
    assert r.status_code == 200
    codigos = {c["codigo"] for c in r.json()}
    # PW03 (aplicaciones) y PW04 (cosechas): producto, unidades; fenología y especie para el cultivo.
    assert {"producto_fitosanitario", "unidad_medida", "especie_cultivo", "fenologia"} <= codigos


def test_unidades_institucionales_para_dosis_area_y_volumen(api: TestClient) -> None:
    """RN-017: las unidades de PW03a (dosis, área) y PW04a (volumen) vienen del catálogo institucional."""
    r = api.get(f"{P}/catalogos/unidad_medida", headers=_ana())
    assert r.status_code == 200
    contenido = json.dumps(r.json(), ensure_ascii=False)  # símbolo en descripción, código o atributos
    for simbolo in ("kg", "ha", "mL/L"):
        assert f'"{simbolo}"' in contenido, simbolo


def test_productos_fitosanitarios_se_consultan_aunque_esten_vacios(api: TestClient) -> None:
    r = api.get(f"{P}/catalogos/producto_fitosanitario", headers=_ana())
    assert r.status_code == 200
    assert isinstance(r.json(), list)  # vacío hasta que el ICA cargue el catálogo (no se inventan productos)


def test_el_productor_no_edita_catalogos(api: TestClient) -> None:
    r = api.put(f"{P}/catalogos/producto_fitosanitario", json={"valores": []}, headers=_ana())
    assert r.status_code == 403  # catalogos.editar: solo administrador y agrónomo


def test_catalogo_desconocido_da_404(api: TestClient) -> None:
    r = api.get(f"{P}/catalogos/no_existe", headers=_ana())
    assert r.status_code == 404


def test_sin_sesion_no_hay_catalogos(api: TestClient) -> None:
    assert api.get(f"{P}/catalogos").status_code == 401
