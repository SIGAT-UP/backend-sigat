"""Rutas de importación masiva (QA-14)."""

from typing import Annotated

from fastapi import APIRouter, Depends

from sigat_api.api.dependencias import requiere
from sigat_api.api.fabricas import servicio_importacion
from sigat_api.api.v1.comunes import ERRORES
from sigat_api.compartido.tipos import Actor
from sigat_api.modules.importacion import esquemas as e
from sigat_api.modules.importacion.servicio import ServicioImportacion

router = APIRouter(tags=["Importación"], responses=ERRORES)


@router.post(
    "/importaciones/usuarios",
    response_model=e.ReporteImportacion,
    summary="Importar usuarios desde CSV con reporte de errores",
)
async def importar_usuarios(
    s: e.ImportacionUsuarios,
    actor: Annotated[Actor, Depends(requiere("usuarios.administrar"))],
    svc: Annotated[ServicioImportacion, Depends(servicio_importacion)],
) -> e.ReporteImportacion:
    return await svc.importar_usuarios(actor, s.contenido)
