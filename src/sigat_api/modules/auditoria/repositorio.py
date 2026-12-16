"""Consulta de bitácora."""

import json
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

_SELECT = """
SELECT b.bita_id, b.bita_t_registro, b.usua_id, u.usua_usuario AS usuario,
       b.bita_tabla, b.bita_registro, b.bita_accion,
       {detalle} AS bita_detalle
  FROM sigat.bitacora_auditoria b
  LEFT JOIN sigat.usuario u ON u.usua_id = b.usua_id
"""


class RepositorioAuditoria:
    def __init__(self, con: AsyncConnection) -> None:
        self._con = con

    async def listar(
        self,
        desde: datetime | None,
        hasta: datetime | None,
        tablas: list[str] | None,
        usua_id: int | None,
        cursor: str | None,
        limite: int = 51,
        incluir_detalle: bool = False,
        excluir_tablas: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        condiciones: list[str] = []
        parametros: dict[str, Any] = {"lim": limite}
        if desde is not None:
            condiciones.append("b.bita_t_registro >= :desde")
            parametros["desde"] = desde
        if hasta is not None:
            condiciones.append("b.bita_t_registro <= :hasta")
            parametros["hasta"] = hasta
        if tablas:
            marcas = []
            for indice, tabla in enumerate(tablas):
                nombre = f"tabla_{indice}"
                marcas.append(f":{nombre}")
                parametros[nombre] = tabla
            condiciones.append(f"b.bita_tabla IN ({', '.join(marcas)})")
        if excluir_tablas:
            marcas = []
            for indice, tabla in enumerate(excluir_tablas):
                nombre = f"excluir_{indice}"
                marcas.append(f":{nombre}")
                parametros[nombre] = tabla
            condiciones.append(f"b.bita_tabla NOT IN ({', '.join(marcas)})")
        if usua_id is not None:
            condiciones.append("b.usua_id = :usua")
            parametros["usua"] = usua_id
        if cursor and cursor.isdigit():
            condiciones.append("b.bita_id < :cursor")
            parametros["cursor"] = int(cursor)

        where = f" WHERE {' AND '.join(condiciones)}" if condiciones else ""
        detalle = "b.bita_detalle" if incluir_detalle else "NULL::jsonb"
        filas = await self._con.execute(
            text(_SELECT.format(detalle=detalle) + where + " ORDER BY b.bita_id DESC LIMIT :lim"),
            parametros,
        )
        return [dict(f) for f in filas.mappings()]

    async def registrar_acceso(
        self, usua_id: int, tabla: str, registro: str, detalle: dict[str, Any]
    ) -> None:
        await self._con.execute(
            text(
                """
INSERT INTO sigat.bitacora_auditoria
       (bita_tabla, bita_registro, bita_accion, usua_id, bita_detalle)
VALUES (:tabla, :registro, 'ACCESO', :u, CAST(:detalle AS jsonb))
"""
            ),
            {
                "tabla": tabla,
                "registro": registro,
                "u": usua_id,
                "detalle": json.dumps(detalle, default=str, ensure_ascii=False),
            },
        )
