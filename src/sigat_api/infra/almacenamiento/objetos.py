"""Almacén de objetos S3 compatible (Arquitectura §3.6: los binarios no van a la BD).

La BD guarda solo ``archivo_adjunto.arch_ref_almacenamiento`` (clave del objeto).
Clave sugerida: ``{clase}/{aaaa}/{mm}/{arch_id}`` — sin nombres de personas.
"""

import asyncio
import base64
import hashlib
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

import aioboto3

from sigat_api.compartido.errores import ReglaNegocio
from sigat_api.config import Configuracion


@dataclass(frozen=True, slots=True)
class UrlFirmada:
    metodo: str
    url: str
    cabeceras: dict[str, str]
    expira_en_segundos: int


class AlmacenObjetos(Protocol):
    async def url_subida(self, clave: str, mime: str, tamano: int, sha256_hex: str) -> UrlFirmada: ...
    async def url_descarga(self, clave: str, nombre_descarga: str | None) -> UrlFirmada: ...
    async def leer_sha256(self, clave: str) -> str: ...
    async def guardar(self, clave: str, contenido: bytes, mime: str) -> None: ...


class AlmacenS3:
    """Implementación con aioboto3. Exige ``ChecksumSHA256`` en la subida firmada."""

    def __init__(self, cfg: Configuracion) -> None:
        self._cfg = cfg

    def _cliente(self) -> Any:
        sesion = aioboto3.Session()
        return sesion.client(
            "s3",
            endpoint_url=self._cfg.s3_endpoint,
            region_name=self._cfg.s3_region,
            aws_access_key_id=self._cfg.s3_acceso.get_secret_value() or None,
            aws_secret_access_key=self._cfg.s3_secreto.get_secret_value() or None,
        )

    def _exigir_configuracion(self) -> None:
        if not self._cfg.s3_endpoint and not self._cfg.s3_acceso.get_secret_value():
            raise ReglaNegocio(
                "El almacén de objetos no está configurado (SIGAT_S3_ENDPOINT / credenciales).",
                codigo="ALMACEN_NO_CONFIGURADO",
            )

    async def disponible(self) -> bool:
        if not self._cfg.s3_endpoint and not self._cfg.s3_acceso.get_secret_value():
            return False
        try:
            async with self._cliente() as cliente:
                await asyncio.wait_for(cliente.head_bucket(Bucket=self._cfg.s3_bucket), timeout=2.0)
            return True
        except Exception:
            return False

    async def url_subida(self, clave: str, mime: str, tamano: int, sha256_hex: str) -> UrlFirmada:
        self._exigir_configuracion()
        checksum = base64.b64encode(bytes.fromhex(sha256_hex)).decode("ascii")
        async with self._cliente() as cliente:
            url = await cliente.generate_presigned_url(
                "put_object",
                Params={
                    "Bucket": self._cfg.s3_bucket,
                    "Key": clave,
                    "ContentType": mime,
                    "ContentLength": tamano,
                    "ChecksumSHA256": checksum,
                },
                ExpiresIn=self._cfg.s3_url_firmada_segundos,
            )
        return UrlFirmada(
            metodo="PUT",
            url=str(url),
            cabeceras={"Content-Type": mime, "x-amz-checksum-sha256": checksum},
            expira_en_segundos=self._cfg.s3_url_firmada_segundos,
        )

    async def url_descarga(self, clave: str, nombre_descarga: str | None) -> UrlFirmada:
        self._exigir_configuracion()
        params: dict[str, Any] = {"Bucket": self._cfg.s3_bucket, "Key": clave}
        if nombre_descarga:
            params["ResponseContentDisposition"] = f'attachment; filename="{nombre_descarga}"'
        async with self._cliente() as cliente:
            url = await cliente.generate_presigned_url(
                "get_object", Params=params, ExpiresIn=self._cfg.s3_url_firmada_segundos
            )
        return UrlFirmada(
            metodo="GET",
            url=str(url),
            cabeceras={},
            expira_en_segundos=self._cfg.s3_url_firmada_segundos,
        )

    async def leer_sha256(self, clave: str) -> str:
        self._exigir_configuracion()
        async with self._cliente() as cliente:
            respuesta = await cliente.get_object(Bucket=self._cfg.s3_bucket, Key=clave)
            cuerpo = await respuesta["Body"].read()
        return hashlib.sha256(cuerpo).hexdigest()

    async def guardar(self, clave: str, contenido: bytes, mime: str) -> None:
        self._exigir_configuracion()
        async with self._cliente() as cliente:
            await cliente.put_object(
                Bucket=self._cfg.s3_bucket,
                Key=clave,
                Body=contenido,
                ContentType=mime,
            )


def clave_objeto(clase: str, arch_id: UUID, anio: int, mes: int) -> str:
    return f"{clase}/{anio:04d}/{mes:02d}/{arch_id}"
