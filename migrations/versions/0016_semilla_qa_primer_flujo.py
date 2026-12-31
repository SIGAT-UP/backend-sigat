"""Semilla QA idempotente para primer flujo (usuarios por rol + datos de operación).

Qué hace
--------
Al ejecutar ``alembic upgrade head`` en desarrollo (``SIGAT_ENTORNO=desarrollo``), crea datos QA
mínimos para poder iniciar sesión y probar el flujo sin crear manualmente el
administrador ni catálogos operativos:

* Región/departamento/municipio QA + rango geográfico
* Centro de acopio QA
* Usuarios QA por rol (ADMINISTRADOR, AGRONOMO_SUPERVISOR, TECNICO, PRODUCTOR)
  con contraseña distinta por rol (hash argon2id)
* Predio, lote, asignaciones usuario_predio, trampa, ubicación vigente y planificación QA

No crea capturas/visitas/lecturas: la captura se hace en la prueba.

Seguridad / alcance
-------------------
- Solo se ejecuta automáticamente cuando ``SIGAT_ENTORNO=desarrollo`` (nunca en ``pruebas`` ni ``produccion`` por defecto: las pruebas de integración exigen partir de una base sin usuarios).
- En producción se omite salvo ``SIGAT_SEMILLA_QA=1`` (explícito).
- Es idempotente: si un dato QA ya existe, lo reutiliza.
- No borra datos en downgrade (los datos QA pueden haber sido usados).

Revisión: 0016
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

from alembic import op
from sqlalchemy import text

from sigat_api.config import obtener_configuracion
from sigat_api.infra.seguridad.contrasenas import generar_hash

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


USUARIOS = [
    {
        "rol": "ADMINISTRADOR",
        "usuario": "admin.qa",
        "clave": "QaSigat2026!Admin",
        "cc": 900100001,
        "nombre": "Admin",
        "apellido": "QA",
        "correo": "admin.qa@sigat.local",
    },
    {
        "rol": "AGRONOMO_SUPERVISOR",
        "usuario": "agronomo.qa",
        "clave": "QaSigat2026!Agro",
        "cc": 900100002,
        "nombre": "Agronomo",
        "apellido": "QA",
        "correo": "agronomo.qa@sigat.local",
    },
    {
        "rol": "TECNICO",
        "usuario": "tecnico.qa",
        "clave": "QaSigat2026!Tec",
        "cc": 900100003,
        "nombre": "Tecnico",
        "apellido": "QA",
        "correo": "tecnico.qa@sigat.local",
    },
    {
        "rol": "PRODUCTOR",
        "usuario": "productor.qa",
        "clave": "QaSigat2026!Prod",
        "cc": 900100004,
        "nombre": "Productor",
        "apellido": "QA",
        "correo": "productor.qa@sigat.local",
    },
]


def _habilitada() -> bool:
    flag = os.getenv("SIGAT_SEMILLA_QA")
    if flag == "1":
        return True
    if flag == "0":
        return False
    return obtener_configuracion().entorno == "desarrollo"


def _scalar(bind, sql: str, params: dict | None = None):
    return bind.execute(text(sql), params or {}).scalar()


def _id_departamento(bind, codigo: str, nombre: str, region: str) -> int:
    depa = _scalar(bind, "SELECT depa_id FROM sigat.departamento WHERE depa_codigo=:c", {"c": codigo})
    if depa is not None:
        return int(depa)
    regi = _scalar(bind, "SELECT regi_id FROM sigat.region WHERE regi_descripcion=:r", {"r": region})
    if regi is None:
        regi = _scalar(
            bind,
            "INSERT INTO sigat.region (regi_descripcion) VALUES (:r) RETURNING regi_id",
            {"r": region},
        )
    return int(
        _scalar(
            bind,
            "INSERT INTO sigat.departamento (depa_descripcion, regi_id, depa_codigo) VALUES (:n,:r,:c) RETURNING depa_id",
            {"n": nombre, "r": int(regi), "c": codigo},
        )
    )


def _id_municipio(bind, depa_id: int, codigo: str, nombre: str) -> int:
    muni = _scalar(
        bind,
        "SELECT muni_id FROM sigat.municipio WHERE depa_id=:d AND muni_codigo=:c",
        {"d": depa_id, "c": codigo},
    )
    if muni is not None:
        return int(muni)
    return int(
        _scalar(
            bind,
            "INSERT INTO sigat.municipio (muni_descripcion, depa_id, muni_codigo) VALUES (:n,:d,:c) RETURNING muni_id",
            {"n": nombre, "d": depa_id, "c": codigo},
        )
    )


def _id_centro(bind, nombre: str, depa_id: int) -> int:
    cent = _scalar(
        bind, "SELECT cent_id FROM sigat.centro_acopio WHERE lower(cent_descripcion)=lower(:n)", {"n": nombre}
    )
    if cent is not None:
        return int(cent)
    return int(
        _scalar(
            bind,
            "INSERT INTO sigat.centro_acopio (cent_descripcion, depa_id) VALUES (:n,:d) RETURNING cent_id",
            {"n": nombre, "d": depa_id},
        )
    )


def _asegurar_usuario(
    bind, u: dict, *, cent_id: int | None, muni_id: int | None, registrado_por: int | None
) -> int:
    existente = _scalar(
        bind, "SELECT usua_id FROM sigat.usuario WHERE lower(usua_usuario)=lower(:u)", {"u": u["usuario"]}
    )
    if existente is not None:
        return int(existente)

    rol = u["rol"]
    bind.execute(
        text(
            """
INSERT INTO sigat.persona (pers_cc, pers_nombre, pers_apellido, pers_correo)
VALUES (:cc,:n,:a,:c)
ON CONFLICT (pers_cc) DO NOTHING
"""
        ),
        {"cc": u["cc"], "n": u["nombre"], "a": u["apellido"], "c": u["correo"]},
    )

    if rol == "ADMINISTRADOR":
        bind.execute(
            text(
                """
INSERT INTO sigat.administrador (pers_cc, cent_id)
SELECT :cc, :cent
 WHERE NOT EXISTS (SELECT 1 FROM sigat.administrador WHERE pers_cc=:cc)
"""
            ),
            {"cc": u["cc"], "cent": cent_id},
        )
    elif rol == "TECNICO":
        bind.execute(
            text(
                """
INSERT INTO sigat.tecnico (pers_cc, cent_id, admi_id, tecn_codigo, tecn_fecha_registro, esta_id)
SELECT :cc, :cent,
       coalesce((SELECT a.admi_id FROM sigat.administrador a JOIN sigat.usuario us ON us.pers_cc=a.pers_cc WHERE us.usua_id=:por),
                (SELECT min(admi_id) FROM sigat.administrador)),
       :cod, current_date,
       (SELECT esta_id FROM sigat.estado_registro WHERE esta_descripcion='activo')
 WHERE NOT EXISTS (SELECT 1 FROM sigat.tecnico WHERE pers_cc=:cc)
"""
            ),
            {"cc": u["cc"], "cent": cent_id, "por": registrado_por, "cod": str(u["cc"])},
        )
    elif rol == "PRODUCTOR":
        bind.execute(
            text(
                """
INSERT INTO sigat.productor (pers_cc, prod_fecha_registro, muni_id, prod_usua_registro_id)
SELECT :cc, current_date, :mun, :por
 WHERE NOT EXISTS (SELECT 1 FROM sigat.productor WHERE pers_cc=:cc)
"""
            ),
            {"cc": u["cc"], "mun": muni_id, "por": registrado_por},
        )

    usua_id = _scalar(
        bind,
        """
INSERT INTO sigat.usuario (pers_cc, usua_usuario, usua_contrasena, usua_requiere_reinicio, rol_id, esta_id)
VALUES (:cc,:u,:h,false,
        (SELECT rol_id FROM sigat.rol WHERE rol_codigo=:r),
        (SELECT esta_id FROM sigat.estado_registro WHERE esta_descripcion='activo'))
RETURNING usua_id
""",
        {"cc": u["cc"], "u": u["usuario"], "h": generar_hash(u["clave"]), "r": rol},
    )
    bind.execute(
        text("INSERT INTO sigat.perfil_usuario (usua_id) VALUES (:u) ON CONFLICT (usua_id) DO NOTHING"),
        {"u": int(usua_id)},
    )
    return int(usua_id)


def _asegurar_planificacion_qa(
    bind, *, agronomo_id: int, tecnico_id: int, productor_id: int, lote_id: int
) -> str:
    actividad = "QA inspección inicial de trampas"
    hijo = _scalar(
        bind,
        """
SELECT p.plan_id FROM sigat.planificacion p
JOIN sigat.planificacion_lote pl ON pl.plan_id=p.plan_id
WHERE p.usua_id_creador=:c AND p.usua_id_destinatario=:d AND p.plan_actividad=:a AND pl.lote_id=:l
LIMIT 1
""",
        {"c": agronomo_id, "d": tecnico_id, "a": actividad, "l": lote_id},
    )
    if hijo is not None:
        return str(hijo)

    inicio = datetime.now(UTC).date()
    fin = inicio + timedelta(days=7)
    bind.execute(text("SELECT set_config('sigat.usuario_actual', :u, true)"), {"u": str(agronomo_id)})

    origen = _scalar(
        bind,
        """
SELECT plan_id FROM sigat.planificacion
WHERE usua_id_creador=:c AND usua_id_destinatario=:p AND plan_id_origen IS NULL
  AND plan_estado IN ('pendiente','aceptada') AND plan_fecha_inicio<=:fi
  AND COALESCE(plan_fecha_fin, :ff)>=:ff
ORDER BY (plan_estado='aceptada') DESC, plan_creada_en DESC LIMIT 1
""",
        {"c": agronomo_id, "p": productor_id, "fi": inicio, "ff": fin},
    )
    if origen is None:
        origen = _scalar(
            bind,
            """
INSERT INTO sigat.planificacion
  (usua_id_destinatario, usua_id_creador, plan_actividad, plan_fecha_inicio, plan_fecha_fin, plan_observaciones, plan_estado)
VALUES (:d,:c,:a,:fi,:ff,:obs,'pendiente')
RETURNING plan_id
""",
            {
                "d": productor_id,
                "c": agronomo_id,
                "a": actividad + " (solicitud a productor)",
                "fi": inicio,
                "ff": fin,
                "obs": "Solicitud QA al productor para origen de actividad del técnico.",
            },
        )
    origen = str(origen)

    estado_origen = _scalar(
        bind, "SELECT plan_estado FROM sigat.planificacion WHERE plan_id=:o", {"o": origen}
    )
    if estado_origen == "pendiente":
        bind.execute(
            text(
                "INSERT INTO sigat.planificacion_lote (plan_id, lote_id, plal_estado) "
                "VALUES (:p,:l,'pendiente') ON CONFLICT DO NOTHING"
            ),
            {"p": str(origen), "l": lote_id},
        )
        bind.execute(text("SELECT set_config('sigat.usuario_actual', :u, true)"), {"u": str(productor_id)})
        bind.execute(
            text("UPDATE sigat.planificacion SET plan_estado='aceptada' WHERE plan_id=:o"), {"o": str(origen)}
        )
        bind.execute(text("SELECT set_config('sigat.usuario_actual', :u, true)"), {"u": str(agronomo_id)})

    plan_id = _scalar(
        bind,
        """
INSERT INTO sigat.planificacion
  (usua_id_destinatario, usua_id_creador, plan_id_origen, plan_actividad, plan_fecha_inicio, plan_fecha_fin, plan_observaciones, plan_estado)
VALUES (:d,:c,:o,:a,:fi,:ff,:obs,'pendiente')
RETURNING plan_id
""",
        {
            "d": tecnico_id,
            "c": agronomo_id,
            "o": str(origen),
            "a": actividad,
            "fi": inicio,
            "ff": fin,
            "obs": "Planificación QA para primer flujo (la captura se realiza en la prueba).",
        },
    )
    bind.execute(
        text(
            "INSERT INTO sigat.planificacion_lote (plan_id, lote_id, plal_estado) VALUES (:p,:l,'pendiente') ON CONFLICT DO NOTHING"
        ),
        {"p": str(plan_id), "l": lote_id},
    )
    return str(plan_id)


def upgrade() -> None:
    if not _habilitada():
        print("0016 semilla QA: omitida (SIGAT_ENTORNO distinto de desarrollo o SIGAT_SEMILLA_QA=0).")
        return

    bind = op.get_bind()

    depa_id = _id_departamento(bind, "73", "Tolima (QA)", "Andina (QA)")
    muni_id = _id_municipio(bind, depa_id, "001", "Ibague QA")
    bind.execute(
        text(
            """
INSERT INTO sigat.rango_departamento (depa_id, rang_long_min, rang_long_max, rang_lat_min, rang_lat_max)
VALUES (:d, -76.2, -74.0, 2.8, 5.4)
ON CONFLICT (depa_id) DO NOTHING
"""
        ),
        {"d": depa_id},
    )
    cent_id = _id_centro(bind, "Centro QA SIGAT", depa_id)

    ids: dict[str, int] = {}
    ids["admin.qa"] = _asegurar_usuario(bind, USUARIOS[0], cent_id=cent_id, muni_id=None, registrado_por=None)
    # fijar actor para auditoría de inserts siguientes
    bind.execute(text("SELECT set_config('sigat.usuario_actual', :u, true)"), {"u": str(ids["admin.qa"])})

    ids["agronomo.qa"] = _asegurar_usuario(
        bind, USUARIOS[1], cent_id=None, muni_id=None, registrado_por=ids["admin.qa"]
    )
    ids["tecnico.qa"] = _asegurar_usuario(
        bind, USUARIOS[2], cent_id=cent_id, muni_id=None, registrado_por=ids["admin.qa"]
    )
    ids["productor.qa"] = _asegurar_usuario(
        bind, USUARIOS[3], cent_id=None, muni_id=muni_id, registrado_por=ids["admin.qa"]
    )

    tecnico = (
        bind.execute(text("SELECT tecn_id, pers_cc FROM sigat.tecnico WHERE pers_cc=:cc"), {"cc": 900100003})
        .mappings()
        .first()
    )
    if not tecnico:
        raise RuntimeError("No se creó/encontró el técnico QA; no se puede completar semilla QA.")
    tecn_id = int(tecnico["tecn_id"])

    pred_id = _scalar(bind, "SELECT pred_id FROM sigat.predio WHERE pred_codigo='PRED-QA-001'")
    if pred_id is None:
        pred_id = _scalar(
            bind,
            """
INSERT INTO sigat.predio (pred_codigo, pred_nombre, muni_id, pred_area, pers_cc, pred_fecha_registro, pred_tecnico_registro_id)
VALUES ('PRED-QA-001','Predio QA Durazno',:m,2.5,:cc,current_date,:t)
RETURNING pred_id
""",
            {"m": muni_id, "cc": 900100004, "t": tecn_id},
        )
    pred_id = int(pred_id)

    espc_id = _scalar(bind, "SELECT espc_id FROM sigat.especie_cultivo ORDER BY espc_id LIMIT 1")
    lote_id = _scalar(
        bind, "SELECT lote_id FROM sigat.lote WHERE pred_id=:p AND lote_codigo='LQA-01'", {"p": pred_id}
    )
    if lote_id is None:
        lote_id = _scalar(
            bind,
            """
INSERT INTO sigat.lote (lote_codigo, lote_descripcion, lote_area, pred_id, espc_id, lote_fecha_registro, lote_tecnico_registro_id)
VALUES ('LQA-01','Lote QA 01',1.0,:p,:e,current_date,:t)
RETURNING lote_id
""",
            {"p": pred_id, "e": int(espc_id) if espc_id else None, "t": tecn_id},
        )
    lote_id = int(lote_id)

    for uname in ("tecnico.qa", "agronomo.qa"):
        existe = _scalar(
            bind,
            "SELECT usup_id FROM sigat.usuario_predio WHERE usua_id=:u AND pred_id=:p AND usup_hasta IS NULL LIMIT 1",
            {"u": ids[uname], "p": pred_id},
        )
        if existe is None:
            bind.execute(
                text(
                    "INSERT INTO sigat.usuario_predio (usua_id, pred_id, usup_asignado_por) VALUES (:u,:p,:a)"
                ),
                {"u": ids[uname], "p": pred_id, "a": ids["admin.qa"]},
            )

    tram_id = _scalar(bind, "SELECT tram_id FROM sigat.trampa WHERE tram_codigo='73001-0001-1'")
    if tram_id is None:
        tipt_id = _scalar(
            bind,
            "SELECT tipt_id FROM sigat.tipo_trampa WHERE lower(tipt_descripcion)='jackson' ORDER BY tipt_id LIMIT 1",
        )
        atra_id = _scalar(bind, "SELECT atra_id FROM sigat.atrayente ORDER BY atra_id LIMIT 1")
        esta_id = _scalar(bind, "SELECT esta_id FROM sigat.estado_registro WHERE esta_descripcion='activo'")
        if not (tipt_id and atra_id and esta_id):
            raise RuntimeError(
                "Faltan catálogos base para crear trampa QA (tipo_trampa/atrayente/estado_registro)."
            )
        tram_id = _scalar(
            bind,
            """
INSERT INTO sigat.trampa
  (tram_codigo, tipt_id, atra_id, esta_id, tram_fecha_registro, tram_fecha_estado, tram_tecnico_registro_id, tram_tecnico_estado_id)
VALUES ('73001-0001-1',:tt,:at,:es,current_date,current_date,:tec,:tec)
RETURNING tram_id
""",
            {"tt": int(tipt_id), "at": int(atra_id), "es": int(esta_id), "tec": tecn_id},
        )
    tram_id = int(tram_id)

    ubic = _scalar(
        bind,
        "SELECT ubic_id FROM sigat.ubicacion_trampa WHERE tram_id=:t AND pred_id=:p AND lote_id=:l AND ubic_fecha_fin IS NULL LIMIT 1",
        {"t": tram_id, "p": pred_id, "l": lote_id},
    )
    if ubic is None:
        vigi_id = _scalar(bind, "SELECT vigi_id FROM sigat.vigilancia ORDER BY vigi_id LIMIT 1")
        if vigi_id is None:
            vigi_id = _scalar(
                bind,
                "INSERT INTO sigat.vigilancia (vigi_descripcion, vigi_codigo) VALUES ('QA vigilancia', 99) RETURNING vigi_id",
            )
        bind.execute(
            text(
                """
INSERT INTO sigat.ubicacion_trampa
  (tram_id, pred_id, lote_id, ubic_fecha, tecn_id, vigi_id, ubic_long, ubic_lat, ubic_referencia, ubic_origen)
VALUES (:t,:p,:l,current_date,:tec,:v,-75.20000,4.33000,'Punto QA de prueba','operacion')
"""
            ),
            {"t": tram_id, "p": pred_id, "l": lote_id, "tec": tecn_id, "v": int(vigi_id)},
        )

    # planificación: una actividad para técnico exige (trigger fn_planificacion_valida)
    # 1) planificación del agrónomo dirigida al productor con el lote, 2) aprobada por el productor
    # y 3) actividad del agrónomo para el técnico con plan_id_origen apuntando a esa origen.
    _asegurar_planificacion_qa(
        bind,
        agronomo_id=ids["agronomo.qa"],
        tecnico_id=ids["tecnico.qa"],
        productor_id=ids["productor.qa"],
        lote_id=lote_id,
    )
    print(
        "0016 semilla QA: aplicada (idempotente). Usuarios QA: admin.qa/agronomo.qa/tecnico.qa/productor.qa"
    )


def downgrade() -> None:
    # No se borran datos QA: pueden tener actividad asociada y no se distinguen con seguridad.
    pass
