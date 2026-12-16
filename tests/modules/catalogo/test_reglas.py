"""Reglas del módulo catálogo (RNF-017): sin repetidos, retiro lógico y regeneración de paquetes."""

from typing import Any

import pytest

from sigat_api.compartido.errores import Conflicto, ReglaNegocio
from sigat_api.compartido.tipos import Actor, Cliente, RolCodigo
from sigat_api.infra.cola.cola import TAREA_GENERAR_PAQUETE
from sigat_api.modules.catalogo import esquemas as e
from sigat_api.modules.catalogo.dominio import DefinicionCatalogo
from sigat_api.modules.catalogo.servicio import ServicioCatalogo

ACTOR = Actor(usua_id=1, rol=RolCodigo.AGRONOMO_SUPERVISOR, disp_id=None, cliente=Cliente.WEB)


class ColaFalsa:
    def __init__(self) -> None:
        self.tareas: list[tuple[str, dict[str, Any], str | None]] = []

    async def encolar(self, tarea: str, datos: dict[str, Any], *, clave_unica: str | None = None) -> None:
        self.tareas.append((tarea, datos, clave_unica))


class RepoFalso:
    def __init__(self, filas: list[dict[str, Any]] | None = None) -> None:
        self.filas = filas or []
        self.retirados: list[int] = []
        self.guardados: list[tuple[str, list[dict[str, Any]]]] = []
        self.en_uso_ids: set[int] = set()
        self.paquetes = [10, 11]
        self.motivo_invalidacion: str | None = None

    async def items(self, cat: DefinicionCatalogo, incluir_inactivos: bool) -> list[dict[str, Any]]:
        if incluir_inactivos or not cat.columna_activo:
            return [dict(f) for f in self.filas]
        return [dict(f) for f in self.filas if f.get(cat.columna_activo, True)]

    async def retirar(self, cat: DefinicionCatalogo, item_id: int) -> None:
        self.retirados.append(item_id)
        for fila in self.filas:
            if fila.get(f"{cat.prefijo}_id") == item_id and cat.columna_activo:
                fila[cat.columna_activo] = False

    async def en_uso(self, cat: DefinicionCatalogo, item_id: int) -> bool:
        return item_id in self.en_uso_ids

    async def guardar(self, cat: DefinicionCatalogo, items: list[dict[str, Any]]) -> None:
        self.guardados.append((cat.codigo, items))

    async def invalidar_paquetes(self, motivo: str) -> list[int]:
        self.motivo_invalidacion = motivo
        return list(self.paquetes)


def _item(descripcion: str) -> e.ItemCatalogoEntrada:
    return e.ItemCatalogoEntrada(descripcion=descripcion)


@pytest.mark.regla
async def test_catalogo_01() -> None:
    """valores repetidos sin distinguir mayúsculas se rechazan."""
    repo = RepoFalso([{"cond_id": 1, "cond_descripcion": "Normal", "cond_activa": True}])
    svc = ServicioCatalogo(repo, ColaFalsa())  # type: ignore[arg-type]
    with pytest.raises(ReglaNegocio) as error:
        await svc.reemplazar(
            ACTOR,
            "condicion_trampa",
            e.ReemplazoCatalogo(items=[_item("Normal"), _item("normal")]),
        )
    assert error.value.codigo == "VALOR_DUPLICADO"
    assert repo.guardados == []


@pytest.mark.regla
async def test_catalogo_02() -> None:
    """un valor en uso ausente del reemplazo se retira, no se borra."""
    filas = [{"cond_id": 1, "cond_descripcion": "Normal", "cond_activa": True}]
    repo = RepoFalso(filas)
    svc = ServicioCatalogo(repo, ColaFalsa())  # type: ignore[arg-type]
    await svc.reemplazar(
        ACTOR,
        "condicion_trampa",
        e.ReemplazoCatalogo(items=[_item("Dañada")]),
    )
    assert repo.retirados == [1]
    assert filas[0]["cond_activa"] is False

    repo_sin_retiro = RepoFalso([{"atra_id": 7, "atra_descripcion": "Metil eugenol"}])
    repo_sin_retiro.en_uso_ids.add(7)
    with pytest.raises(Conflicto) as error:
        await ServicioCatalogo(repo_sin_retiro, ColaFalsa()).reemplazar(  # type: ignore[arg-type]
            ACTOR,
            "atrayente",
            e.ReemplazoCatalogo(items=[_item("Trimedlure")]),
        )
    assert error.value.codigo == "VALOR_EN_USO"
    assert repo_sin_retiro.retirados == []


@pytest.mark.regla
async def test_catalogo_03() -> None:
    """guardar un catálogo invalida los paquetes de campo y encola su regeneración."""
    repo = RepoFalso([{"cond_id": 1, "cond_descripcion": "Normal", "cond_activa": True}])
    cola = ColaFalsa()
    svc = ServicioCatalogo(repo, cola)  # type: ignore[arg-type]
    tarjeta = await svc.reemplazar(
        ACTOR,
        "condicion_trampa",
        e.ReemplazoCatalogo(items=[_item("Normal"), _item("Dañada")]),
    )
    assert tarjeta.codigo == "condicion_trampa"
    assert repo.motivo_invalidacion is not None
    assert "condicion_trampa" in repo.motivo_invalidacion
    assert [t[0] for t in cola.tareas] == [TAREA_GENERAR_PAQUETE, TAREA_GENERAR_PAQUETE]
    assert [t[1]["pred_id"] for t in cola.tareas] == [10, 11]
    assert [t[2] for t in cola.tareas] == ["paquete:10", "paquete:11"]


@pytest.mark.regla
async def test_catalogo_04() -> None:
    """un catálogo de solo lectura no se reemplaza."""
    svc = ServicioCatalogo(RepoFalso(), ColaFalsa())  # type: ignore[arg-type]
    with pytest.raises(ReglaNegocio) as error:
        await svc.reemplazar(ACTOR, "tipo_trampa", e.ReemplazoCatalogo(items=[_item("Jackson")]))
    assert error.value.codigo == "CATALOGO_SOLO_LECTURA"
