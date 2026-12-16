"""Panel del administrador (QA-01): métricas y pendientes derivados de datos reales."""

from datetime import UTC, datetime
from typing import Any

import pytest

from sigat_api.modules.administracion.servicio import ServicioAdministracion


class RepoFalso:
    def __init__(self, metricas: dict[str, Any]) -> None:
        self._metricas = metricas

    async def metricas(self) -> dict[str, Any]:
        return dict(self._metricas)


@pytest.mark.regla
async def test_panel_admin_01() -> None:
    repo = RepoFalso(
        {
            "usuarios_activos": 8,
            "roles": 4,
            "trampas": 12,
            "predios": 2,
            "programas_vigentes": 1,
            "programas_sin_umbral": 1,
            "programas_sin_bpa": 1,
            "predios_sin_programa": 1,
            "ahora": datetime(2026, 12, 16, 15, 30, tzinfo=UTC),
        }
    )
    panel = await ServicioAdministracion(repo).resumen_panel()  # type: ignore[arg-type]
    assert panel.usuarios_activos == 8
    assert panel.roles == 4
    assert panel.trampas == 12
    assert panel.predios == 2
    assert next(i.etiqueta for i in panel.sistema) == "Base de datos"
    assert any(i.tono == "warn" for i in panel.sistema)
    assert [p.titulo for p in panel.pendientes] == [
        "Predios sin programa vigente",
        "Umbral de exportación sin definir",
        "Criterios BPA sin asignar",
    ]


@pytest.mark.regla
async def test_panel_admin_02() -> None:
    repo = RepoFalso(
        {
            "usuarios_activos": 0,
            "roles": 4,
            "trampas": 0,
            "predios": 0,
            "programas_vigentes": 0,
            "programas_sin_umbral": 0,
            "programas_sin_bpa": 0,
            "predios_sin_programa": 0,
            "ahora": datetime(2026, 12, 16, 15, 30, tzinfo=UTC),
        }
    )
    panel = await ServicioAdministracion(repo).resumen_panel()  # type: ignore[arg-type]
    assert all(i.tono == "ok" for i in panel.sistema)
    assert panel.pendientes == []
