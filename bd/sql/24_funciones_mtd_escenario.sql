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
-- Qué NO hace: no calcula D ni escribe indice_mtd (los límites de D siguen pendientes del Owner, CT-05; el
-- motor que guarda indice_mtd es de los módulos registro/sincronización), ni cambia las vistas existentes.
-- =====================================================================
SET search_path = sigat, public;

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
