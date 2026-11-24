"""Reglas del MTD: días de exposición, cuatro decimales por truncamiento y escenario excluyente.

Qué hace: ejecuta ``bd/sql/24_funciones_mtd_escenario.sql``, que SOLO AGREGA tres funciones puras,
``sigat.fn_dias_exposicion(inicio, fin)``, ``sigat.fn_mtd_truncado(moscas, trampas, dias)`` y
``sigat.fn_escenario_mtd(mtd)``. No crea ni modifica
tablas, columnas, restricciones, índices, vistas ni datos. Es idempotente (``CREATE OR REPLACE``): una base
instalada con ``00_instalar_todo.sql`` queda igual.

Aplica las decisiones del Owner del 2026-11-24: D en días calendario como diferencia de fechas
(``peri_fin - peri_inicio``, sin sumar 1), cuatro decimales por truncamiento (calculado desde los
componentes) y escenarios excluyentes con las desigualdades de la ET §2.1.1 sobre el catálogo
``escenario_trampeo`` (1,0 es Supresión). No escribe ``indice_mtd``.

Se aplica sobre la 0014 (ampliación de v_planificacion, F4/F5).

``downgrade`` elimina SOLO las tres funciones que crea esta revisión.

Revisión: 0015
"""

from pathlib import Path

from alembic import op
from sqlalchemy.util import await_only

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

ARCHIVO = Path(__file__).resolve().parents[2] / "bd" / "sql" / "24_funciones_mtd_escenario.sql"


def upgrade() -> None:
    crudo = op.get_bind().connection.driver_connection
    await_only(crudo.execute(ARCHIVO.read_text(encoding="utf-8")))  # type: ignore[union-attr]


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS sigat.fn_escenario_mtd(numeric)")
    op.execute("DROP FUNCTION IF EXISTS sigat.fn_mtd_truncado(integer, integer, numeric)")
    op.execute("DROP FUNCTION IF EXISTS sigat.fn_dias_exposicion(date, date)")
