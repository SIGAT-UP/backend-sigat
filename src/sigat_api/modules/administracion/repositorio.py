"""Consultas de solo lectura para el panel del administrador."""

from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


class RepositorioAdministracion:
    def __init__(self, con: AsyncConnection) -> None:
        self._con = con

    async def metricas(self) -> dict[str, Any]:
        fila = (
            (
                await self._con.execute(
                    text(
                        """
SELECT
  (SELECT count(*) FROM sigat.v_usuario_admin WHERE activo)::int AS usuarios_activos,
  (SELECT count(*) FROM sigat.rol)::int AS roles,
  (SELECT count(*) FROM sigat.trampa)::int AS trampas,
  (SELECT count(*) FROM sigat.predio)::int AS predios,
  (SELECT count(*) FROM sigat.programa_inspeccion pi
    WHERE pi.prog_vigente_desde <= CURRENT_DATE
      AND (pi.prog_vigente_hasta IS NULL OR pi.prog_vigente_hasta > CURRENT_DATE))::int AS programas_vigentes,
  (SELECT count(*) FROM sigat.programa_inspeccion pi
    WHERE pi.prog_vigente_desde <= CURRENT_DATE
      AND (pi.prog_vigente_hasta IS NULL OR pi.prog_vigente_hasta > CURRENT_DATE)
      AND pi.prog_umbral_exportacion_mtd IS NULL)::int AS programas_sin_umbral,
  (SELECT count(*) FROM sigat.programa_inspeccion pi
    WHERE pi.prog_vigente_desde <= CURRENT_DATE
      AND (pi.prog_vigente_hasta IS NULL OR pi.prog_vigente_hasta > CURRENT_DATE)
      AND NOT EXISTS (SELECT 1 FROM sigat.programa_criterio_bpa pc WHERE pc.prog_id = pi.prog_id))::int
      AS programas_sin_bpa,
  (SELECT count(*) FROM sigat.predio p
    WHERE NOT EXISTS (SELECT 1 FROM sigat.programa_inspeccion pi
                       WHERE pi.pred_id = p.pred_id
                         AND pi.prog_vigente_desde <= CURRENT_DATE
                         AND (pi.prog_vigente_hasta IS NULL OR pi.prog_vigente_hasta > CURRENT_DATE)))::int
      AS predios_sin_programa,
  now() AS ahora
"""
                    )
                )
            )
            .mappings()
            .one()
        )
        return dict(fila)

    async def ahora(self) -> datetime:
        valor = await self._con.scalar(text("SELECT now()"))
        if isinstance(valor, datetime):
            return valor
        raise RuntimeError("La base de datos no devolvió la hora del servidor.")
