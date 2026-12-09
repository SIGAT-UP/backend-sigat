"""Escenario de trampeo excluyente para un valor de MTD.

Qué hace: ejecuta ``bd/sql/24_funciones_mtd_escenario.sql``, que SOLO AGREGA la función pura
``sigat.fn_escenario_mtd(mtd)``. No crea ni modifica tablas, columnas, restricciones, índices, vistas ni
datos. Es idempotente (``CREATE OR REPLACE``): una base instalada con ``00_instalar_todo.sql`` queda igual.

Aplica la decisión del Owner del 2026-11-24 sobre escenarios excluyentes (desigualdades de la ET §2.1.1
sobre el catálogo ``escenario_trampeo``; 1,0 es Supresión). La precisión del MTD es la institucional
(``indice_mtd.indi_valor``, 6 decimales, y el motor de ``registro.mtd``): esta revisión no la redefine.
Versiones anteriores de esta revisión, nunca publicadas, agregaban ``fn_mtd_truncado`` (4 decimales) y
``fn_dias_exposicion``; se retiraron por ser incompatibles con la regla oficial. No escribe ``indice_mtd``.

Se aplica sobre la 0014 (ampliación de v_planificacion, F4/F5).

``downgrade`` elimina SOLO la función que crea esta revisión (y, si existieran en una base temporal de
desarrollo creada con la versión anterior, las dos funciones retiradas).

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
