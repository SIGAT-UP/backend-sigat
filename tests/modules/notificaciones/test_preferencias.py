"""Preferencias de notificación (QA-10): lectura, guardado y validación de categorías."""

from typing import Any

import pytest

from sigat_api.compartido.tipos import Actor, CategoriaNotificacion, Cliente, RolCodigo
from sigat_api.modules.notificaciones import esquemas as e
from sigat_api.modules.notificaciones.servicio import ServicioNotificaciones

ACTOR = Actor(usua_id=1, rol=RolCodigo.TECNICO, disp_id=None, cliente=Cliente.MOVIL)


class RepoFalso:
    def __init__(self) -> None:
        self.datos: dict[str, Any] = {
            "activas": True,
            "categorias": {"asignacion": True, "sincronizacion": False},
        }
        self.guardado: tuple[int, bool, dict[str, bool]] | None = None

    async def preferencias(self, usua_id: int) -> dict[str, Any]:
        return dict(self.datos)

    async def guardar_preferencias(self, usua_id: int, activas: bool, categorias: dict[str, bool]) -> None:
        self.guardado = (usua_id, activas, dict(categorias))
        self.datos = {"activas": activas, "categorias": dict(categorias)}


@pytest.mark.regla
async def test_notificaciones_preferencias_01() -> None:
    repo = RepoFalso()
    svc = ServicioNotificaciones(repo)  # type: ignore[arg-type]
    prefs = await svc.preferencias(ACTOR)
    assert prefs.activas is True
    assert prefs.categorias[CategoriaNotificacion.ASIGNACION] is True
    assert prefs.categorias[CategoriaNotificacion.SINCRONIZACION] is False

    guardadas = await svc.guardar_preferencias(
        ACTOR,
        e.PreferenciasNotificacion(
            activas=False,
            categorias={
                CategoriaNotificacion.ASIGNACION: False,
                CategoriaNotificacion.SINCRONIZACION: True,
            },
        ),
    )
    assert repo.guardado == (
        1,
        False,
        {"asignacion": False, "sincronizacion": True},
    )
    assert guardadas.activas is False
    assert guardadas.categorias[CategoriaNotificacion.SINCRONIZACION] is True
