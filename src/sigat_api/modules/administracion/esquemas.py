"""Datos compuestos del panel de administración."""

from typing import Literal

from sigat_api.compartido.esquemas import Esquema


class IndicadorPanel(Esquema):
    etiqueta: str
    valor: str
    tono: Literal["ok", "warn"]


class PendientePanel(Esquema):
    titulo: str
    nota: str
    destacado: bool = False


class ResumenPanel(Esquema):
    usuarios_activos: int
    roles: int
    trampas: int
    predios: int
    sistema: list[IndicadorPanel]
    pendientes: list[PendientePanel]
