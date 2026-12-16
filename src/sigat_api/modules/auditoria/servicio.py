"""Casos de uso de auditoría."""

import json
from datetime import datetime
from typing import Any, Literal, cast

from sigat_api.compartido.errores import Prohibido
from sigat_api.compartido.esquemas import Pagina
from sigat_api.compartido.tipos import Actor, RolCodigo
from sigat_api.modules.auditoria import esquemas as e
from sigat_api.modules.auditoria.repositorio import RepositorioAuditoria

TAMANO_PAGINA = 50

# bita_tabla -> categoría que muestra la web
CATEGORIAS: dict[str, e.CategoriaAuditoria] = {
    "usuario": "Usuarios",
    "persona": "Usuarios",
    "usuario_predio": "Usuarios",
    "predio": "Predio",
    "lote": "Predio",
    "lote_geometria": "Predio",
    "reticula": "Predio",
    "trampa": "Trampas",
    "ubicacion_trampa": "Trampas",
    "programa_inspeccion": "Configuración",
    "paquete_campo": "Configuración",
    "lectura_trampa": "Registros",
    "visita": "Registros",
    "aplicacion_fitosanitaria": "Registros",
    "cosecha": "Registros",
    "planificacion": "Registros",
    "concepto_aptitud": "Registros",
}

_TABLAS = {
    "usuario": "Usuario",
    "persona": "Persona",
    "usuario_predio": "Asignación de predio",
    "predio": "Predio",
    "lote": "Lote",
    "lote_geometria": "Geometría del lote",
    "reticula": "Retícula",
    "trampa": "Trampa",
    "ubicacion_trampa": "Ubicación de trampa",
    "programa_inspeccion": "Programa de inspección",
    "paquete_campo": "Paquete de campo",
    "lectura_trampa": "Lectura de trampa",
    "visita": "Visita",
    "aplicacion_fitosanitaria": "Aplicación fitosanitaria",
    "cosecha": "Cosecha",
    "planificacion": "Planeación",
    "concepto_aptitud": "Concepto de aptitud",
    "bitacora_auditoria": "Bitácora",
}
_ACCIONES = {
    "INSERT": "creado",
    "UPDATE": "actualizado",
    "DELETE": "eliminado",
    "ACCESO": "consultado",
    "SYNC": "sincronizado",
}
_SENSIBLES = ("contrasena", "password", "clave", "hash", "salt", "token", "secreto", "pin")

AccionAuditoria = Literal["INSERT", "UPDATE", "DELETE", "ACCESO", "SYNC"]


def _sin_datos_sensibles(valor: Any) -> Any:
    if isinstance(valor, dict):
        return {
            k: _sin_datos_sensibles(v)
            for k, v in valor.items()
            if not any(s in str(k).lower() for s in _SENSIBLES)
        }
    if isinstance(valor, list):
        return [_sin_datos_sensibles(v) for v in valor]
    return valor


def _a_entrada(fila: dict[str, Any], con_detalle: bool) -> e.EntradaAuditoria:
    tabla = str(fila["bita_tabla"])
    accion = cast(AccionAuditoria, str(fila["bita_accion"]))
    categoria: e.CategoriaAuditoria = CATEGORIAS.get(tabla, "Sistema")
    nombre = _TABLAS.get(tabla, tabla.replace("_", " ").capitalize())
    resumen = f"{nombre} {_ACCIONES.get(accion, accion.lower())} · {fila['bita_registro']}"
    detalle: dict[str, Any] | None = None
    if con_detalle and fila.get("bita_detalle") is not None:
        crudo = fila["bita_detalle"]
        if isinstance(crudo, str):
            try:
                crudo = json.loads(crudo)
            except ValueError:
                crudo = None
        if isinstance(crudo, dict):
            limpio = _sin_datos_sensibles(crudo)
            if isinstance(limpio, dict):
                detalle = limpio
    return e.EntradaAuditoria(
        bita_id=int(fila["bita_id"]),
        bita_t_registro=fila["bita_t_registro"],
        usua_id=int(fila["usua_id"]) if fila.get("usua_id") is not None else None,
        usuario=fila.get("usuario"),
        bita_tabla=tabla,
        bita_registro=str(fila["bita_registro"]),
        bita_accion=accion,
        categoria=categoria,
        resumen=resumen,
        detalle=detalle,
    )


class ServicioAuditoria:
    def __init__(self, repo: RepositorioAuditoria) -> None:
        self._repo = repo

    async def listar(
        self,
        actor: Actor,
        desde: datetime | None,
        hasta: datetime | None,
        categoria: e.CategoriaAuditoria | None,
        usua_id: int | None,
        con_detalle: bool,
        cursor: str | None,
    ) -> Pagina[e.EntradaAuditoria]:
        """Solo ADMINISTRADOR. Ver el detalle de una fila con datos personales registra ACCESO."""
        if actor.rol is not RolCodigo.ADMINISTRADOR:
            raise Prohibido("El rol no permite consultar la auditoría.", codigo="ROL_SIN_PERMISO")
        tablas: list[str] | None = None
        excluir: list[str] | None = None
        if categoria is not None:
            tablas = [tabla for tabla, cat in CATEGORIAS.items() if cat == categoria]
            if not tablas:
                excluir = list(CATEGORIAS)
        filas = await self._repo.listar(
            desde,
            hasta,
            tablas,
            usua_id,
            cursor,
            TAMANO_PAGINA + 1,
            incluir_detalle=con_detalle,
            excluir_tablas=excluir,
        )
        items = [_a_entrada(f, con_detalle) for f in filas[:TAMANO_PAGINA]]
        siguiente = str(items[-1].bita_id) if len(filas) > TAMANO_PAGINA and items else None
        if con_detalle and items:
            await self._repo.registrar_acceso(
                actor.usua_id,
                "bitacora_auditoria",
                str(items[0].bita_id),
                {"entrada": items[0].bita_id, "filas": len(items)},
            )
        return Pagina[e.EntradaAuditoria](items=items, siguiente=siguiente)

    async def recientes(self, actor: Actor, limite: int) -> list[e.EntradaAuditoria]:
        if actor.rol is not RolCodigo.ADMINISTRADOR:
            raise Prohibido("El rol no permite consultar la auditoría.", codigo="ROL_SIN_PERMISO")
        filas = await self._repo.listar(None, None, None, None, None, limite)
        return [_a_entrada(f, False) for f in filas]
