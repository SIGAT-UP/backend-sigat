"""Acceso a datos de catálogos (SQL dinámico SOLO sobre tablas de ``dominio.CATALOGOS``)."""

import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from sigat_api.compartido.errores import ReglaNegocio
from sigat_api.modules.catalogo.dominio import DefinicionCatalogo

_IDENTIFICADOR = re.compile(r"^[a-z_][a-z0-9_]*$")


class RepositorioCatalogo:
    def __init__(self, con: AsyncConnection) -> None:
        self._con = con

    async def columnas(self, cat: DefinicionCatalogo) -> list[str]:
        filas = await self._con.execute(
            text(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_schema = 'sigat' AND table_name = :t ORDER BY ordinal_position"
            ),
            {"t": cat.tabla},
        )
        return [str(f[0]) for f in filas]

    async def items(self, cat: DefinicionCatalogo, incluir_inactivos: bool) -> list[dict[str, Any]]:
        """Nunca interpolar el nombre de tabla desde la petición: solo desde ``DefinicionCatalogo``."""
        filtro = ""
        if cat.columna_activo and not incluir_inactivos:
            filtro = f" WHERE {cat.columna_activo}"
        filas = await self._con.execute(
            text(f"SELECT * FROM sigat.{cat.tabla}{filtro} ORDER BY {cat.prefijo}_id")  # noqa: S608
        )
        return [dict(f) for f in filas.mappings()]

    async def total(self, cat: DefinicionCatalogo) -> int:
        return int(await self._con.scalar(text(f"SELECT count(*) FROM sigat.{cat.tabla}")) or 0)  # noqa: S608

    async def _columnas_detalle(self, cat: DefinicionCatalogo) -> list[dict[str, Any]]:
        filas = await self._con.execute(
            text(
                """
SELECT column_name, is_nullable, column_default
  FROM information_schema.columns
 WHERE table_schema = 'sigat' AND table_name = :t
 ORDER BY ordinal_position"""
            ),
            {"t": cat.tabla},
        )
        return [dict(f) for f in filas.mappings()]

    async def en_uso(self, cat: DefinicionCatalogo, item_id: int) -> bool:
        """True si alguna FK de ``sigat`` apunta a este valor del catálogo."""
        id_col = f"{cat.prefijo}_id"
        filas = await self._con.execute(
            text(
                """
SELECT ns.nspname AS esquema, cl.relname AS tabla, att.attname AS columna
  FROM pg_constraint con
  JOIN pg_class ref ON ref.oid = con.confrelid
  JOIN pg_namespace refns ON refns.oid = ref.relnamespace
  JOIN pg_class cl ON cl.oid = con.conrelid
  JOIN pg_namespace ns ON ns.oid = cl.relnamespace
  JOIN LATERAL generate_subscripts(con.conkey, 1) AS i ON true
  JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = con.conkey[s.i]
  JOIN pg_attribute refatt ON refatt.attrelid = con.confrelid AND refatt.attnum = con.confkey[s.i]
 WHERE con.contype = 'f'
   AND refns.nspname = 'sigat'
   AND ref.relname = :tabla
   AND refatt.attname = :id_col
"""
            ),
            {"tabla": cat.tabla, "id_col": id_col},
        )
        for fila in filas.mappings():
            esquema, tabla, columna = (str(fila[k]) for k in ("esquema", "tabla", "columna"))
            if not all(_IDENTIFICADOR.match(x) for x in (esquema, tabla, columna)):
                continue
            existe = await self._con.scalar(
                text(f"SELECT EXISTS (SELECT 1 FROM {esquema}.{tabla} WHERE {columna} = :id)"),  # noqa: S608
                {"id": item_id},
            )
            if existe:
                return True
        return False

    async def guardar(self, cat: DefinicionCatalogo, items: list[dict[str, Any]]) -> None:
        """Inserta valores nuevos (``id`` nulo) o actualiza los existentes (``id`` entero)."""
        detalle = await self._columnas_detalle(cat)
        columnas = {str(c["column_name"]): c for c in detalle}
        id_col = f"{cat.prefijo}_id"
        col_texto = next(
            (
                f"{cat.prefijo}_{c}"
                for c in ("descripcion", "nombre", "titulo")
                if f"{cat.prefijo}_{c}" in columnas
            ),
            f"{cat.prefijo}_descripcion",
        )
        col_codigo = f"{cat.prefijo}_codigo" if f"{cat.prefijo}_codigo" in columnas else None
        for item in items:
            valores: dict[str, Any] = {col_texto: item["descripcion"]}
            if col_codigo and item.get("codigo") is not None:
                valores[col_codigo] = item["codigo"]
            if cat.columna_activo:
                valores[cat.columna_activo] = bool(item.get("activo", True))
            for clave, valor in dict(item.get("atributos") or {}).items():
                if clave in columnas and clave not in {id_col, col_texto}:
                    valores[str(clave)] = valor

            if item.get("id") is not None:
                asignaciones = ", ".join(f"{col} = :{col}" for col in valores)
                await self._con.execute(
                    text(
                        f"UPDATE sigat.{cat.tabla} SET {asignaciones} WHERE {id_col} = :item_id"  # noqa: S608
                    ),
                    {**valores, "item_id": int(item["id"])},
                )
                continue

            if "plag_tipo" in columnas and "plag_tipo" not in valores:
                valores["plag_tipo"] = "plaga"
            if "seve_orden" in columnas and "seve_orden" not in valores:
                maximo = await self._con.scalar(
                    text(f"SELECT max(seve_orden) FROM sigat.{cat.tabla}")  # noqa: S608
                )
                valores["seve_orden"] = int(maximo or 0) + 1
            for col, info in columnas.items():
                if col in valores or col == id_col:
                    continue
                if info["is_nullable"] == "YES" or info["column_default"] is not None:
                    continue
                raise ReglaNegocio(
                    f"El catálogo {cat.titulo} requiere el campo '{col}'.",
                    codigo="CATALOGO_INCOMPLETO",
                )
            cols_sql = ", ".join(valores)
            marcas = ", ".join(f":{col}" for col in valores)
            await self._con.execute(
                text(
                    f"INSERT INTO sigat.{cat.tabla} ({cols_sql}) VALUES ({marcas})"  # noqa: S608
                ),
                valores,
            )

    async def retirar(self, cat: DefinicionCatalogo, item_id: int) -> None:
        id_col = f"{cat.prefijo}_id"
        if cat.columna_activo:
            await self._con.execute(
                text(
                    f"UPDATE sigat.{cat.tabla} SET {cat.columna_activo} = false WHERE {id_col} = :id"  # noqa: S608
                ),
                {"id": item_id},
            )
        else:
            await self._con.execute(
                text(f"DELETE FROM sigat.{cat.tabla} WHERE {id_col} = :id"),  # noqa: S608
                {"id": item_id},
            )

    async def invalidar_paquetes(self, motivo: str) -> list[int]:
        await self._con.execute(
            text(
                """
UPDATE sigat.paquete_campo
   SET paqu_invalidado_en = now(), paqu_motivo_invalidacion = :motivo
 WHERE paqu_invalidado_en IS NULL
"""
            ),
            {"motivo": motivo},
        )
        filas = await self._con.execute(text("SELECT pred_id FROM sigat.predio ORDER BY pred_id"))
        return [int(f[0]) for f in filas]

    async def departamentos(self) -> list[dict[str, Any]]:
        filas = await self._con.execute(
            text(
                "SELECT depa_id, depa_codigo, depa_descripcion FROM sigat.departamento ORDER BY depa_descripcion"
            )
        )
        return [dict(f) for f in filas.mappings()]

    async def municipios(self, depa_id: int | None) -> list[dict[str, Any]]:
        filas = await self._con.execute(
            text(
                """
SELECT m.muni_id, m.muni_codigo, m.muni_descripcion, m.depa_id, d.depa_codigo || m.muni_codigo AS divipola
  FROM sigat.municipio m JOIN sigat.departamento d ON d.depa_id = m.depa_id
 WHERE CAST(:d AS integer) IS NULL OR m.depa_id = CAST(:d AS integer)
 ORDER BY m.muni_descripcion"""
            ),
            {"d": depa_id},
        )
        return [dict(f) for f in filas.mappings()]
