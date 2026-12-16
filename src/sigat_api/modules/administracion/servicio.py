"""Panel de administración: métricas y pendientes de configuración."""

from datetime import UTC, datetime

from sigat_api.modules.administracion import esquemas as e
from sigat_api.modules.administracion.repositorio import RepositorioAdministracion


class ServicioAdministracion:
    def __init__(self, repo: RepositorioAdministracion) -> None:
        self._repo = repo

    async def resumen_panel(self) -> e.ResumenPanel:
        m = await self._repo.metricas()
        predios = int(m["predios"])
        programas = int(m["programas_vigentes"])
        ahora = m["ahora"]
        if isinstance(ahora, str):
            ahora = datetime.fromisoformat(ahora)
        horizonte = ahora.astimezone(UTC).strftime("%d-%m-%Y %H:%M UTC")
        sistema = [
            e.IndicadorPanel(etiqueta="Base de datos", valor="Conectada", tono="ok"),
            e.IndicadorPanel(
                etiqueta="Programas de inspección vigentes",
                valor=f"{programas} de {predios} predios",
                tono="ok" if predios == 0 or programas >= predios else "warn",
            ),
            e.IndicadorPanel(etiqueta="Hora del servidor", valor=horizonte, tono="ok"),
        ]
        pendientes: list[e.PendientePanel] = []
        if int(m["predios_sin_programa"]) > 0:
            pendientes.append(
                e.PendientePanel(
                    titulo="Predios sin programa vigente",
                    nota=f"{m['predios_sin_programa']} predio(s) por configurar",
                    destacado=True,
                )
            )
        if int(m["programas_sin_umbral"]) > 0:
            pendientes.append(
                e.PendientePanel(
                    titulo="Umbral de exportación sin definir",
                    nota=f"{m['programas_sin_umbral']} programa(s) vigente(s) sin umbral",
                    destacado=True,
                )
            )
        if int(m["programas_sin_bpa"]) > 0:
            pendientes.append(
                e.PendientePanel(
                    titulo="Criterios BPA sin asignar",
                    nota=f"{m['programas_sin_bpa']} programa(s) vigente(s) sin criterios BPA",
                )
            )
        return e.ResumenPanel(
            usuarios_activos=int(m["usuarios_activos"]),
            roles=int(m["roles"]),
            trampas=int(m["trampas"]),
            predios=predios,
            sistema=sistema,
            pendientes=pendientes,
        )
