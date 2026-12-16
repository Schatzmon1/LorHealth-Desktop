-- =====================================================================
-- Migration 004 — nothing counts until it is confirmed.
--
-- The review queue (003) listed unverified rows, but the aggregates did not
-- check verification at all: an unverified or REJECTED meal item still added
-- to the daily totals, and device activity/sleep the user rejected still filled
-- the report. Every aggregate now counts confirmed rows only; history views
-- drop rejected rows and keep unverified ones (the report marks those †).
-- Dose slots withdrawn by a regimen change (soft-deleted events) stop counting
-- as pending.
--
-- Views only — no table is touched, so no data can be lost.
-- =====================================================================

DROP VIEW IF EXISTS v_daily_nutrient_totals;
DROP VIEW IF EXISTS v_unit_mismatch;
DROP VIEW IF EXISTS v_meal_item_nutrient;

CREATE VIEW v_meal_item_nutrient AS
SELECT
    mi.meal_item_id, mi.event_id, e.local_date, mi.food_name_snapshot, mi.grams,
    j.key                                                       AS nutrient_code,
    CAST(json_extract(j.value, '$.amt') AS REAL)                AS amount,
    json_extract(j.value, '$.unit')                             AS unit,
    json_extract(j.value, '$.basis')                            AS value_basis,
    json_extract(j.value, '$.ref')                              AS value_source
FROM meal_item mi
JOIN health_event e ON e.event_id = mi.event_id
JOIN json_each(mi.nutrients_json) j
WHERE mi.voided_at_utc IS NULL AND e.deleted_at_utc IS NULL
  AND mi.verification_status = 'confirmed'
  AND e.verification_status = 'confirmed';

CREATE VIEW v_daily_nutrient_totals AS
SELECT
    n.local_date,
    n.nutrient_code,
    nd.display_name,
    nd.canonical_unit                                            AS unit,
    SUM(n.amount)                                                AS total_amount,
    COUNT(*)                                                     AS contributing_item_values,
    COUNT(DISTINCT n.event_id)                                   AS contributing_meals
FROM v_meal_item_nutrient n
JOIN nutrient nd ON nd.nutrient_code = n.nutrient_code
WHERE n.amount IS NOT NULL AND n.unit = nd.canonical_unit
GROUP BY n.local_date, n.nutrient_code;

CREATE VIEW v_unit_mismatch AS
SELECT n.*, nd.canonical_unit AS expected_unit
FROM v_meal_item_nutrient n
JOIN nutrient nd ON nd.nutrient_code = n.nutrient_code
WHERE n.amount IS NOT NULL AND n.unit <> nd.canonical_unit;

DROP VIEW IF EXISTS v_activity_daily;
CREATE VIEW v_activity_daily AS
SELECT e.local_date,
       COUNT(*)                                        AS sessions,
       SUM(a.duration_minutes)                         AS minutes_recorded,
       COUNT(a.duration_minutes)                       AS sessions_with_duration,
       SUM(a.steps)                                    AS steps_recorded
  FROM activity_session a JOIN health_event e ON e.event_id = a.event_id
 WHERE a.deleted_at_utc IS NULL AND e.deleted_at_utc IS NULL
   AND e.verification_status = 'confirmed'
 GROUP BY e.local_date;

DROP VIEW IF EXISTS v_sleep_daily;
CREATE VIEW v_sleep_daily AS
SELECT coalesce(s.wake_local_date, e.local_date) AS wake_date,
       COUNT(*)                                   AS nights,
       SUM(s.minutes_asleep)                      AS minutes_asleep_recorded,
       COUNT(s.minutes_asleep)                    AS nights_with_duration,
       AVG(s.quality)                             AS avg_quality
  FROM sleep_record s JOIN health_event e ON e.event_id = s.event_id
 WHERE s.deleted_at_utc IS NULL AND e.deleted_at_utc IS NULL AND s.sleep_kind = 'night'
   AND e.verification_status = 'confirmed'
 GROUP BY coalesce(s.wake_local_date, e.local_date);

DROP VIEW IF EXISTS v_clinical_history;
CREATE VIEW v_clinical_history AS
SELECT 'condition' AS kind, c.condition_id AS record_id, c.name AS label,
       c.onset_date AS sort_date, c.status AS state, c.provider, c.facility,
       c.document_id, c.verification_status
  FROM condition c
 WHERE c.deleted_at_utc IS NULL AND c.verification_status <> 'rejected'
UNION ALL
SELECT 'procedure', p.procedure_id, p.name,
       e.local_date, p.category, p.provider, p.facility,
       p.document_id, p.verification_status
  FROM procedure p JOIN health_event e ON e.event_id = p.event_id
 WHERE p.deleted_at_utc IS NULL AND e.deleted_at_utc IS NULL
   AND p.verification_status <> 'rejected';

DROP VIEW IF EXISTS v_dose_pending;
CREATE VIEW v_dose_pending AS
SELECT d.dose_event_id, d.scheduled_local_date, d.scheduled_local_time, d.status,
       s.name AS substance_name, r.dose_amount, r.dose_unit
FROM dose_event d
JOIN health_event e ON e.event_id = d.event_id
JOIN regimen r   ON r.regimen_id = d.regimen_id
JOIN substance s ON s.substance_id = r.substance_id
WHERE d.status = 'scheduled' AND e.deleted_at_utc IS NULL;
