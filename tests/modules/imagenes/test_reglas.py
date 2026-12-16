"""Reglas del módulo imagenes (RNF-017): hash, MIME por firma y propiedad del archivo."""

import hashlib
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest

from sigat_api.compartido.errores import NoEncontrado
from sigat_api.compartido.tipos import Actor, Cliente, RolCodigo
from sigat_api.infra.almacenamiento.objetos import UrlFirmada
from sigat_api.modules.imagenes.servicio import ServicioArchivos

ARCH_ID = UUID("0190f0d0-0000-7000-8000-0000000000b2")
ACTOR = Actor(usua_id=1, rol=RolCodigo.TECNICO, disp_id=None, cliente=Cliente.MOVIL)


def _fila(contenido: bytes, mime: str = "image/jpeg") -> dict[str, Any]:
    return {
        "arch_id": ARCH_ID,
        "arch_clase": "foto_evidencia",
        "arch_nombre_original": "foto.jpg",
        "arch_mime": mime,
        "arch_tamano_bytes": len(contenido),
        "arch_hash_sha256": hashlib.sha256(contenido).hexdigest(),
        "arch_paginas": None,
        "arch_ref_almacenamiento": None,
        "arch_estado": "pendiente_contenido",
        "arch_motivo_rechazo": None,
        "usua_id": 1,
        "disp_id": None,
        "arch_t_captura": datetime(2026, 12, 16, 10, 0, tzinfo=UTC),
        "arch_t_sincronizacion": datetime(2026, 12, 16, 10, 0, tzinfo=UTC),
        "arch_t_almacenado": None,
    }


class RepoFalso:
    def __init__(self, fila: dict[str, Any]) -> None:
        self.fila = fila
        self.rechazos: list[tuple[UUID, str]] = []
        self.almacenados: list[tuple[UUID, str]] = []

    async def obtener(self, arch_id: UUID) -> dict[str, Any] | None:
        return dict(self.fila) if arch_id == self.fila["arch_id"] else None

    async def marcar_rechazado(self, arch_id: UUID, motivo: str) -> None:
        self.rechazos.append((arch_id, motivo))
        self.fila.update(arch_estado="rechazado", arch_motivo_rechazo=motivo)

    async def marcar_almacenado(self, arch_id: UUID, ref: str) -> None:
        self.almacenados.append((arch_id, ref))
        self.fila.update(arch_estado="almacenado", arch_ref_almacenamiento=ref)


class AlmacenFalso:
    def __init__(self) -> None:
        self.guardados: list[tuple[str, bytes, str]] = []

    async def url_subida(self, clave: str, mime: str, tamano: int, sha256_hex: str) -> UrlFirmada:
        return UrlFirmada("PUT", "https://ejemplo/upload", {"Content-Type": mime}, 60)

    async def url_descarga(self, clave: str, nombre_descarga: str | None) -> UrlFirmada:
        return UrlFirmada("GET", "https://ejemplo/download", {}, 60)

    async def leer_sha256(self, clave: str) -> str:
        return ""

    async def guardar(self, clave: str, contenido: bytes, mime: str) -> None:
        self.guardados.append((clave, contenido, mime))


class ColaFalsa:
    async def encolar(self, tarea: str, datos: dict[str, Any], *, clave_unica: str | None = None) -> None:
        return None


def _servicio(repo: RepoFalso, almacen: AlmacenFalso) -> ServicioArchivos:
    return ServicioArchivos(repo, almacen, ColaFalsa())  # type: ignore[arg-type]


@pytest.mark.regla
async def test_imagenes_01() -> None:
    """archivo con hash distinto al declarado queda rechazado."""
    fila = _fila(b"contenido-real")
    repo = RepoFalso(fila)
    almacen = AlmacenFalso()
    resultado = await _servicio(repo, almacen).subir_contenido(
        ACTOR, ARCH_ID, b"otro-contenido", "image/jpeg"
    )
    assert resultado.arch_estado.value == "rechazado"
    assert repo.rechazos
    assert "hash" in repo.rechazos[0][1].lower()
    assert almacen.guardados == []


@pytest.mark.regla
async def test_imagenes_02() -> None:
    """MIME se valida por contenido y no por extensión."""
    png = b"\x89PNG\r\n\x1a\n" + b"datos"
    repo = RepoFalso(_fila(png, "image/jpeg"))
    almacen = AlmacenFalso()
    resultado = await _servicio(repo, almacen).subir_contenido(ACTOR, ARCH_ID, png, "image/jpeg")
    assert resultado.arch_estado.value == "rechazado"
    assert repo.rechazos
    assert "tipo real" in repo.rechazos[0][1].lower()

    jpeg = b"\xff\xd8\xff" + b"datos"
    repo_valido = RepoFalso(_fila(jpeg, "image/jpeg"))
    almacen_valido = AlmacenFalso()
    valido = await _servicio(repo_valido, almacen_valido).subir_contenido(ACTOR, ARCH_ID, jpeg, "image/jpeg")
    assert valido.arch_estado.value == "almacenado"
    assert almacen_valido.guardados
    assert almacen_valido.guardados[0][2] == "image/jpeg"


@pytest.mark.regla
async def test_imagenes_03() -> None:
    """foto de otro usuario no puede usarse como foto de perfil."""
    fila = _fila(b"\xff\xd8\xffdatos")
    fila["arch_clase"] = "foto_perfil"
    fila["arch_estado"] = "almacenado"
    repo = RepoFalso(fila)
    svc = _servicio(repo, AlmacenFalso())
    with pytest.raises(NoEncontrado):
        await svc.exigir_almacenado(ARCH_ID, "foto_perfil", 2)
    await svc.exigir_almacenado(ARCH_ID, "foto_perfil", 1)
