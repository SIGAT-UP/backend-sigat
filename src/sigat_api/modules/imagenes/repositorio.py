"""Acceso a datos de archivos y evidencia."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


class RepositorioArchivos:
    def __init__(self, con: AsyncConnection) -> None:
        self._con = con

    async def obtener(self, arch_id: UUID) -> dict[str, Any] | None:
        fila = (
            (
                await self._con.execute(
                    text(
                        """
SELECT arch_id, arch_clase, arch_nombre_original, arch_mime, arch_tamano_bytes,
       arch_hash_sha256, arch_paginas, arch_ref_almacenamiento, arch_estado,
       arch_motivo_rechazo, usua_id, disp_id, arch_t_captura, arch_t_sincronizacion,
       arch_t_almacenado
  FROM sigat.archivo_adjunto WHERE arch_id = :id
"""
                    ),
                    {"id": arch_id},
                )
            )
            .mappings()
            .first()
        )
        return dict(fila) if fila else None

    async def insertar(self, fila: dict[str, Any]) -> None:
        """Estado inicial ``pendiente_contenido`` (fn_archivo_adjunto_valida valida MIME y tamaño)."""
        await self._con.execute(
            text(
                """
INSERT INTO sigat.archivo_adjunto (
    arch_id, arch_clase, arch_nombre_original, arch_mime, arch_tamano_bytes,
    arch_hash_sha256, arch_paginas, usua_id, disp_id, arch_t_captura
) VALUES (
    :arch_id, :arch_clase, :arch_nombre_original, :arch_mime, :arch_tamano_bytes,
    :arch_hash_sha256, :arch_paginas, :usua_id, :disp_id, :arch_t_captura
)
"""
            ),
            fila,
        )

    async def marcar_almacenado(self, arch_id: UUID, ref: str) -> None:
        await self._con.execute(
            text(
                """
UPDATE sigat.archivo_adjunto
   SET arch_ref_almacenamiento = :ref,
       arch_estado = 'almacenado',
       arch_t_almacenado = now(),
       arch_motivo_rechazo = NULL
 WHERE arch_id = :id
"""
            ),
            {"id": arch_id, "ref": ref},
        )

    async def marcar_rechazado(self, arch_id: UUID, motivo: str) -> None:
        await self._con.execute(
            text(
                """
UPDATE sigat.archivo_adjunto
   SET arch_estado = 'rechazado',
       arch_motivo_rechazo = :motivo,
       arch_ref_almacenamiento = NULL,
       arch_t_almacenado = NULL
 WHERE arch_id = :id
"""
            ),
            {"id": arch_id, "motivo": motivo},
        )

    async def crear_operacion_evidencia(
        self, usua_id: int, disp_id: UUID, evid_id: UUID, payload: dict[str, Any]
    ) -> int:
        """La BD exige una operación ``evidencia/crear`` por cada fila de evidencia (BD v9)."""
        contenido = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)
        oper_id = await self._con.scalar(
            text(
                """
INSERT INTO sigat.operacion_sync (
    disp_id, oper_cliente_id, usua_id, oper_entidad, oper_accion, oper_registro_id,
    oper_version, oper_hash_contenido, oper_clasificacion, oper_t_captura, oper_payload
) VALUES (
    :disp_id, :cliente_id, :usua_id, 'evidencia', 'crear', :registro_id,
    1, :hash, 'alta_nueva', :t_captura, CAST(:payload AS jsonb)
)
RETURNING oper_id
"""
            ),
            {
                "disp_id": disp_id,
                "cliente_id": uuid4(),
                "usua_id": usua_id,
                "registro_id": evid_id,
                "hash": hashlib.sha256(contenido.encode("utf-8")).hexdigest(),
                "t_captura": datetime.now(UTC),
                "payload": contenido,
            },
        )
        return int(oper_id)

    async def insertar_evidencia(self, fila: dict[str, Any]) -> dict[str, Any]:
        resultado = await self._con.execute(
            text(
                """
INSERT INTO sigat.evidencia (
    evid_id, arch_id, evid_clase, lect_id, hall_id, visi_id, plan_id, lote_id,
    evid_observacion, evid_geom, evid_precision_m, usua_id, disp_id, oper_id
) VALUES (
    :evid_id, :arch_id, :evid_clase, :lect_id, :hall_id, :visi_id, :plan_id, :lote_id,
    :evid_observacion,
    CASE WHEN :evid_geom IS NULL THEN NULL
         ELSE ST_SetSRID(ST_GeomFromText(:evid_geom), 4326) END,
    :evid_precision_m, :usua_id, :disp_id, :oper_id
)
RETURNING evid_t_sincronizacion
"""
            ),
            fila,
        )
        return {"evid_t_sincronizacion": resultado.scalar_one()}
