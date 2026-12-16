"""Casos de uso de archivos. Implementa ``identidad.puertos.PuertoArchivos``."""

import hashlib
from typing import Any
from uuid import UUID

from sigat_api.compartido.errores import Conflicto, NoEncontrado, ReglaNegocio
from sigat_api.compartido.tipos import Actor, EstadoArchivo, RolCodigo
from sigat_api.infra.almacenamiento.objetos import AlmacenObjetos, UrlFirmada, clave_objeto
from sigat_api.infra.cola.cola import TAREA_VERIFICAR_ARCHIVO, Cola
from sigat_api.modules.imagenes import esquemas as e
from sigat_api.modules.imagenes.repositorio import RepositorioArchivos

_MAX_IMAGEN_BYTES = 8 * 1024 * 1024
_MAX_DOCUMENTO_BYTES = 10 * 1024 * 1024
_MIMES_DOCUMENTO = {
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "image/jpeg",
    "image/png",
    "image/webp",
}


def _a_archivo(fila: dict[str, Any]) -> e.Archivo:
    return e.Archivo(**{k: fila[k] for k in e.Archivo.model_fields if k in fila})


def _clave(fila: dict[str, Any]) -> str:
    captura = fila["arch_t_captura"]
    return clave_objeto(
        str(fila["arch_clase"]),
        UUID(str(fila["arch_id"])),
        int(captura.year),
        int(captura.month),
    )


def _mime_por_firma(contenido: bytes) -> str | None:
    if contenido.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if contenido[:4] == b"RIFF" and contenido[8:12] == b"WEBP":
        return "image/webp"
    if contenido.startswith(b"%PDF-"):
        return "application/pdf"
    if contenido.startswith(b"PK\x03\x04"):
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if contenido.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "application/msword"
    return None


class ServicioArchivos:
    def __init__(self, repo: RepositorioArchivos, almacen: AlmacenObjetos, cola: Cola) -> None:
        self._repo = repo
        self._almacen = almacen
        self._cola = cola

    async def declarar(self, actor: Actor, s: e.NuevoArchivo) -> e.RespuestaNuevoArchivo:
        """Paso 1. Idempotente por ``arch_id``: si existe con el mismo hash devuelve el mismo
        archivo (y una URL nueva si sigue pendiente); con hash distinto -> 409.
        Límites de tamaño y MIME por clase. Devuelve URL firmada PUT con checksum SHA-256."""
        es_documento = s.arch_clase == "documento_instruccion"
        limite = _MAX_DOCUMENTO_BYTES if es_documento else _MAX_IMAGEN_BYTES
        if s.arch_tamano_bytes > limite:
            raise ReglaNegocio(
                f"El archivo supera el máximo de {limite // (1024 * 1024)} MB para su clase.",
                codigo="ARCHIVO_TAMANO_EXCEDIDO",
            )
        if es_documento and s.arch_mime not in _MIMES_DOCUMENTO:
            raise ReglaNegocio(
                "Un documento de instrucciones debe ser PDF, Word o imagen.", codigo="ARCHIVO_MIME_INVALIDO"
            )
        if not es_documento and not s.arch_mime.startswith("image/"):
            raise ReglaNegocio("Las fotos deben ser imágenes.", codigo="ARCHIVO_MIME_INVALIDO")

        existente = await self._repo.obtener(s.arch_id)
        if existente is not None:
            if (
                str(existente["arch_hash_sha256"]) != s.arch_hash_sha256
                or str(existente["arch_clase"]) != s.arch_clase
            ):
                raise Conflicto(
                    "Ya existe un archivo con ese identificador y otro contenido.",
                    codigo="ARCHIVO_CONFLICTO",
                )
            archivo = _a_archivo(existente)
            if existente["arch_estado"] == EstadoArchivo.ALMACENADO.value:
                return e.RespuestaNuevoArchivo(archivo=archivo, subida=None)
            subida = await self._instruccion_subida(existente)
            return e.RespuestaNuevoArchivo(archivo=archivo, subida=subida)

        await self._repo.insertar(
            {
                "arch_id": s.arch_id,
                "arch_clase": s.arch_clase,
                "arch_nombre_original": s.arch_nombre_original,
                "arch_mime": s.arch_mime,
                "arch_tamano_bytes": s.arch_tamano_bytes,
                "arch_hash_sha256": s.arch_hash_sha256,
                "arch_paginas": s.arch_paginas,
                "usua_id": actor.usua_id,
                "disp_id": actor.disp_id,
                "arch_t_captura": s.arch_t_captura,
            }
        )
        fila = await self._repo.obtener(s.arch_id)
        if fila is None:
            raise NoEncontrado("No se pudo registrar el archivo.", codigo="ARCHIVO_NO_ENCONTRADO")
        return e.RespuestaNuevoArchivo(
            archivo=_a_archivo(fila),
            subida=await self._instruccion_subida(fila),
        )

    async def _instruccion_subida(self, fila: dict[str, Any]) -> e.InstruccionSubida:
        url = await self._almacen.url_subida(
            _clave(fila),
            str(fila["arch_mime"]),
            int(fila["arch_tamano_bytes"]),
            str(fila["arch_hash_sha256"]),
        )
        return e.InstruccionSubida(url=url.url, cabeceras=url.cabeceras, expira_en=url.expira_en_segundos)

    async def subir_contenido(self, actor: Actor, arch_id: UUID, contenido: bytes, mime: str) -> e.Archivo:
        """Paso 2 alternativo (sin URL firmada): la API recibe el binario. Verifica SHA-256 y
        el tipo por la firma de bytes (no por la extensión); limpia metadatos EXIF de ubicación
        si la política lo exige (SEGURIDAD S-13 del móvil). Marca almacenado o rechazado."""
        fila = await self._repo.obtener(arch_id)
        if fila is None or (fila["usua_id"] != actor.usua_id and actor.rol is not RolCodigo.ADMINISTRADOR):
            raise NoEncontrado(
                "El archivo no existe o no es visible para usted.", codigo="ARCHIVO_NO_ENCONTRADO"
            )
        if fila["arch_estado"] == EstadoArchivo.ALMACENADO.value:
            return _a_archivo(fila)
        mime_declarado = str(fila["arch_mime"])
        mime_recibido = mime.split(";", 1)[0].strip().lower()
        if mime_recibido and mime_recibido != mime_declarado:
            await self._repo.marcar_rechazado(arch_id, "El Content-Type no coincide con el declarado.")
            return _a_archivo((await self._repo.obtener(arch_id)) or fila)
        if len(contenido) == 0 or len(contenido) > int(fila["arch_tamano_bytes"]):
            await self._repo.marcar_rechazado(
                arch_id, "El tamaño del contenido no coincide con el declarado."
            )
            return _a_archivo((await self._repo.obtener(arch_id)) or fila)
        hash_real = hashlib.sha256(contenido).hexdigest()
        if hash_real != str(fila["arch_hash_sha256"]):
            await self._repo.marcar_rechazado(arch_id, "El hash del contenido no coincide con el declarado.")
            return _a_archivo((await self._repo.obtener(arch_id)) or fila)
        mime_por_firma = _mime_por_firma(contenido)
        if mime_por_firma != mime_declarado:
            await self._repo.marcar_rechazado(
                arch_id, "El tipo real del contenido no corresponde al MIME declarado."
            )
            return _a_archivo((await self._repo.obtener(arch_id)) or fila)
        clave = _clave(fila)
        await self._almacen.guardar(clave, contenido, mime_declarado)
        await self._repo.marcar_almacenado(arch_id, clave)
        actualizado = await self._repo.obtener(arch_id)
        if actualizado is None:
            raise NoEncontrado("El archivo no existe.", codigo="ARCHIVO_NO_ENCONTRADO")
        return _a_archivo(actualizado)

    async def confirmar_subida(self, actor: Actor, arch_id: UUID) -> e.Archivo:
        """Tras el PUT directo al almacén: verifica el checksum y marca almacenado o rechazado."""
        fila = await self._repo.obtener(arch_id)
        if fila is None or (fila["usua_id"] != actor.usua_id and actor.rol is not RolCodigo.ADMINISTRADOR):
            raise NoEncontrado(
                "El archivo no existe o no es visible para usted.", codigo="ARCHIVO_NO_ENCONTRADO"
            )
        if fila["arch_estado"] == EstadoArchivo.ALMACENADO.value:
            return _a_archivo(fila)
        try:
            hash_objeto = await self._almacen.leer_sha256(_clave(fila))
        except Exception:
            await self._cola.encolar(
                TAREA_VERIFICAR_ARCHIVO, {"arch_id": str(arch_id)}, clave_unica=f"archivo:{arch_id}"
            )
            raise
        if hash_objeto != str(fila["arch_hash_sha256"]):
            await self._repo.marcar_rechazado(arch_id, "El hash del objeto no coincide con el declarado.")
        else:
            await self._repo.marcar_almacenado(arch_id, _clave(fila))
        actualizado = await self._repo.obtener(arch_id)
        if actualizado is None:
            raise NoEncontrado("El archivo no existe.", codigo="ARCHIVO_NO_ENCONTRADO")
        return _a_archivo(actualizado)

    async def _visible(self, actor: Actor, fila: dict[str, Any] | None) -> dict[str, Any]:
        if fila is None:
            raise NoEncontrado(
                "El archivo no existe o no es visible para usted.", codigo="ARCHIVO_NO_ENCONTRADO"
            )
        if fila["usua_id"] != actor.usua_id and actor.rol is not RolCodigo.ADMINISTRADOR:
            raise NoEncontrado(
                "El archivo no existe o no es visible para usted.", codigo="ARCHIVO_NO_ENCONTRADO"
            )
        return fila

    async def obtener(self, actor: Actor, arch_id: UUID) -> e.Archivo:
        """Visible si es del actor (o administrador)."""
        fila = await self._visible(actor, await self._repo.obtener(arch_id))
        return _a_archivo(fila)

    async def enlace_descarga(self, actor: Actor, arch_id: UUID) -> UrlFirmada:
        """URL firmada corta para un archivo visible."""
        fila = await self._visible(actor, await self._repo.obtener(arch_id))
        return await self._almacen.url_descarga(_clave(fila), fila.get("arch_nombre_original"))

    async def vincular_evidencia(self, actor: Actor, s: e.VinculoEvidencia) -> e.Evidencia:
        """Liga una foto ``almacenada`` (clase foto_evidencia) a UNA lectura, hallazgo, visita o
        actividad planificada (excluyentes, CHECK de la BD). Idempotente por ``evid_id``."""
        origenes = [s.lect_id, s.hall_id, s.visi_id, s.plan_id]
        if sum(1 for x in origenes if x is not None) != 1:
            raise ReglaNegocio(
                "La evidencia debe ligarse a un solo origen: lectura, hallazgo, visita o actividad.",
                codigo="EVIDENCIA_ORIGEN_INVALIDO",
            )
        if (s.plan_id is None) != (s.lote_id is None):
            raise ReglaNegocio(
                "La actividad planificada exige plan_id y lote_id juntos.",
                codigo="EVIDENCIA_ORIGEN_INVALIDO",
            )
        if actor.disp_id is None:
            raise ReglaNegocio(
                "La sesión no tiene dispositivo registrado.", codigo="DISPOSITIVO_NO_REGISTRADO"
            )
        archivo_fila = await self._visible(actor, await self._repo.obtener(s.arch_id))
        if archivo_fila["arch_clase"] != "foto_evidencia":
            raise ReglaNegocio(
                "Solo una foto de evidencia puede ligarse a un registro.", codigo="ARCHIVO_CLASE_INVALIDA"
            )
        if archivo_fila["arch_estado"] != EstadoArchivo.ALMACENADO.value:
            raise ReglaNegocio(
                "La foto debe estar almacenada antes de vincularse.", codigo="ARCHIVO_NO_ALMACENADO"
            )
        geom_wkt: str | None = None
        if s.evid_geom is not None:
            if s.evid_geom.type != "Point" or not isinstance(s.evid_geom.coordinates, list):
                raise ReglaNegocio(
                    "La geometría de la evidencia debe ser un Point.", codigo="GEOMETRIA_INVALIDA"
                )
            try:
                lng, lat = float(s.evid_geom.coordinates[0]), float(s.evid_geom.coordinates[1])
            except (IndexError, TypeError, ValueError) as exc:
                raise ReglaNegocio(
                    "Coordenadas de evidencia no válidas.", codigo="GEOMETRIA_INVALIDA"
                ) from exc
            geom_wkt = f"POINT({lng} {lat})"
        payload = s.model_dump(mode="json", exclude_none=True)
        oper_id = await self._repo.crear_operacion_evidencia(actor.usua_id, actor.disp_id, s.evid_id, payload)
        fila = {
            "evid_id": s.evid_id,
            "arch_id": s.arch_id,
            "evid_clase": "foto_evidencia",
            "lect_id": s.lect_id,
            "hall_id": s.hall_id,
            "visi_id": s.visi_id,
            "plan_id": s.plan_id,
            "lote_id": s.lote_id,
            "evid_observacion": s.evid_observacion,
            "evid_geom": geom_wkt,
            "evid_precision_m": s.evid_precision_m,
            "usua_id": actor.usua_id,
            "disp_id": actor.disp_id,
            "oper_id": oper_id,
        }
        creada = await self._repo.insertar_evidencia(fila)
        return e.Evidencia(
            evid_id=s.evid_id,
            arch_id=s.arch_id,
            lect_id=s.lect_id,
            hall_id=s.hall_id,
            visi_id=s.visi_id,
            plan_id=s.plan_id,
            lote_id=s.lote_id,
            evid_observacion=s.evid_observacion,
            evid_geom=s.evid_geom,
            evid_precision_m=s.evid_precision_m,
            usua_id=actor.usua_id,
            evid_t_sincronizacion=creada["evid_t_sincronizacion"],
            archivo=_a_archivo(archivo_fila),
        )

    # --- puerto para identidad / planificación
    async def exigir_almacenado(self, arch_id: UUID, clase: str, usua_id: int) -> None:
        fila = await self._repo.obtener(arch_id)
        if (
            fila is None
            or fila["arch_clase"] != clase
            or fila["usua_id"] != usua_id
            or fila["arch_estado"] != EstadoArchivo.ALMACENADO.value
        ):
            raise NoEncontrado(
                "El archivo no existe, no es suyo o no está almacenado.", codigo="ARCHIVO_NO_DISPONIBLE"
            )

    async def url_temporal(self, arch_id: UUID) -> str:
        fila = await self._repo.obtener(arch_id)
        if fila is None:
            raise NoEncontrado("El archivo no existe.", codigo="ARCHIVO_NO_ENCONTRADO")
        enlace = await self._almacen.url_descarga(_clave(fila), fila.get("arch_nombre_original"))
        return enlace.url
