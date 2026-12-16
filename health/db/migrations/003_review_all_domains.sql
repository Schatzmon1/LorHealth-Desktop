-- =====================================================================
-- Migration 003 — the review queue covers every domain, not just three.
--
-- §6.2 says extracted values stay proposals until confirmed. That has to be
-- true for every table that can receive an extracted value, or the queue is a
-- half-truth: conditions and procedures arriving from a document would be
-- counted in reports with no one having accepted them.
--
-- A view rebuild only — no table is touched, so no data can be lost.
-- =====================================================================

DROP VIEW IF EXISTS v_review_queue;

CREATE VIEW v_review_queue AS
-- 1. measurements read from a document
SELECT 'measurement' AS record_table, m.measurement_id AS record_id,
       m.analyte AS label, m.value_num AS value, m.unit, m.document_id,
       d.title AS doc_title, e.local_date AS seen_on,
       m.verification_status
  FROM measurement m
  JOIN health_event e ON e.event_id = m.event_id
  LEFT JOIN document d ON d.document_id = m.document_id
 WHERE m.verification_status = 'unverified' AND e.deleted_at_utc IS NULL

UNION ALL
-- 2. food items from a photo, label or AI proposal
SELECT 'meal_item', mi.meal_item_id, mi.food_name_snapshot, mi.quantity, mi.unit,
       NULL, NULL, e.local_date, mi.verification_status
  FROM meal_item mi
  JOIN health_event e ON e.event_id = mi.event_id
 WHERE mi.verification_status = 'unverified'
   AND mi.voided_at_utc IS NULL AND e.deleted_at_utc IS NULL

UNION ALL
-- 3. document text waiting for a read-through
SELECT 'document', d.document_id, d.title, NULL, NULL, d.document_id, d.title,
       coalesce(d.doc_date, substr(d.created_at_utc, 1, 10)), 'unverified'
  FROM document d
 WHERE d.extraction_state = 'extracted' AND d.verified_at_utc IS NULL
   AND d.deleted_at_utc IS NULL

UNION ALL
-- 4. conditions documented in a report, not yet accepted
SELECT 'condition', c.condition_id, c.name, NULL, NULL, c.document_id, d.title,
       coalesce(c.onset_date, substr(c.created_at_utc, 1, 10)),
       c.verification_status
  FROM condition c
  LEFT JOIN document d ON d.document_id = c.document_id
 WHERE c.verification_status = 'unverified' AND c.deleted_at_utc IS NULL

UNION ALL
-- 5. procedures documented in a report
SELECT 'procedure', p.procedure_id, p.name, NULL, NULL, p.document_id, d.title,
       e.local_date, p.verification_status
  FROM procedure p
  JOIN health_event e ON e.event_id = p.event_id
  LEFT JOIN document d ON d.document_id = p.document_id
 WHERE p.verification_status = 'unverified'
   AND p.deleted_at_utc IS NULL AND e.deleted_at_utc IS NULL

UNION ALL
-- 6. activity from a device or file — the event carries the status here,
--    because a session's own row has no verification concept
SELECT 'activity_session', a.activity_id,
       a.activity_type || coalesce(' · ' || a.duration_minutes || ' min', ''),
       a.duration_minutes, 'min', NULL, NULL, e.local_date, e.verification_status
  FROM activity_session a
  JOIN health_event e ON e.event_id = a.event_id
 WHERE e.verification_status = 'unverified'
   AND a.deleted_at_utc IS NULL AND e.deleted_at_utc IS NULL

UNION ALL
-- 7. sleep from a device or file
SELECT 'sleep_record', s.sleep_id, 'Night ending ' || coalesce(s.wake_local_date,
       e.local_date), s.minutes_asleep, 'min', NULL, NULL,
       coalesce(s.wake_local_date, e.local_date), e.verification_status
  FROM sleep_record s
  JOIN health_event e ON e.event_id = s.event_id
 WHERE e.verification_status = 'unverified'
   AND s.deleted_at_utc IS NULL AND e.deleted_at_utc IS NULL;
