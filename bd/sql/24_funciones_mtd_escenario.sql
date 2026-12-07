-- =====================================================================
-- SIGAT — 24. Escenario de trampeo excluyente para un valor de MTD (revisión 0015)
-- Necesita: 01 a 23. Idempotente (CREATE OR REPLACE). Solo agrega UNA función pura: no crea ni modifica
-- tablas, columnas, restricciones, índices, vistas ni datos.
--
-- Precisión del MTD: la INSTITUCIONAL, ya fusionada en develop y no se redefine aquí.
--   * indice_mtd.indi_valor = round(moscas / (trampas × D), 6), columna generada numeric(14,6).
--   * El motor (sigat_api.modules.registro.mtd) calcula el mismo valor con ROUND_HALF_UP a 6 decimales,
--     lo compara con el umbral del programa (valor >= umbral -> no apto) y define D como el promedio de
--     los intervalos entre lecturas.
--   Las versiones anteriores de esta revisión (no publicadas) agregaban fn_mtd_truncado (4 decimales) y
--   fn_dias_exposicion (D = fin - inicio); se retiraron para no introducir una segunda precisión ni una
--   segunda definición de D incompatibles con la oficial.
--
-- Escenarios EXCLUYENTES (decisión del Owner 2026-11-24). fn_escenario_mtd aplica las desigualdades de la
-- ET §2.1.1 al catálogo escenario_trampeo, sin agregar límites propios:
--   MTD = 0  -> el escenario con desde = hasta = 0
--   MTD > 0  -> desde < MTD <= hasta (hasta nulo = sin techo)
-- Con el catálogo provisional (P-02): 0 -> Exclusión; 0 < MTD <= 0,1 -> Erradicación;
-- 0,1 < MTD <= 1,0 -> Supresión (1,0 es Supresión, decisión del Owner); MTD > 1,0 -> Área infestada.
-- Si el catálogo no deja exactamente un escenario para el valor, devuelve NULL (no elige uno).
-- Se usa con el valor oficial (indi_valor, 6 decimales): funciona con cualquier precisión.
--
-- Qué NO hace: no escribe indice_mtd.esce_id. Asignar el escenario al guardar el índice corresponde al
-- motor del MTD (módulo registro); esta función queda disponible para hacerlo con la regla excluyente.
-- =====================================================================
SET search_path = sigat, public;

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
  'Escenario de trampeo de un MTD (usar el valor oficial indi_valor, 6 decimales) con intervalos excluyentes (ET §2.1.1): 0 -> escenario [0,0]; si no, desde < MTD <= hasta (hasta nulo = sin techo). NULL si el catálogo no deja exactamente uno.';
