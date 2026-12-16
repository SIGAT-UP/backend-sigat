"""Acceso a datos de notificaciones. Siempre filtrado por el usuario dueño del aviso."""

from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

_COLUMNAS = """
SELECT n.noti_id, n.cate_codigo, n.noti_titulo, n.noti_cuerpo, n.noti_creada_en, n.noti_leida_en,
       n.noti_destino_ruta, n.noti_destino_argumento
  FROM sigat.v_notificacion_app n
"""


class RepositorioNotificaciones:
    def __init__(self, con: AsyncConnection) -> None:
        self._con = con

    async def listar(
        self, usua_id: int, despues_de: tuple[datetime, int] | None, limite: int
    ) -> list[dict[str, Any]]:
        """Bandeja: solo no leídas, de la más reciente a la más antigua. ``despues_de`` es la clave
        (creada_en, noti_id) de la última fila entregada; un aviso leído entre páginas no las desplaza."""
        creada, noti = despues_de or (None, None)
        filas = await self._con.execute(
            text(
                _COLUMNAS
                + """
 WHERE n.usua_id = :u
   AND n.no_leida
   AND (CAST(:c_t AS timestamptz) IS NULL
        OR (n.noti_creada_en, n.noti_id) < (CAST(:c_t AS timestamptz), CAST(:c_id AS bigint)))
 ORDER BY n.noti_creada_en DESC, n.noti_id DESC
 LIMIT :lim"""
            ),
            {"u": usua_id, "c_t": creada, "c_id": noti, "lim": limite},
        )
        return [dict(f) for f in filas.mappings()]

    async def conteo_no_leidas(self, usua_id: int) -> int:
        valor = await self._con.scalar(
            text("SELECT count(*) FROM sigat.notificacion WHERE usua_id = :u AND noti_leida_en IS NULL"),
            {"u": usua_id},
        )
        return int(valor or 0)

    async def marcar_leida(self, usua_id: int, noti_id: int, momento: datetime) -> bool:
        """Devuelve False si el aviso no existe o es de otro usuario. Leer dos veces no es error."""
        existe = await self._con.scalar(
            text("SELECT noti_leida_en IS NULL FROM sigat.notificacion WHERE noti_id = :n AND usua_id = :u"),
            {"n": noti_id, "u": usua_id},
        )
        if existe is None:
            return False
        if existe:
            await self._con.execute(
                text("UPDATE sigat.notificacion SET noti_leida_en = :t WHERE noti_id = :n AND usua_id = :u"),
                {"t": momento, "n": noti_id, "u": usua_id},
            )
        return True

    async def marcar_todas(self, usua_id: int, momento: datetime) -> int:
        resultado = await self._con.execute(
            text(
                "UPDATE sigat.notificacion SET noti_leida_en = :t WHERE usua_id = :u AND noti_leida_en IS NULL"
            ),
            {"t": momento, "u": usua_id},
        )
        return int(resultado.rowcount or 0)

    async def crear(
        self,
        usua_id: int,
        categoria: str,
        titulo: str,
        cuerpo: str,
        evento_clave: str,
        ruta: str | None,
        argumento: str | None,
    ) -> bool:
        """Idempotente por (usua_id, noti_evento_clave). No crea el aviso si la persona apagó
        esa categoría en sus preferencias. Devuelve True si lo creó."""
        creada = await self._con.scalar(
            text(
                """
INSERT INTO sigat.notificacion
       (usua_id, cate_id, noti_titulo, noti_cuerpo, noti_evento_clave, noti_destino_ruta, noti_destino_argumento)
SELECT :u, c.cate_id, :t, :c, :k, :r, :a
  FROM sigat.categoria_notificacion c
 WHERE c.cate_codigo = :cat
   AND COALESCE((SELECT pf.perf_notificaciones_activas FROM sigat.perfil_usuario pf
                  WHERE pf.usua_id = :u), true)
   AND NOT EXISTS (SELECT 1 FROM sigat.preferencia_notificacion p
                    WHERE p.usua_id = :u AND p.cate_id = c.cate_id AND NOT p.pref_habilitada)
ON CONFLICT (usua_id, noti_evento_clave) DO NOTHING
RETURNING noti_id"""
            ),
            {
                "u": usua_id,
                "t": titulo,
                "c": cuerpo,
                "k": evento_clave,
                "r": ruta,
                "a": argumento,
                "cat": categoria,
            },
        )
        return creada is not None

    async def preferencias(self, usua_id: int) -> dict[str, Any]:
        activas = await self._con.scalar(
            text("SELECT perf_notificaciones_activas FROM sigat.perfil_usuario WHERE usua_id = :u"),
            {"u": usua_id},
        )
        filas = await self._con.execute(
            text(
                """
SELECT c.cate_codigo, COALESCE(p.pref_habilitada, true) AS habilitada
  FROM sigat.categoria_notificacion c
  LEFT JOIN sigat.preferencia_notificacion p
    ON p.cate_id = c.cate_id AND p.usua_id = :u
 ORDER BY c.cate_id
"""
            ),
            {"u": usua_id},
        )
        return {
            "activas": bool(activas) if activas is not None else True,
            "categorias": {str(f["cate_codigo"]): bool(f["habilitada"]) for f in filas.mappings()},
        }

    async def guardar_preferencias(self, usua_id: int, activas: bool, categorias: dict[str, bool]) -> None:
        await self._con.execute(
            text(
                """
INSERT INTO sigat.perfil_usuario (usua_id, perf_notificaciones_activas)
VALUES (:u, :a)
ON CONFLICT (usua_id) DO UPDATE
SET perf_notificaciones_activas = EXCLUDED.perf_notificaciones_activas,
    perf_actualizado_en = now()
"""
            ),
            {"u": usua_id, "a": activas},
        )
        for codigo, habilitada in categorias.items():
            await self._con.execute(
                text(
                    """
INSERT INTO sigat.preferencia_notificacion (usua_id, cate_id, pref_habilitada)
SELECT :u, c.cate_id, :h
  FROM sigat.categoria_notificacion c
 WHERE c.cate_codigo = :cat
ON CONFLICT (usua_id, cate_id) DO UPDATE
SET pref_habilitada = EXCLUDED.pref_habilitada
"""
                ),
                {"u": usua_id, "h": habilitada, "cat": codigo},
            )
