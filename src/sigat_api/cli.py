"""Comandos de administración por consola (no existen como rutas HTTP).

Uso (entorno virtual activo y ``.env`` configurado con ``SIGAT_DB_URL``)::

    python -m sigat_api.cli inicializar-admin --cedula 1000000000 --nombre Usuario --apellido Prueba \\
        --usuario usuario.prueba --correo usuario@ejemplo.test \\
        --centro "Centro de acopio de ejemplo" --departamento-codigo 00 --departamento "Departamento de ejemplo"
    python -m sigat_api.cli referencias
    python -m sigat_api.cli registrar-municipio --departamento-codigo 00 --codigo 000 --nombre "Municipio de ejemplo"
    python -m sigat_api.cli hash-contrasena

``inicializar-admin`` crea el PRIMER administrador de una base sin administradores. Es la única
forma de crear una cuenta fuera de la aplicación y está protegida así:

* Solo funciona si la base NO tiene ningún administrador activo (se comprueba dentro de la misma
  transacción, con un bloqueo, para que dos ejecuciones simultáneas no creen dos).
* Requiere acceso directo a la base (``SIGAT_DB_URL``): quien no administra el entorno no puede usarlo.
* En ``SIGAT_ENTORNO=produccion`` exige además ``--entorno-produccion``.
* La contraseña se pide por teclado (o por la entrada estándar con ``--contrasena-stdin``), nunca
  como argumento, y se guarda solo como hash argon2id.

Los demás usuarios los crea ese administrador desde la web (Administración → Usuarios).
"""

import argparse
import asyncio
import getpass
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from sigat_api.compartido.tipos import RolCodigo
from sigat_api.config import obtener_configuracion
from sigat_api.infra.db.motor import cerrar_motor, crear_motor
from sigat_api.infra.db.sesion import transaccion
from sigat_api.infra.seguridad import contrasenas
from sigat_api.modules.identidad.repositorio import RepositorioIdentidad

LONGITUD_MINIMA = 10
# Clave del bloqueo consultivo que serializa la creación del primer administrador.
_BLOQUEO_PRIMER_ADMIN = 7_402_026
_BLOQUEO_QA = 7_402_027


@dataclass(frozen=True)
class _CredencialQA:
    rol: str
    usuario: str
    contrasena: str
    cedula: int
    nombre: str
    apellido: str
    correo: str


_QA = {
    "admin": _CredencialQA(
        "ADMINISTRADOR", "admin.qa", "QaSigat2026!Admin", 900100001, "Admin", "QA", "admin.qa@sigat.local"
    ),
    "agronomo": _CredencialQA(
        "AGRONOMO_SUPERVISOR",
        "agronomo.qa",
        "QaSigat2026!Agro",
        900100002,
        "Agronomo",
        "QA",
        "agronomo.qa@sigat.local",
    ),
    "tecnico": _CredencialQA(
        "TECNICO", "tecnico.qa", "QaSigat2026!Tec", 900100003, "Tecnico", "QA", "tecnico.qa@sigat.local"
    ),
    "productor": _CredencialQA(
        "PRODUCTOR",
        "productor.qa",
        "QaSigat2026!Prod",
        900100004,
        "Productor",
        "QA",
        "productor.qa@sigat.local",
    ),
}


class ErrorComando(Exception):
    """Error esperado: se muestra el mensaje y el comando termina con código 2."""


def _pedir_contrasena(desde_stdin: bool) -> str:
    if desde_stdin:
        clave = sys.stdin.readline().rstrip("\n")
        if len(clave) < LONGITUD_MINIMA:
            raise ErrorComando("La contraseña debe tener al menos 10 caracteres.")
        return clave
    while True:
        primera = getpass.getpass("Contraseña (mínimo 10 caracteres): ")
        if len(primera) < LONGITUD_MINIMA:
            print("Muy corta. Intente de nuevo.")
            continue
        if getpass.getpass("Repita la contraseña: ") != primera:
            print("No coinciden. Intente de nuevo.")
            continue
        return primera


async def _id_departamento(con: AsyncConnection, codigo: str, nombre: str | None, region: str | None) -> int:
    depa = await con.scalar(
        text("SELECT depa_id FROM sigat.departamento WHERE depa_codigo = :c"), {"c": codigo}
    )
    if depa is not None:
        return int(depa)
    if not nombre:
        raise ErrorComando(
            f'El departamento {codigo} no está registrado. Agregue --departamento "Nombre" (y --region) para crearlo.'
        )
    regi = await con.scalar(
        text("SELECT regi_id FROM sigat.region WHERE regi_descripcion = :r"), {"r": region or "Sin región"}
    )
    if regi is None:
        regi = await con.scalar(
            text("INSERT INTO sigat.region (regi_descripcion) VALUES (:r) RETURNING regi_id"),
            {"r": region or "Sin región"},
        )
    return int(
        await con.scalar(
            text(
                "INSERT INTO sigat.departamento (depa_descripcion, regi_id, depa_codigo)"
                " VALUES (:n, :r, :c) RETURNING depa_id"
            ),
            {"n": nombre, "r": regi, "c": codigo},
        )
    )


async def _id_centro(con: AsyncConnection, a: argparse.Namespace) -> int:
    if a.centro_id is not None:
        existe = await con.scalar(
            text("SELECT cent_id FROM sigat.centro_acopio WHERE cent_id = :i"), {"i": a.centro_id}
        )
        if existe is None:
            raise ErrorComando(
                f"No existe el centro de acopio {a.centro_id} (vea: python -m sigat_api.cli referencias)."
            )
        return int(existe)
    if not a.centro:
        raise ErrorComando(
            'Indique --centro-id (uno existente) o --centro "Nombre" con --departamento-codigo.'
        )
    existente = await con.scalar(
        text("SELECT cent_id FROM sigat.centro_acopio WHERE lower(cent_descripcion) = lower(:n)"),
        {"n": a.centro},
    )
    if existente is not None:
        return int(existente)
    if not a.departamento_codigo:
        raise ErrorComando("Para crear el centro de acopio indique --departamento-codigo (2 dígitos DANE).")
    depa = await _id_departamento(con, a.departamento_codigo, a.departamento, a.region)
    return int(
        await con.scalar(
            text(
                "INSERT INTO sigat.centro_acopio (cent_descripcion, depa_id) VALUES (:n, :d) RETURNING cent_id"
            ),
            {"n": a.centro, "d": depa},
        )
    )


async def inicializar_admin(a: argparse.Namespace, contrasena: str) -> int:
    """Crea el primer administrador. Lanza ``ErrorComando`` si ya hay uno activo. Devuelve usua_id."""
    cfg = obtener_configuracion()
    if cfg.entorno == "produccion" and not a.entorno_produccion:
        raise ErrorComando(
            "SIGAT_ENTORNO=produccion: confirme que es intencional agregando --entorno-produccion."
        )
    if contrasena.strip().lower() in {a.usuario.strip().lower(), (a.correo or "").strip().lower()}:
        raise ErrorComando("La contraseña no puede ser igual al usuario ni al correo.")
    async with transaccion(None) as con:
        await con.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _BLOQUEO_PRIMER_ADMIN})
        repo = RepositorioIdentidad(con)
        if await repo.administradores_activos():
            raise ErrorComando(
                "La base ya tiene un administrador activo. Este comando solo inicializa una base vacía: "
                "pida a un administrador que cree su usuario desde la web."
            )
        cent_id = await _id_centro(con, a)
        datos: dict[str, Any] = {
            "pers_cc": a.cedula,
            "nombre": a.nombre.strip(),
            "apellido": a.apellido.strip(),
            "correo": a.correo,
            "telefono": a.telefono,
            "direccion": None,
            "usuario": a.usuario.strip(),
            "hash_contrasena": contrasenas.generar_hash(contrasena),
            "rol": RolCodigo.ADMINISTRADOR.value,
            "cent_id": cent_id,
            "registrado_por": None,
        }
        return await repo.crear_usuario(datos)


async def _referencias() -> None:
    async with transaccion(None) as con:
        print("Centros de acopio (--centro-id):")
        for fila in await con.execute(
            text("SELECT cent_id, cent_descripcion FROM sigat.centro_acopio ORDER BY cent_id")
        ):
            print(f"  {fila.cent_id:>4}  {fila.cent_descripcion}")
        print("Municipios (los usa el formulario de usuarios para el productor):")
        for fila in await con.execute(
            text(
                "SELECT m.muni_id, m.muni_descripcion, d.depa_descripcion, d.depa_codigo || m.muni_codigo AS divipola"
                " FROM sigat.municipio m JOIN sigat.departamento d ON d.depa_id = m.depa_id"
                " ORDER BY d.depa_descripcion, m.muni_descripcion"
            )
        ):
            print(f"  {fila.muni_id:>4}  {fila.muni_descripcion} ({fila.depa_descripcion}) · {fila.divipola}")


async def _registrar_municipio(a: argparse.Namespace) -> None:
    """Dato de referencia (no es una cuenta). El catálogo DANE completo se carga aparte."""
    async with transaccion(None) as con:
        depa = await _id_departamento(con, a.departamento_codigo, a.departamento, a.region)
        muni = await con.scalar(
            text(
                "INSERT INTO sigat.municipio (muni_descripcion, depa_id, muni_codigo) VALUES (:n, :d, :c)"
                " ON CONFLICT (depa_id, muni_codigo) DO NOTHING RETURNING muni_id"
            ),
            {"n": a.nombre, "d": depa, "c": a.codigo},
        )
        print(
            f"Municipio {'registrado' if muni else 'ya existía'}: {a.departamento_codigo}{a.codigo} {a.nombre}."
        )


async def _fijar_actor(con: AsyncConnection, usua_id: int) -> None:
    await con.execute(text("SELECT set_config('sigat.usuario_actual', :u, true)"), {"u": str(usua_id)})


async def _asegurar_departamento(con: AsyncConnection, codigo: str, nombre: str, region: str) -> int:
    return await _id_departamento(con, codigo, nombre, region)


async def _asegurar_municipio(con: AsyncConnection, depa_id: int, codigo: str, nombre: str) -> int:
    muni = await con.scalar(
        text("SELECT muni_id FROM sigat.municipio WHERE depa_id=:d AND muni_codigo=:c"),
        {"d": depa_id, "c": codigo},
    )
    if muni is not None:
        return int(muni)
    creado = await con.scalar(
        text(
            "INSERT INTO sigat.municipio (muni_descripcion, depa_id, muni_codigo) "
            "VALUES (:n, :d, :c) RETURNING muni_id"
        ),
        {"n": nombre, "d": depa_id, "c": codigo},
    )
    return int(creado)


async def _asegurar_centro(con: AsyncConnection, nombre: str, depa_id: int) -> int:
    existente = await con.scalar(
        text("SELECT cent_id FROM sigat.centro_acopio WHERE lower(cent_descripcion)=lower(:n)"),
        {"n": nombre},
    )
    if existente is not None:
        return int(existente)
    return int(
        await con.scalar(
            text(
                "INSERT INTO sigat.centro_acopio (cent_descripcion, depa_id) VALUES (:n,:d) RETURNING cent_id"
            ),
            {"n": nombre, "d": depa_id},
        )
    )


async def _asegurar_usuario_qa(
    con: AsyncConnection,
    repo: RepositorioIdentidad,
    cred: _CredencialQA,
    *,
    cent_id: int | None = None,
    muni_id: int | None = None,
    registrado_por: int | None = None,
) -> tuple[int, str]:
    existente = await con.scalar(
        text("SELECT usua_id FROM sigat.usuario WHERE lower(usua_usuario)=lower(:u)"),
        {"u": cred.usuario},
    )
    if existente is not None:
        return int(existente), "ya existía"

    datos: dict[str, Any] = {
        "pers_cc": cred.cedula,
        "nombre": cred.nombre,
        "apellido": cred.apellido,
        "correo": cred.correo,
        "telefono": None,
        "direccion": None,
        "usuario": cred.usuario,
        "hash_contrasena": contrasenas.generar_hash(cred.contrasena),
        "rol": cred.rol,
        "registrado_por": registrado_por,
    }
    if cred.rol in {"ADMINISTRADOR", "TECNICO"}:
        datos["cent_id"] = cent_id
    if cred.rol == "TECNICO":
        datos["tecn_codigo"] = str(cred.cedula)
    if cred.rol == "PRODUCTOR":
        datos["muni_id"] = muni_id
    usua_id = await repo.crear_usuario(datos)
    return int(usua_id), "creado"


async def _asegurar_predio(
    con: AsyncConnection, *, codigo: str, nombre: str, muni_id: int, productor_cc: int, tecnico_id: int
) -> tuple[int, str]:
    pred_id = await con.scalar(text("SELECT pred_id FROM sigat.predio WHERE pred_codigo=:c"), {"c": codigo})
    if pred_id is not None:
        return int(pred_id), "ya existía"
    pred_id = await con.scalar(
        text(
            """
INSERT INTO sigat.predio
  (pred_codigo, pred_nombre, muni_id, pred_area, pers_cc, pred_fecha_registro, pred_tecnico_registro_id)
VALUES (:c, :n, :m, :a, :cc, current_date, :t)
RETURNING pred_id"""
        ),
        {"c": codigo, "n": nombre, "m": muni_id, "a": 2.5, "cc": productor_cc, "t": tecnico_id},
    )
    return int(pred_id), "creado"


async def _asegurar_lote(
    con: AsyncConnection, *, codigo: str, nombre: str, pred_id: int, tecnico_id: int, espc_id: int | None
) -> tuple[int, str]:
    lote_id = await con.scalar(
        text("SELECT lote_id FROM sigat.lote WHERE pred_id=:p AND lote_codigo=:c"),
        {"p": pred_id, "c": codigo},
    )
    if lote_id is not None:
        return int(lote_id), "ya existía"
    lote_id = await con.scalar(
        text(
            """
INSERT INTO sigat.lote
  (lote_codigo, lote_descripcion, lote_area, pred_id, espc_id, lote_fecha_registro, lote_tecnico_registro_id)
VALUES (:c, :n, :a, :p, :e, current_date, :t)
RETURNING lote_id"""
        ),
        {"c": codigo, "n": nombre, "a": 1.0, "p": pred_id, "e": espc_id, "t": tecnico_id},
    )
    return int(lote_id), "creado"


async def _asegurar_usuario_predio(
    con: AsyncConnection, *, usua_id: int, pred_id: int, asignado_por: int
) -> str:
    existe = await con.scalar(
        text(
            """
SELECT usup_id FROM sigat.usuario_predio
 WHERE usua_id=:u AND pred_id=:p AND usup_hasta IS NULL
 LIMIT 1"""
        ),
        {"u": usua_id, "p": pred_id},
    )
    if existe is not None:
        return "ya existía"
    await con.execute(
        text("INSERT INTO sigat.usuario_predio (usua_id, pred_id, usup_asignado_por) VALUES (:u,:p,:a)"),
        {"u": usua_id, "p": pred_id, "a": asignado_por},
    )
    return "creado"


async def _asegurar_trampa(con: AsyncConnection, *, codigo: str, tecnico_id: int) -> tuple[int, str]:
    tram_id = await con.scalar(text("SELECT tram_id FROM sigat.trampa WHERE tram_codigo=:c"), {"c": codigo})
    if tram_id is not None:
        return int(tram_id), "ya existía"
    tipt_id = await con.scalar(
        text(
            "SELECT tipt_id FROM sigat.tipo_trampa WHERE lower(tipt_descripcion)='jackson' ORDER BY tipt_id LIMIT 1"
        )
    )
    atra_id = await con.scalar(text("SELECT atra_id FROM sigat.atrayente ORDER BY atra_id LIMIT 1"))
    esta_id = await con.scalar(
        text("SELECT esta_id FROM sigat.estado_registro WHERE esta_descripcion='activo'")
    )
    if not tipt_id or not atra_id or not esta_id:
        raise ErrorComando(
            "Faltan catálogos base (tipo_trampa/atrayente/estado_registro). Ejecute SQL base/migraciones."
        )
    tram_id = await con.scalar(
        text(
            """
INSERT INTO sigat.trampa
  (tram_codigo, tipt_id, atra_id, esta_id, tram_fecha_registro, tram_fecha_estado, tram_tecnico_registro_id, tram_tecnico_estado_id)
VALUES (:c,:tt,:at,:es,current_date,current_date,:tec,:tec)
RETURNING tram_id"""
        ),
        {"c": codigo, "tt": int(tipt_id), "at": int(atra_id), "es": int(esta_id), "tec": tecnico_id},
    )
    return int(tram_id), "creado"


async def _asegurar_ubicacion_trampa(
    con: AsyncConnection, *, tram_id: int, pred_id: int, lote_id: int, tecnico_id: int
) -> tuple[int, str]:
    ubic_id = await con.scalar(
        text(
            """
SELECT ubic_id FROM sigat.ubicacion_trampa
 WHERE tram_id=:t AND pred_id=:p AND lote_id=:l AND ubic_fecha_fin IS NULL
 ORDER BY ubic_id DESC LIMIT 1"""
        ),
        {"t": tram_id, "p": pred_id, "l": lote_id},
    )
    if ubic_id is not None:
        return int(ubic_id), "ya existía"
    vigi_id = await con.scalar(text("SELECT vigi_id FROM sigat.vigilancia ORDER BY vigi_id LIMIT 1"))
    if vigi_id is None:
        # 'vigilancia' puede no estar sembrada en catálogos base; se crea una mínima QA.
        vigi_id = await con.scalar(
            text(
                "INSERT INTO sigat.vigilancia (vigi_descripcion, vigi_codigo) VALUES ('QA vigilancia', 99) RETURNING vigi_id"
            )
        )
    ubic_id = await con.scalar(
        text(
            """
INSERT INTO sigat.ubicacion_trampa
  (tram_id, pred_id, lote_id, ubic_fecha, tecn_id, vigi_id, ubic_long, ubic_lat, ubic_referencia, ubic_origen)
VALUES (:t,:p,:l,current_date,:tec,:v,-75.20000,4.33000,'Punto QA de prueba', 'operacion')
RETURNING ubic_id"""
        ),
        {"t": tram_id, "p": pred_id, "l": lote_id, "tec": tecnico_id, "v": int(vigi_id)},
    )
    return int(ubic_id), "creado"


async def _asegurar_planificacion(
    con: AsyncConnection,
    *,
    creador_usua_id: int,
    tecnico_usua_id: int,
    productor_usua_id: int,
    lote_id: int,
) -> tuple[str, str]:
    actividad = "QA inspección inicial de trampas"
    plan_id = await con.scalar(
        text(
            """
SELECT p.plan_id
  FROM sigat.planificacion p
  JOIN sigat.planificacion_lote pl ON pl.plan_id = p.plan_id
 WHERE p.usua_id_creador=:c AND p.usua_id_destinatario=:d AND p.plan_actividad=:a
   AND pl.lote_id=:l
 ORDER BY p.plan_creada_en DESC
 LIMIT 1"""
        ),
        {"c": creador_usua_id, "d": tecnico_usua_id, "a": actividad, "l": lote_id},
    )
    if plan_id is not None:
        return str(plan_id), "ya existía"

    inicio = datetime.now(UTC).date()
    fin = inicio + timedelta(days=7)
    origen = await con.scalar(
        text(
            """
SELECT plan_id FROM sigat.planificacion
WHERE usua_id_creador=:c AND usua_id_destinatario=:p AND plan_id_origen IS NULL
  AND plan_estado IN ('pendiente','aceptada') AND plan_fecha_inicio<=:fi
  AND COALESCE(plan_fecha_fin, :ff)>=:ff
ORDER BY (plan_estado='aceptada') DESC, plan_creada_en DESC LIMIT 1"""
        ),
        {"c": creador_usua_id, "p": productor_usua_id, "fi": inicio, "ff": fin},
    )
    if origen is None:
        origen = await con.scalar(
            text(
                """
INSERT INTO sigat.planificacion
  (usua_id_destinatario, usua_id_creador, plan_actividad, plan_fecha_inicio, plan_fecha_fin, plan_observaciones, plan_estado)
VALUES (:d,:c,:a,:fi,:ff,:obs,'pendiente')
RETURNING plan_id"""
            ),
            {
                "d": productor_usua_id,
                "c": creador_usua_id,
                "a": actividad + " (solicitud a productor)",
                "fi": inicio,
                "ff": fin,
                "obs": "Solicitud QA al productor para origen de actividad del técnico.",
            },
        )
    origen_id = str(origen)

    estado_origen = await con.scalar(
        text("SELECT plan_estado FROM sigat.planificacion WHERE plan_id=:o"), {"o": origen_id}
    )
    if estado_origen == "pendiente":
        await con.execute(
            text(
                "INSERT INTO sigat.planificacion_lote (plan_id, lote_id, plal_estado) "
                "VALUES (:p,:l,'pendiente') ON CONFLICT DO NOTHING"
            ),
            {"p": origen_id, "l": lote_id},
        )
        await _fijar_actor(con, productor_usua_id)
        await con.execute(
            text("UPDATE sigat.planificacion SET plan_estado='aceptada' WHERE plan_id=:o"),
            {"o": origen_id},
        )
        await _fijar_actor(con, creador_usua_id)

    plan_id = await con.scalar(
        text(
            """
INSERT INTO sigat.planificacion
  (usua_id_destinatario, usua_id_creador, plan_id_origen, plan_actividad, plan_fecha_inicio, plan_fecha_fin, plan_observaciones, plan_estado)
VALUES (:d,:c,:o,:a,:fi,:ff,:obs,'pendiente')
RETURNING plan_id"""
        ),
        {
            "d": tecnico_usua_id,
            "c": creador_usua_id,
            "o": origen_id,
            "a": actividad,
            "fi": inicio,
            "ff": fin,
            "obs": "Planificación QA para primer flujo (la captura se realiza en la prueba).",
        },
    )
    await con.execute(
        text(
            "INSERT INTO sigat.planificacion_lote (plan_id, lote_id, plal_estado) VALUES (:p,:l,'pendiente') ON CONFLICT DO NOTHING"
        ),
        {"p": plan_id, "l": lote_id},
    )
    return str(plan_id), "creado"


async def bootstrap_qa(a: argparse.Namespace) -> dict[str, Any]:
    cfg = obtener_configuracion()
    if cfg.entorno == "produccion" and not a.entorno_produccion:
        raise ErrorComando(
            "SIGAT_ENTORNO=produccion: no se permite bootstrap QA. Use --entorno-produccion solo si es intencional."
        )
    if not a.confirmar_qa:
        raise ErrorComando("Debe confirmar la operación QA con --confirmar-qa.")

    claves = {
        "admin": a.contrasena_admin or _QA["admin"].contrasena,
        "agronomo": a.contrasena_agronomo or _QA["agronomo"].contrasena,
        "tecnico": a.contrasena_tecnico or _QA["tecnico"].contrasena,
        "productor": a.contrasena_productor or _QA["productor"].contrasena,
    }
    for k, v in claves.items():
        if len(v) < LONGITUD_MINIMA:
            raise ErrorComando(f"La contraseña QA de {k} debe tener al menos {LONGITUD_MINIMA} caracteres.")

    async with transaccion(None) as con:
        await con.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _BLOQUEO_QA})
        repo = RepositorioIdentidad(con)
        resumen: list[tuple[str, str]] = []

        depa_id = await _asegurar_departamento(con, "73", "Tolima (QA)", "Andina (QA)")
        resumen.append(("Departamento QA (73)", "ok"))
        # Rango geográfico para que la validación de ubicación de trampa (RN-006) acepte coordenadas QA.
        await con.execute(
            text(
                """
INSERT INTO sigat.rango_departamento (depa_id, rang_long_min, rang_long_max, rang_lat_min, rang_lat_max)
VALUES (:d, -76.2, -74.0, 2.8, 5.4)
ON CONFLICT (depa_id) DO NOTHING
"""
            ),
            {"d": depa_id},
        )
        resumen.append(("Rango geográfico QA (Tolima)", "ok"))
        muni_id = await _asegurar_municipio(con, depa_id, "001", "Ibague QA")
        resumen.append(("Municipio QA (73001)", "ok"))
        cent_id = await _asegurar_centro(con, "Centro QA SIGAT", depa_id)
        resumen.append(("Centro de acopio QA", "ok"))

        admin_id, estado = await _asegurar_usuario_qa(con, repo, _QA["admin"], cent_id=cent_id)
        resumen.append(("Usuario admin.qa", estado))
        agronomo_id, estado = await _asegurar_usuario_qa(con, repo, _QA["agronomo"], registrado_por=admin_id)
        resumen.append(("Usuario agronomo.qa", estado))
        tecnico_id, estado = await _asegurar_usuario_qa(
            con, repo, _QA["tecnico"], cent_id=cent_id, registrado_por=admin_id
        )
        resumen.append(("Usuario tecnico.qa", estado))
        productor_id, estado = await _asegurar_usuario_qa(
            con, repo, _QA["productor"], muni_id=muni_id, registrado_por=admin_id
        )
        resumen.append(("Usuario productor.qa", estado))

        # actor para inserts auditados / triggers que consultan fn_usuario_actual
        await _fijar_actor(con, admin_id)

        tecnico_row = (
            (
                await con.execute(
                    text("SELECT tecn_id, pers_cc FROM sigat.tecnico WHERE pers_cc=:cc"),
                    {"cc": _QA["tecnico"].cedula},
                )
            )
            .mappings()
            .first()
        )
        if not tecnico_row:
            raise ErrorComando("No se encontró la fila de técnico para tecnico.qa.")
        tecn_id_db = int(tecnico_row["tecn_id"])

        pred_id, estado = await _asegurar_predio(
            con,
            codigo="PRED-QA-001",
            nombre="Predio QA Durazno",
            muni_id=muni_id,
            productor_cc=_QA["productor"].cedula,
            tecnico_id=tecn_id_db,
        )
        resumen.append(("Predio QA", estado))

        espc_id = await con.scalar(text("SELECT espc_id FROM sigat.especie_cultivo ORDER BY espc_id LIMIT 1"))
        lote_id, estado = await _asegurar_lote(
            con,
            codigo="LQA-01",
            nombre="Lote QA 01",
            pred_id=pred_id,
            tecnico_id=tecn_id_db,
            espc_id=int(espc_id) if espc_id else None,
        )
        resumen.append(("Lote QA", estado))

        resumen.append(
            (
                "Asignación predio -> tecnico.qa",
                await _asegurar_usuario_predio(
                    con, usua_id=tecnico_id, pred_id=pred_id, asignado_por=admin_id
                ),
            )
        )
        resumen.append(
            (
                "Asignación predio -> agronomo.qa",
                await _asegurar_usuario_predio(
                    con, usua_id=agronomo_id, pred_id=pred_id, asignado_por=admin_id
                ),
            )
        )

        tram_id, estado = await _asegurar_trampa(con, codigo="73001-0001-1", tecnico_id=tecn_id_db)
        resumen.append(("Trampa QA", estado))
        _, estado = await _asegurar_ubicacion_trampa(
            con, tram_id=tram_id, pred_id=pred_id, lote_id=lote_id, tecnico_id=tecn_id_db
        )
        resumen.append(("Ubicación trampa QA (vigente)", estado))

        # planificación: el creador debe ser agrónomo/supervisor (trigger)
        await _fijar_actor(con, agronomo_id)
        plan_id, estado = await _asegurar_planificacion(
            con,
            creador_usua_id=agronomo_id,
            tecnico_usua_id=tecnico_id,
            productor_usua_id=productor_id,
            lote_id=lote_id,
        )
        resumen.append((f"Planificación QA ({plan_id})", estado))

        return {
            "resumen": resumen,
            "credenciales": [
                (_QA["admin"].usuario, _QA["admin"].rol, claves["admin"]),
                (_QA["agronomo"].usuario, _QA["agronomo"].rol, claves["agronomo"]),
                (_QA["tecnico"].usuario, _QA["tecnico"].rol, claves["tecnico"]),
                (_QA["productor"].usuario, _QA["productor"].rol, claves["productor"]),
            ],
            "ids": {"centro_id": cent_id, "predio_id": pred_id, "lote_id": lote_id, "trampa_id": tram_id},
        }


def _argumentos(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="python -m sigat_api.cli", description="Administración de sigat-durazno-api"
    )
    sub = p.add_subparsers(dest="comando", required=True)

    i = sub.add_parser(
        "inicializar-admin", help="Crea el PRIMER administrador (solo si no hay ninguno activo)"
    )
    i.add_argument("--cedula", required=True, type=int)
    i.add_argument("--nombre", required=True)
    i.add_argument("--apellido", required=True)
    i.add_argument("--usuario", required=True, help="3 a 64 caracteres: letras, números, . _ @ -")
    i.add_argument("--correo")
    i.add_argument("--telefono")
    i.add_argument("--centro-id", type=int, help="Centro de acopio existente")
    i.add_argument("--centro", help="Nombre del centro de acopio (se crea si no existe)")
    i.add_argument("--departamento-codigo", help="Código DANE de 2 dígitos del departamento del centro")
    i.add_argument("--departamento", help="Nombre del departamento, si aún no está registrado")
    i.add_argument("--region", help="Región del departamento, si aún no está registrado")
    i.add_argument("--contrasena-stdin", action="store_true", help="Lee la contraseña de la entrada estándar")
    i.add_argument(
        "--entorno-produccion",
        action="store_true",
        help="Confirma que SIGAT_ENTORNO=produccion es intencional",
    )

    sub.add_parser("referencias", help="Lista centros de acopio y municipios con su id")

    m = sub.add_parser("registrar-municipio", help="Registra un municipio (dato de referencia DANE)")
    m.add_argument("--departamento-codigo", required=True)
    m.add_argument("--departamento", help="Nombre del departamento, si aún no está registrado")
    m.add_argument("--region")
    m.add_argument("--codigo", required=True, help="3 dígitos DANE del municipio")
    m.add_argument("--nombre", required=True)

    q = sub.add_parser(
        "bootstrap-qa",
        help="Crea datos QA idempotentes (usuarios por rol + datos de operación) para primer flujo",
    )
    q.add_argument(
        "--confirmar-qa", action="store_true", help="Confirmación obligatoria (evita ejecución accidental)"
    )
    q.add_argument(
        "--entorno-produccion",
        action="store_true",
        help="Permite ejecutar solo si SIGAT_ENTORNO=produccion (NO recomendado)",
    )
    q.add_argument("--contrasena-admin", help="Contraseña QA para admin.qa (opcional)")
    q.add_argument("--contrasena-agronomo", help="Contraseña QA para agronomo.qa (opcional)")
    q.add_argument("--contrasena-tecnico", help="Contraseña QA para tecnico.qa (opcional)")
    q.add_argument("--contrasena-productor", help="Contraseña QA para productor.qa (opcional)")

    h = sub.add_parser("hash-contrasena", help="Imprime el hash argon2id de una contraseña")
    h.add_argument("--contrasena-stdin", action="store_true")
    return p.parse_args(argv)


async def _ejecutar(a: argparse.Namespace) -> None:
    crear_motor(obtener_configuracion())
    try:
        if a.comando == "inicializar-admin":
            usua_id = await inicializar_admin(a, _pedir_contrasena(a.contrasena_stdin))
            print(
                f"Administrador creado: id={usua_id}, usuario={a.usuario}. Ya puede iniciar sesión en la web."
            )
        elif a.comando == "referencias":
            await _referencias()
        elif a.comando == "registrar-municipio":
            await _registrar_municipio(a)
        elif a.comando == "bootstrap-qa":
            resultado = await bootstrap_qa(a)
            print("Bootstrap QA completado (idempotente).")
            print("")
            print("Datos:")
            for nombre, estado in resultado["resumen"]:
                print(f"  - {nombre}: {estado}")
            print("")
            print("Credenciales QA (contraseña distinta por rol):")
            for usuario, rol, clave in resultado["credenciales"]:
                print(f"  - {usuario} ({rol}): {clave}")
            print("")
            print("IDs útiles:")
            for k, v in resultado["ids"].items():
                print(f"  - {k}: {v}")
            print("")
            print("Nota: datos solo para QA/desarrollo. La captura de visita/lectura se hace en la prueba.")
    finally:
        await cerrar_motor()


def main(argv: list[str] | None = None) -> None:
    a = _argumentos(argv)
    try:
        if a.comando == "hash-contrasena":
            print(contrasenas.generar_hash(_pedir_contrasena(a.contrasena_stdin)))
            return
        asyncio.run(_ejecutar(a))
    except ErrorComando as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
