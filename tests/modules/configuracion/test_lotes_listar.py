"""Pruebas unitarias de ``ServicioLotes.listar`` con repositorio en memoria.

No requiere base de datos ni ``SIGAT_DB_URL_PRUEBAS`` (usa ``RepoFalso`` y ``cola=None``).

Escenario cubierto:

* Listado completo cuando ``pred_id`` es ``None`` y verificación de los argumentos enviados al repositorio.
* Filtrado por predio (``pred_id``) retornando únicamente los lotes correspondientes.
* Respuesta vacía (``[]``) cuando el actor no tiene lotes visibles.
* Indicadores calculados por el repositorio cuando la web los solicita.
"""

import asyncio
from decimal import Decimal
from types import SimpleNamespace

from sigat_api.modules.configuracion.servicio import ServicioLotes


def _fila(lote_id: int, pred_id: int) -> dict:
    """Construye una fila mínima válida como la que devuelve el repositorio."""
    return {
        "lote_id": lote_id,
        "lote_codigo": f"L{lote_id}",
        "lote_descripcion": "Lote de prueba",
        "lote_area": Decimal("1.5"),
        "pred_id": pred_id,
        "pred_nombre": "Predio",
        "productor": "Productor",
        "municipio": "Municipio",
        "cultivo": None,
        "variedad": None,
        "vigilancia_activa": True,
        "trampas_vigentes": 0,
    }


class RepoFalso:
    """Doble de prueba en memoria para ``RepositorioConfiguracion``."""

    def __init__(self, filas):
        self.filas = filas
        self.llamadas = []

    async def lotes_visibles(self, usua_id, pred_id, incluir_indicadores=False):
        self.llamadas.append((usua_id, pred_id, incluir_indicadores))
        return [f for f in self.filas if pred_id is None or f["pred_id"] == pred_id]


def _servicio(filas):
    """Instancia ``ServicioLotes`` inyectando un ``RepoFalso`` con las filas dadas."""
    repo = RepoFalso(filas)
    return ServicioLotes(repo, cola=None), repo


ACTOR = SimpleNamespace(usua_id=7)


# ------------------------------------------------------------------ listado y filtros
def test_listar_sin_filtro_devuelve_todos_los_visibles():
    svc, repo = _servicio([_fila(1, 10), _fila(2, 20)])
    lotes = asyncio.run(svc.listar(ACTOR, None, False))
    assert [lote.lote_id for lote in lotes] == [1, 2]
    assert repo.llamadas == [(7, None, False)]


def test_listar_filtra_por_predio():
    svc, repo = _servicio([_fila(1, 10), _fila(2, 20)])
    lotes = asyncio.run(svc.listar(ACTOR, 20, False))
    assert [lote.lote_id for lote in lotes] == [2]
    assert repo.llamadas == [(7, 20, False)]


def test_listar_sin_lotes_visibles_devuelve_lista_vacia():
    svc, _ = _servicio([])
    assert asyncio.run(svc.listar(ACTOR, None, False)) == []


# ------------------------------------------------------------------ indicadores
def test_listar_pide_indicadores_solo_cuando_la_web_los_solicita():
    """El repositorio calcula los indicadores cuando ``incluir_indicadores`` es True."""
    fila = _fila(1, 10)
    fila["indicadores"] = {
        "escenario": "Supresión",
        "trampas_leidas_periodo": 2,
        "ultima_visita": None,
        "ultima_sincronizacion": None,
        "tecnico_asignado": None,
        "registros_sin_verificar": 0,
        "requiere_revision": False,
        "cobertura": "completo",
        "codigos_trampa": ["54518-602-001"],
    }
    svc, repo = _servicio([fila])
    lotes = asyncio.run(svc.listar(ACTOR, None, True))
    assert repo.llamadas == [(7, None, True)]
    assert lotes[0].indicadores is not None
    assert lotes[0].indicadores.cobertura == "completo"
