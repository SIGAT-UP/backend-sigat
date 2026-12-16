"""Importación masiva de usuarios desde CSV con reporte de errores por fila."""

import csv
import io
import unicodedata

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from sigat_api.compartido.errores import Conflicto, ErrorDominio, ReglaNegocio
from sigat_api.compartido.tipos import Actor, RolCodigo
from sigat_api.modules.identidad import esquemas as ie
from sigat_api.modules.identidad.servicio import ServicioUsuarios
from sigat_api.modules.importacion import esquemas as e

_CAMPOS = {
    "pers_cc": "cedula",
    "contrasena_temporal": "contrasena",  # pragma: allowlist secret
    "cent_id": "centro_id",
    "muni_id": "municipio_id",
    "tecn_codigo": "tecnico_codigo",
}
_ROLES = {
    "ADMINISTRADOR": RolCodigo.ADMINISTRADOR,
    "ADMIN": RolCodigo.ADMINISTRADOR,
    "AGRONOMO": RolCodigo.AGRONOMO_SUPERVISOR,
    "AGRONOMO SUPERVISOR": RolCodigo.AGRONOMO_SUPERVISOR,
    "AGRONOMO_SUPERVISOR": RolCodigo.AGRONOMO_SUPERVISOR,
    "TECNICO": RolCodigo.TECNICO,
    "PRODUCTOR": RolCodigo.PRODUCTOR,
}


def _normalizar(texto: str) -> str:
    sin_acentos = "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))
    return " ".join(sin_acentos.strip().upper().split())


def _sin_prefijo(mensaje: str) -> str:
    for prefijo in ("Value error, ", "Assertion failed, "):
        if mensaje.startswith(prefijo):
            return mensaje[len(prefijo) :]
    return mensaje


class ServicioImportacion:
    def __init__(self, con: AsyncConnection, usuarios: ServicioUsuarios) -> None:
        self._con = con
        self._usuarios = usuarios

    async def importar_usuarios(self, actor: Actor, contenido: str) -> e.ReporteImportacion:
        texto = contenido.lstrip("\ufeff")
        filas = list(csv.reader(io.StringIO(texto)))
        if not filas:
            return e.ReporteImportacion(
                total=0,
                creados=0,
                errores=[e.ErrorImportacion(fila=1, campo="contenido", mensaje="El archivo está vacío.")],
            )
        cabecera = [c.strip().lower() for c in filas[0]]
        errores: list[e.ErrorImportacion] = []
        total = 0
        creados = 0
        for numero, valores in enumerate(filas[1:], start=2):
            if not any(v.strip() for v in valores):
                continue
            total += 1
            datos = {
                cabecera[i]: (valores[i].strip() if i < len(valores) else "") for i in range(len(cabecera))
            }
            try:
                nuevo = self._a_nuevo_usuario(datos)
            except _ErrorFila as exc:
                errores.append(e.ErrorImportacion(fila=numero, campo=exc.campo, mensaje=exc.mensaje))
                continue
            except ValidationError as exc:
                for detalle in exc.errors():
                    ruta = ".".join(str(x) for x in detalle["loc"])
                    campo = _CAMPOS.get(ruta.rsplit(".", 1)[-1], ruta.rsplit(".", 1)[-1] or "fila")
                    errores.append(
                        e.ErrorImportacion(
                            fila=numero,
                            campo=campo,
                            mensaje=_sin_prefijo(str(detalle["msg"])),
                        )
                    )
                continue
            try:
                async with self._con.begin_nested():
                    await self._usuarios.crear(actor, nuevo)
                creados += 1
            except Conflicto as exc:
                errores.append(
                    e.ErrorImportacion(fila=numero, campo=_campo_conflicto(exc.codigo), mensaje=exc.detalle)
                )
            except ReglaNegocio as exc:
                errores.append(e.ErrorImportacion(fila=numero, campo="fila", mensaje=exc.detalle))
            except IntegrityError as exc:
                errores.append(
                    e.ErrorImportacion(
                        fila=numero,
                        campo="fila",
                        mensaje=f"La fila incumple una restricción de la base de datos: {exc.orig}",
                    )
                )
            except ErrorDominio as exc:
                errores.append(e.ErrorImportacion(fila=numero, campo="fila", mensaje=exc.detalle))
        return e.ReporteImportacion(total=total, creados=creados, errores=errores)

    @staticmethod
    def _a_nuevo_usuario(datos: dict[str, str]) -> ie.NuevoUsuario:
        rol_texto = _normalizar(datos.get("rol", ""))
        rol = _ROLES.get(rol_texto)
        if rol is None:
            raise _ErrorFila("rol", "Rol no válido: use ADMINISTRADOR, AGRONOMO, TECNICO o PRODUCTOR.")
        if not datos.get("usuario"):
            raise _ErrorFila("usuario", "El usuario es obligatorio.")
        if not datos.get("nombre"):
            raise _ErrorFila("nombre", "El nombre es obligatorio.")
        if not datos.get("apellido"):
            raise _ErrorFila("apellido", "El apellido es obligatorio.")
        cedula = datos.get("cedula", "").replace(".", "").replace(" ", "")
        if not cedula.isdigit():
            raise _ErrorFila("cedula", "La cédula debe contener solo dígitos.")
        cent_id = _entero(datos.get("centro_id", ""), "centro_id")
        muni_id = _entero(datos.get("municipio_id", ""), "municipio_id")
        return ie.NuevoUsuario(
            pers_cc=int(cedula),
            nombre=datos["nombre"],
            apellido=datos["apellido"],
            correo=datos.get("correo") or None,
            telefono=datos.get("telefono") or None,
            direccion=datos.get("direccion") or None,
            usuario=datos["usuario"],
            rol=rol,
            contrasena_temporal=datos.get("contrasena") or None,
            datos_rol=ie.DatosRolEntrada(
                cent_id=cent_id,
                tecn_codigo=datos.get("tecnico_codigo") or None,
                muni_id=muni_id,
            ),
        )


class _ErrorFila(Exception):
    def __init__(self, campo: str, mensaje: str) -> None:
        super().__init__(mensaje)
        self.campo = campo
        self.mensaje = mensaje


def _entero(valor: str, campo: str) -> int | None:
    if not valor:
        return None
    if not valor.isdigit():
        raise _ErrorFila(campo, f"El campo {campo} debe ser un número entero.")
    return int(valor)


def _campo_conflicto(codigo: str) -> str:
    if codigo == "USUARIO_DUPLICADO":
        return "usuario"
    if codigo == "CORREO_DUPLICADO":
        return "correo"
    if codigo == "CEDULA_DUPLICADA":
        return "cedula"
    return "fila"
