"""Importación masiva de usuarios (QA-14): CSV válido, reporte de errores por fila."""

from typing import Any

import pytest

from sigat_api.compartido.errores import Conflicto
from sigat_api.compartido.tipos import Actor, Cliente, RolCodigo
from sigat_api.modules.importacion.servicio import ServicioImportacion

ACTOR = Actor(usua_id=1, rol=RolCodigo.ADMINISTRADOR, disp_id=None, cliente=Cliente.WEB)
CABECERA = (
    "usuario,nombre,apellido,correo,rol,cedula,centro_id,municipio_id,"
    "telefono,direccion,contrasena,tecnico_codigo"
)


class _Nested:
    async def __aenter__(self) -> "_Nested":
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False


class ConFalsa:
    def begin_nested(self) -> _Nested:
        return _Nested()


class UsuariosFalso:
    def __init__(self) -> None:
        self.creados: list[Any] = []

    async def crear(self, actor: Actor, s: Any) -> None:
        if s.usuario == "duplicado":
            raise Conflicto("El usuario ya existe.", codigo="USUARIO_DUPLICADO")
        self.creados.append(s)


@pytest.mark.regla
async def test_importacion_01() -> None:
    """crea las filas válidas y reporta errores con fila y campo."""
    csv = "\n".join(
        [
            CABECERA,
            ",".join(
                [
                    "ana",
                    "Ana",
                    "Gómez",
                    "ana@example.com",
                    "AGRONOMO",
                    "1000000001",
                    "",
                    "",
                    "",
                    "",
                    "ClaveSegura123",
                    "",
                ]
            ),
            ",".join(
                [
                    "luis",
                    "Luis",
                    "Pérez",
                    "correo-invalido",
                    "PRODUCTOR",
                    "1000000002",
                    "",
                    "50001",
                    "",
                    "",
                    "ClaveSegura123",
                    "",
                ]
            ),
            ",".join(
                [
                    "duplicado",
                    "Duplicado",
                    "User",
                    "dup@example.com",
                    "AGRONOMO",
                    "1000000003",
                    "",
                    "",
                    "",
                    "",
                    "ClaveSegura123",
                    "",
                ]
            ),
            ",".join(
                [
                    "sincedula",
                    "Sin",
                    "Cedula",
                    "sin@example.com",
                    "AGRONOMO",
                    "abc",
                    "",
                    "",
                    "",
                    "",
                    "ClaveSegura123",
                    "",
                ]
            ),
        ]
    )
    usuarios = UsuariosFalso()
    reporte = await ServicioImportacion(ConFalsa(), usuarios).importar_usuarios(  # type: ignore[arg-type]
        ACTOR, csv
    )
    assert reporte.total == 4
    assert reporte.creados == 1
    assert len(usuarios.creados) == 1
    assert usuarios.creados[0].usuario == "ana"
    assert {(e.fila, e.campo) for e in reporte.errores} == {
        (3, "correo"),
        (4, "usuario"),
        (5, "cedula"),
    }


@pytest.mark.regla
async def test_importacion_02() -> None:
    """un CSV vacío devuelve un error explícito, no una excepción."""
    reporte = await ServicioImportacion(ConFalsa(), UsuariosFalso()).importar_usuarios(  # type: ignore[arg-type]
        ACTOR, ""
    )
    assert reporte.total == 0
    assert reporte.creados == 0
    assert reporte.errores[0].campo == "contenido"
