-- =====================================================================
-- SIGAT — 24. Reglas del MTD: cuatro decimales por truncamiento y escenario excluyente (revisión 0015)
-- Necesita: 01 a 23. Idempotente (CREATE OR REPLACE). Solo agrega dos funciones puras: no crea ni modifica
-- tablas, columnas, restricciones, índices, vistas ni datos.
--
-- Decisiones del Owner (2026-11-24):
--   * El MTD se presenta con CUATRO decimales por TRUNCAMIENTO, no por redondeo. fn_mtd_truncado lo calcula
--     desde los componentes (moscas / (trampas × días)), no desde indice_mtd.indi_valor: esa columna ya
--     está redondeada a 6 decimales y truncarla podría dar otro dígito (0,09999996 -> 0,100000 -> 0,1000
--     en lugar de 0,0999).
--   * Los escenarios son EXCLUYENTES. fn_escenario_mtd aplica las desigualdades de la ET §2.1.1 al catálogo
--     escenario_trampeo, sin agregar límites propios:
--       MTD = 0  -> el escenario con desde = hasta = 0
--       MTD > 0  -> desde < MTD <= hasta (hasta nulo = sin techo)
--     Con el catálogo provisional (P-02): 0 -> Exclusión; 0 < MTD <= 0,1 -> Erradicación;
--     0,1 < MTD <= 1,0 -> Supresión (1,0 es Supresión, decisión del Owner); MTD > 1,0 -> Área infestada.
--     Si el catálogo no deja exactamente un escenario para el valor, devuelve NULL (no elige uno).
--
--   * D son días CALENDARIO y se cuentan como diferencia de fechas (decisión del Owner, resuelve CT-05):
--     D = peri_fin - peri_inicio, sin sumar 1 (del 1 al 7 de marzo: 6 días). fn_dias_exposicion devuelve
--     NULL si falta una fecha o si el fin es anterior al inicio (la tabla ya lo impide con
--     periodo_trampeo_rango_valido). Un periodo de un solo día da D = 0 y entonces no hay MTD.
--
-- Qué NO hace: no escribe indice_mtd (el motor que lo guarda es de los módulos registro/sincronización), no
-- define qué lecturas o trampas entran en M y T, ni cambia las vistas existentes.
-- =====================================================================
SET search_path = sigat, public;

CREATE OR REPLACE FUNCTION sigat.fn_dias_exposicion(p_inicio date, p_fin date)
RETURNS integer LANGUAGE sql IMMUTABLE SET search_path = sigat, public AS $$
  SELECT CASE WHEN p_fin >= p_inicio THEN p_fin - p_inicio END
$$;
COMMENT ON FUNCTION sigat.fn_dias_exposicion(date, date) IS
  'D del MTD: días calendario entre el inicio y el fin del periodo, sin sumar 1 (decisión del Owner: del 1 al 7 de marzo = 6). NULL si falta una fecha o el fin es anterior al inicio.';

CREATE OR REPLACE FUNCTION sigat.fn_mtd_truncado(p_moscas integer, p_trampas integer, p_dias numeric)
RETURNS numeric LANGUAGE sql IMMUTABLE SET search_path = sigat, public AS $$
  SELECT trunc(p_moscas::numeric / NULLIF(p_trampas * p_dias, 0), 4)
$$;
COMMENT ON FUNCTION sigat.fn_mtd_truncado(integer, integer, numeric) IS
  'MTD = moscas / (trampas × días) truncado a 4 decimales (decisión del Owner). NULL si trampas × días = 0.';

CREATE OR REPLACE FUNCTION sigat.fn_escenario_mtd(p_mtd numeric)
RETURNS integer LANGUAGE sql STABLE SET search_path = sigat, public AS $$
  SELECT CASE WHEN count(*) = 1 THEN min(e.esce_id) END
    FROM sigat.escenario_trampeo e
   WHERE p_mtd IS NOT NULL
     AND (   (p_mtd = 0 AND e.esce_mtd_desde_defecto = 0 AND e.esce_mtd_hasta_defecto = 0)
          OR (p_mtd > 0 AND p_mtd > e.esce_mtd_desde_defecto
                        AND (e.esce_mtd_hasta_defecto IS NULL OR p_mtd <= e.esce_mtd_hasta_defecto)))
$$;
COMMENT ON FUNCTION sigat.fn_escenario_mtd(numeric) IS
  'Escenario de trampeo de un MTD con intervalos excluyentes (ET §2.1.1): 0 -> escenario [0,0]; si no, desde < MTD <= hasta (hasta nulo = sin techo). NULL si el catálogo no deja exactamente uno.';
