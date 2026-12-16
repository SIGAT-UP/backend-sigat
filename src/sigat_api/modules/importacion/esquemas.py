"""Contrato HTTP de la importación masiva de usuarios (QA-14)."""

from sigat_api.compartido.esquemas import Esquema


class ImportacionUsuarios(Esquema):
    contenido: str


class ErrorImportacion(Esquema):
    fila: int
    campo: str
    mensaje: str


class ReporteImportacion(Esquema):
    total: int
    creados: int
    errores: list[ErrorImportacion]
