"""Reglas del módulo auditoría (RNF-017).

* la puerta de autorización que usa la ruta ``GET /auditoria``: solo el administrador;
* la proyección pública de la bitácora sin contraseñas ni hashes;
* filtros por categoría, paginación por cursor y sanitización del detalle.
"""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from sigat_api.api.dependencias import requiere
from sigat_api.compartido.errores import Prohibido
from sigat_api.compartido.tipos import Actor, Cliente, RolCodigo
from sigat_api.modules.auditoria.esquemas import EntradaAuditoria
from sigat_api.modules.auditoria.servicio import CATEGORIAS, ServicioAuditoria
from sigat_api.modules.identidad.permisos import permitido


def _actor(rol: RolCodigo) -> Actor:
    return Actor(usua_id=7, rol=rol, disp_id=None, cliente=Cliente.WEB)


def _fila_bita() -> dict[str, object]:
    return {
        "bita_id": 1,
        "bita_t_registro": datetime(2026, 11, 14, 9, 30, 0, tzinfo=UTC),
        "usua_id": 7,
        "usuario": "admin.uno",
        "bita_tabla": "usuario",
        "bita_registro": "7",
        "bita_accion": "INSERT",
        "categoria": "Usuarios",
        "resumen": "Usuario creado · admin.uno",
    }


@pytest.mark.regla
async def test_auditoria_01() -> None:
    """solo el administrador consulta la bitácora."""
    dependencia = requiere("auditoria.consultar")

    for rol in (RolCodigo.AGRONOMO_SUPERVISOR, RolCodigo.TECNICO, RolCodigo.PRODUCTOR):
        with pytest.raises(Prohibido) as error:
            await dependencia(_actor(rol))
        assert error.value.estado_http == 403
        assert error.value.codigo == "ROL_SIN_PERMISO"

    actor = await dependencia(_actor(RolCodigo.ADMINISTRADOR))
    assert actor.rol is RolCodigo.ADMINISTRADOR
    assert permitido("auditoria.consultar", RolCodigo.ADMINISTRADOR)
    assert not any(
        permitido("auditoria.consultar", rol)
        for rol in (RolCodigo.AGRONOMO_SUPERVISOR, RolCodigo.TECNICO, RolCodigo.PRODUCTOR)
    )


@pytest.mark.regla
async def test_auditoria_02() -> None:
    """la bitácora nunca expone contraseñas ni hashes."""
    sensibles = ("contrasena", "password", "clave", "hash", "salt", "token", "secreto", "pin")

    # 1. La proyección pública no declara NINGÚN campo sensible (ni siquiera hasheado).
    campos = {nombre.lower() for nombre in EntradaAuditoria.model_fields}
    assert not any(sensible in campo for campo in campos for sensible in sensibles)

    # 2. Lo que viaja al front (model_dump / JSON) tampoco los contiene.
    entrada = EntradaAuditoria.model_validate(_fila_bita())
    en_memoria = {k.lower() for k in entrada.model_dump()}
    en_json = entrada.model_dump_json().lower()
    assert not any(sensible in k for k in en_memoria for sensible in sensibles)
    assert not any(sensible in en_json for sensible in sensibles)

    # 3. Fail-closed: una fila SQL con columnas sensibles extra se rechaza (extra="forbid"),
    #    no se serializa en silencio.
    with pytest.raises(ValidationError):
        EntradaAuditoria.model_validate({**_fila_bita(), "usua_contrasena": "$argon2id$v=19$..."})
    with pytest.raises(ValidationError):
        EntradaAuditoria.model_validate(
            {**_fila_bita(), "contrasena_hash": "9f2b..."}  # pragma: allowlist secret
        )


class RepoAuditoriaFalso:
    def __init__(self, filas: list[dict[str, object]] | None = None) -> None:
        self.filas = filas or []
        self.llamadas: list[tuple[object, ...]] = []
        self.accesos: list[tuple[str, str, dict[str, object]]] = []

    async def listar(self, *args: object, **kwargs: object) -> list[dict[str, object]]:
        self.llamadas.append((args, kwargs))
        limite = args[5] if len(args) > 5 else kwargs.get("limite")
        filas = [dict(f) for f in self.filas]
        return filas[: int(limite)] if isinstance(limite, int) else filas

    async def registrar_acceso(
        self, usua_id: int, tabla: str, registro: str, detalle: dict[str, object]
    ) -> None:
        self.accesos.append((tabla, registro, detalle))


def _fila(bita_id: int = 1, tabla: str = "trampa") -> dict[str, object]:
    return {
        "bita_id": bita_id,
        "bita_t_registro": datetime(2026, 12, 16, 10, 0, tzinfo=UTC),
        "usua_id": 7,
        "usuario": "admin.uno",
        "bita_tabla": tabla,
        "bita_registro": "54518-602-001",
        "bita_accion": "INSERT",
        "bita_detalle": {"seguro": "sí", "contrasena": "NO", "anidado": {"token": "NO", "ok": 1}},
    }


@pytest.mark.regla
async def test_auditoria_03() -> None:
    """solo el administrador consulta el servicio, con filtros y detalle sanitizado."""
    from sigat_api.compartido.errores import Prohibido

    with pytest.raises(Prohibido):
        await ServicioAuditoria(RepoAuditoriaFalso()).listar(  # type: ignore[arg-type]
            _actor(RolCodigo.AGRONOMO_SUPERVISOR), None, None, None, None, False, None
        )

    repo = RepoAuditoriaFalso([_fila()])
    svc = ServicioAuditoria(repo)  # type: ignore[arg-type]
    pagina = await svc.listar(_actor(RolCodigo.ADMINISTRADOR), None, None, "Trampas", None, True, None)
    entrada = pagina.items[0]
    assert entrada.categoria == "Trampas"
    assert "Trampa" in entrada.resumen
    assert entrada.detalle == {"seguro": "sí", "anidado": {"ok": 1}}
    assert repo.llamadas[0][0][2] == [t for t, c in CATEGORIAS.items() if c == "Trampas"]
    assert repo.accesos
    assert repo.accesos[0][0] == "bitacora_auditoria"


@pytest.mark.regla
async def test_auditoria_04() -> None:
    """categoría Sistema excluye las tablas conocidas; el cursor pagina por bita_id."""
    repo = RepoAuditoriaFalso([_fila(i) for i in range(1, 52)])
    svc = ServicioAuditoria(repo)  # type: ignore[arg-type]
    pagina = await svc.listar(_actor(RolCodigo.ADMINISTRADOR), None, None, "Sistema", None, False, None)
    assert len(pagina.items) == 50
    assert pagina.siguiente == "50"
    assert repo.llamadas[0][0][2] == []
    assert set(repo.llamadas[0][1]["excluir_tablas"]) == set(CATEGORIAS)  # type: ignore[arg-type]
    assert repo.llamadas[0][1]["incluir_detalle"] is False

    recientes = await svc.recientes(_actor(RolCodigo.ADMINISTRADOR), 5)
    assert len(recientes) == 5
    assert recientes[0].detalle is None
