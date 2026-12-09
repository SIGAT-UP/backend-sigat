"""HU-03 de extremo a extremo con LECTURAS REALES contra PostgreSQL (umbral de exportación 0,2).

Requiere ``SIGAT_DB_URL_PRUEBAS`` (ver ``conftest.py``). Usa una base TEMPORAL que se borra al final.

Flujo probado, sin modificar ningún módulo: lecturas oficiales leídas -> ``MotorMtd.recalcular_periodo``
(registro, PR #31) escribe ``indice_mtd`` -> ``ServicioConcepto.reemitir`` (concepto, PR #26) emite el
concepto -> el cultivo del productor muestra el MTD OFICIAL por lote (``indice_mtd.indi_valor``, 6 decimales,
el mismo valor que el motor compara con el umbral) y ``fn_escenario_mtd`` lo clasifica.

Umbral de exportación del ICA = 0,2 (decisión del Owner). Es un dato del programa de inspección
(``programa_inspeccion.prog_umbral_exportacion_mtd``), no una constante del código. El contraste lo hace el
motor: ``valor >= umbral`` -> ``igual_o_superior_umbral`` -> concepto ``no_apto`` (dominio
``d_resultado_contraste`` y RF-024: «igualaba o superaba el umbral»).

Escenario (todas las lecturas el 2026-03-06 00:00 hora del predio; periodo del 1 al 7 de marzo):
* Lote 11 (HU-03): 5 trampas, 9 especímenes -> 9 / (5 × 5) = 0,36 -> Supresión y No apto.
* Lote 12: 5 trampas, 5 especímenes -> 0,2 exacto -> No apto (igual al umbral).
* Lote 13: 5 trampas, 4 especímenes -> 0,16 -> Apto.
D = 5 aquí con las dos definiciones (la del motor y la del Owner coinciden porque cada trampa se lee una sola
vez, 5 días después del inicio). Ver bd/CAMBIOS.md (revisión 0015) sobre la diferencia general.
"""

import asyncio
from collections.abc import Iterator
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from sigat_api.compartido.tipos import Actor, Cliente, RolCodigo
from sigat_api.modules.concepto.repositorio import RepositorioConcepto
from sigat_api.modules.concepto.servicio import ServicioConcepto
from sigat_api.modules.registro.mtd import MotorMtd

pytestmark = pytest.mark.integracion

ANA = Actor(usua_id=2, rol=RolCodigo.PRODUCTOR, disp_id=None, cliente=Cliente.WEB)
TECNICO = 1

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
SELECT v.id, v.cc, v.usu, true, r.rol_id, e.esta_id
  FROM (VALUES (1, 1002::bigint, 'tecnico.prueba', 'TECNICO'),
               (2, 2001::bigint, 'ana.prueba', 'PRODUCTOR')) v(id, cc, usu, rol)
  JOIN rol r ON r.rol_codigo = v.rol
  JOIN estado_registro e ON e.esta_descripcion = 'activo';

INSERT INTO predio (pred_id, pred_nombre, muni_id, pred_area, pers_cc, pred_fecha_registro, pred_tecnico_registro_id)
  VALUES (1, 'Predio Ana', 1, 10, 2001, DATE '2026-01-01', 1);
INSERT INTO lote (lote_id, lote_codigo, lote_descripcion, lote_area, pred_id, espc_id, lote_fecha_registro,
                  lote_tecnico_registro_id)
SELECT n, 'L' || n, 'Lote ' || n, 2, 1, (SELECT espc_id FROM especie_cultivo WHERE espc_descripcion = 'Durazno'),
       DATE '2026-01-01', 1
  FROM (VALUES (11), (12), (13)) v(n);

-- Umbral de exportación del ICA: 0,2 (decisión del Owner), con la norma que lo respalda.
INSERT INTO norma (norm_id, norm_codigo, norm_titulo, norm_emisor) VALUES (1, 'ICA-UMBRAL', 'Umbral de exportación', 'ICA');
INSERT INTO programa_inspeccion (prog_id, pred_id, prog_version, prog_vigente_desde, prog_periodo_lectura_dias,
                                 prog_distancia_min_trampas_m, prog_umbral_exportacion_mtd, norm_id)
  VALUES (1, 1, 1, DATE '2026-01-01', 7, 50, 0.2, 1);
INSERT INTO vigilancia (vigi_id, vigi_descripcion) VALUES (1, 'Vigilancia de prueba');
INSERT INTO periodo_trampeo (peri_id, lote_id, vigi_id, prog_id, peri_inicio, peri_fin, peri_estado) VALUES
  (1, 11, 1, 1, DATE '2026-03-01', DATE '2026-03-07', 'abierto'),
  (2, 12, 1, 1, DATE '2026-03-01', DATE '2026-03-07', 'abierto'),
  (3, 13, 1, 1, DATE '2026-03-01', DATE '2026-03-07', 'abierto');

-- 15 trampas Jackson (número impar), 5 por lote.
INSERT INTO trampa (tram_id, tram_codigo, tipt_id, atra_id, esta_id, tram_fecha_registro, tram_tecnico_registro_id)
SELECT i, '54125-R1-' || (2 * i - 1), t.tipt_id, (SELECT min(atra_id) FROM atrayente), e.esta_id, DATE '2026-01-01', 1
  FROM generate_series(1, 15) i
  JOIN tipo_trampa t ON t.tipt_descripcion = 'Jackson'
  JOIN estado_registro e ON e.esta_descripcion = 'activo';
INSERT INTO ubicacion_trampa (ubic_id, tram_id, pred_id, lote_id, ubic_fecha, tecn_id, vigi_id, ubic_long, ubic_lat)
SELECT i, i, 1, 10 + ((i - 1) / 5) + 1, DATE '2026-01-01', 1, 1, -72.5, 7.9 FROM generate_series(1, 15) i;

INSERT INTO dispositivo (disp_id, disp_plataforma) VALUES ('00000000-0000-0000-0000-0000000000d1', 'android');
CREATE FUNCTION pg_temp.op(p_entidad text, p_registro uuid) RETURNS bigint LANGUAGE sql AS $$
  INSERT INTO sigat.operacion_sync (disp_id, oper_cliente_id, usua_id, oper_entidad, oper_accion, oper_registro_id,
                                    oper_version, oper_hash_contenido, oper_clasificacion, oper_t_captura)
  VALUES ('00000000-0000-0000-0000-0000000000d1', gen_random_uuid(), 1, p_entidad, 'crear', p_registro, 1,
          md5(random()::text) || md5(random()::text), 'alta_nueva', TIMESTAMPTZ '2026-03-06 00:40-05')
  RETURNING oper_id $$;

INSERT INTO visita (visi_id, disp_id, oper_id, usua_id, pred_id, visi_t_inicio_obs, visi_t_fin_obs, visi_t_captura)
  VALUES ('00000000-0000-0000-0000-00000000b001', '00000000-0000-0000-0000-0000000000d1',
          pg_temp.op('visita', '00000000-0000-0000-0000-00000000b001'), 1, 1,
          '2026-03-06 00:00-05', '2026-03-06 00:30-05', '2026-03-06 00:35-05');
INSERT INTO visita_lote (visi_id, lote_id, pred_id)
SELECT '00000000-0000-0000-0000-00000000b001', n, 1 FROM (VALUES (11), (12), (13)) v(n);
INSERT INTO condicion_trampa (cond_id, cond_descripcion) VALUES (1, 'Buena');

-- Una lectura oficial y leída por trampa, a las 00:00 del 2026-03-06 (5 días después del inicio).
-- Especímenes por lote: 11 -> 2+2+2+2+1 = 9; 12 -> 1×5 = 5; 13 -> 1+1+1+1+0 = 4.
INSERT INTO lectura_trampa (lect_registro_id, lect_version, visi_id, tram_id, ubic_id, lect_leida, lect_especimenes,
                            cond_id, usua_id, disp_id, oper_id, lect_t_observacion, lect_t_captura)
SELECT r.reg, 1, '00000000-0000-0000-0000-00000000b001', r.i, r.i, true, r.esp, 1, 1,
       '00000000-0000-0000-0000-0000000000d1', pg_temp.op('lectura_trampa', r.reg),
       TIMESTAMPTZ '2026-03-06 00:00-05', TIMESTAMPTZ '2026-03-06 00:01-05'
  FROM (SELECT i, md5('lectura' || i)::uuid AS reg,
               (ARRAY[2, 2, 2, 2, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0])[i] AS esp
          FROM generate_series(1, 15) i) r
 ORDER BY r.i;
"""


def _dsn(h: SimpleNamespace, nombre: str) -> str:
    return str(h.url(nombre)).replace("postgresql+asyncpg://", "postgresql://", 1)


@pytest.fixture(scope="module")
def bd(h: SimpleNamespace) -> Iterator[str]:
    nombre = h.crear_bd()
    try:
        r = h.alembic(nombre, "upgrade", "head")
        assert r.returncode == 0, r.stderr

        async def _preparar() -> None:
            con = await asyncpg.connect(_dsn(h, nombre))
            try:
                async with con.transaction():
                    await con.execute(DATOS)
            finally:
                await con.close()
            # Recalcular cada periodo con el motor real y emitir su concepto (como el reproceso).
            motor_bd = create_async_engine(h.url(nombre))
            try:
                async with motor_bd.begin() as c:
                    await c.execute(
                        text("SELECT set_config('sigat.usuario_actual', :u, true)"), {"u": str(TECNICO)}
                    )
                    concepto = ServicioConcepto(RepositorioConcepto(c), "America/Bogota")
                    for peri in (1, 2, 3):
                        indi = await MotorMtd(c).recalcular_periodo(peri, "Prueba HU-03")
                        assert indi is not None
                        await concepto.reemitir(peri, indi, "Prueba HU-03")
            finally:
                await motor_bd.dispose()

        asyncio.run(_preparar())
        yield nombre
    finally:
        h.borrar_bd(nombre)


RESULTADO = """
SELECT p.lote_id, m.indi_moscas, m.indi_trampas, m.indi_dias_exposicion, m.indi_umbral_aplicado,
       m.indi_resultado_contraste,
       m.indi_valor AS mtd,
       e.esce_descripcion AS escenario,
       (SELECT c.conc_resultado FROM sigat.v_concepto_vigente c WHERE c.peri_id = p.peri_id) AS concepto
  FROM sigat.periodo_trampeo p
  JOIN sigat.v_mtd_vigente m ON m.peri_id = p.peri_id AND m.espm_id IS NULL
  LEFT JOIN sigat.escenario_trampeo e
         ON e.esce_id = sigat.fn_escenario_mtd(m.indi_valor)
 ORDER BY p.lote_id
"""


def _resultados(h: SimpleNamespace, bd: str) -> dict[int, tuple[Any, ...]]:
    return {f[0]: f[1:] for f in h.consulta(bd, RESULTADO)}


def test_hu03_lecturas_reales_dan_036_supresion_y_no_apto(h: SimpleNamespace, bd: str) -> None:
    moscas, trampas, dias, umbral, contraste, mtd, escenario, concepto = _resultados(h, bd)[11]
    assert (moscas, trampas, dias) == (9, 5, Decimal("5.000"))  # M, T y D calculados por el motor
    assert umbral == Decimal("0.2000")  # el del programa del periodo
    assert str(mtd) == "0.360000"  # valor oficial, 6 decimales
    assert escenario == "Supresión"  # escenario fitosanitario (0,1 < MTD <= 1,0)
    assert (contraste, concepto) == ("igual_o_superior_umbral", "no_apto")  # aptitud: 0,36 >= 0,2


def test_mtd_igual_al_umbral_es_no_apto(h: SimpleNamespace, bd: str) -> None:
    _, _, _, _, contraste, mtd, escenario, concepto = _resultados(h, bd)[12]
    assert str(mtd) == "0.200000"  # igual al umbral: el motor compara este mismo valor
    assert escenario == "Supresión"
    assert (contraste, concepto) == ("igual_o_superior_umbral", "no_apto")


def test_mtd_por_debajo_del_umbral_es_apto(h: SimpleNamespace, bd: str) -> None:
    _, _, _, _, contraste, mtd, escenario, concepto = _resultados(h, bd)[13]
    assert str(mtd) == "0.160000"
    assert escenario == "Supresión"  # el umbral de exportación NO es un límite de escenario
    assert (contraste, concepto) == ("por_debajo_umbral", "apto")


def test_el_cultivo_del_productor_muestra_el_mtd_de_cada_lote(h: SimpleNamespace, bd: str) -> None:
    async def _cultivo() -> Any:
        motor_bd = create_async_engine(h.url(bd))
        try:
            async with motor_bd.begin() as c:
                await c.execute(
                    text("SELECT set_config('sigat.usuario_actual', :u, true)"), {"u": str(ANA.usua_id)}
                )
                return await ServicioConcepto(RepositorioConcepto(c), "America/Bogota").cultivo_productor(ANA)
        finally:
            await motor_bd.dispose()

    cultivo = asyncio.run(_cultivo())
    assert [(lote.lote_id, lote.mtd, lote.concepto) for lote in cultivo.lotes] == [
        (11, Decimal("0.360000"), "no_apto"),
        (12, Decimal("0.200000"), "no_apto"),
        (13, Decimal("0.160000"), "apto"),
    ]
    # El MTD que ve el productor es EXACTAMENTE el valor con el que se decidió la aptitud.
    oficiales = {f[0]: f[6] for f in h.consulta(bd, RESULTADO)}
    assert {lote.lote_id: lote.mtd for lote in cultivo.lotes} == oficiales
    assert cultivo.ultimo_mtd is None  # decisión del Owner: el MTD va por lote
    assert cultivo.lotes_revisados == 15  # 5 trampas leídas en la última visita de cada lote
