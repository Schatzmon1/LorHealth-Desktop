-- =====================================================================
-- Personal Health & Nutrition Platform — §7 replacement schema
-- SQLite 3.39+ (STRICT tables, JSON1). Target: migration 001 (v1 spine).
--
-- TWELVE TABLES:
--   1  profile           local profile, settings, module toggles
--   2  health_event      timeline spine (the only table with a timestamp contract)
--   3  provenance        append-only field-level provenance AND audit journal
--   4  nutrient          nutrient definitions (canonical units, priority flags)
--   5  food              catalog foods, custom foods, label-derived foods
--   6  meal_item         one logged food occurrence, NUTRIENTS FROZEN AT WRITE
--   7  substance         medications AND supplements (kind discriminator)
--   8  regimen           dated versions of dose/schedule (never overwritten)
--   9  dose_event        scheduled vs actually-taken, distinct on purpose
--  10  symptom_event     episode, severity, location, course
--  11  measurement       lab results AND vitals (reported unit preserved)
--  12  document          original file + extraction state + OCR text
--
-- RULES BAKED IN (the ones the spec asked for in prose):
--   * Snapshot-on-logging  — meal_item nutrient vectors are immutable (trigger).
--   * Field-level provenance — one provenance row per field per change; current
--     state via v_current_provenance, full history retained forever.
--   * No polymorphic FK    — detail rows point at health_event with a real FK;
--     a trigger enforces that event_type matches the detail table.
--   * Missing != zero       — no NOT NULL DEFAULT 0 on any measured quantity.
--   * Units never mixed     — reported unit kept verbatim; aggregates only over
--     rows whose unit equals the nutrient's canonical unit; mismatches surface
--     in v_unit_mismatch instead of being silently dropped.
--   * Reference ranges never converted — CHECK (ref_unit IS NULL OR ref_unit = unit).
--   * Soft delete only      — hard DELETE blocked by trigger on the spine and
--     all clinical detail tables.
--   * DST-safe schedules    — recurring times are local wall-clock + tz name;
--     UTC instants are derived per occurrence, never stored as the schedule.
--
-- DEFERRED to migration 002/003 (additive, no rewrite of existing rows):
--   condition/procedure (clinical_fact), recipe_item, symptom catalog,
--   lab_test definitions, activity/sleep, reproductive health, analysis_run,
--   reminders, document_fts (see OPTIONAL section at the end of this file).
-- =====================================================================

PRAGMA foreign_keys = ON;
PRAGMA user_version = 1;

-- ---------------------------------------------------------------------
-- 1. profile — single local user. Enforced singleton via CHECK.
-- ---------------------------------------------------------------------
CREATE TABLE profile (
    profile_id          INTEGER PRIMARY KEY CHECK (profile_id = 1),
    display_name        TEXT,
    birth_year          INTEGER CHECK (birth_year IS NULL OR birth_year BETWEEN 1900 AND 2100),
    sex_at_birth        TEXT CHECK (sex_at_birth IS NULL OR sex_at_birth IN ('female','male','intersex','unknown')),
    height_cm           REAL CHECK (height_cm IS NULL OR height_cm BETWEEN 30 AND 260),
    unit_system         TEXT NOT NULL DEFAULT 'metric' CHECK (unit_system IN ('metric','imperial')),
    -- Free-form preferences (color theme, severity labels, nutrient tile order...)
    settings_json       TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(settings_json)),
    -- Module toggles. Sensitive modules default OFF (spec §4.1 safe defaults).
    modules_json        TEXT NOT NULL DEFAULT '{"womens_health": false}'
                            CHECK (json_valid(modules_json)),
    clinician_note      TEXT,
    disclaimer_ack_at   TEXT,
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
) STRICT;

-- ---------------------------------------------------------------------
-- 2. health_event — the timeline spine.
--    Detail tables own their typed fields and reference this row.
--    NO linked_record_type/id here: that polymorphic soft key was the
--    weakest part of the original §7 and is replaced by real FKs.
-- ---------------------------------------------------------------------
CREATE TABLE health_event (
    event_id            INTEGER PRIMARY KEY,
    event_type          TEXT NOT NULL CHECK (event_type IN (
                            -- implemented in v1
                            'meal','dose','symptom','measurement','document','note',
                            -- reserved: values exist now so adding a module in 002
                            -- does not require rebuilding this table
                            'clinical_fact','activity','sleep','reproductive')),
    event_subtype       TEXT,                    -- e.g. 'breakfast', 'imaging'
    -- Instant in UTC. Local wall clock kept alongside: DST and travel need both.
    occurred_at_utc     TEXT NOT NULL CHECK (datetime(occurred_at_utc) IS NOT NULL),
    ended_at_utc        TEXT CHECK (ended_at_utc IS NULL OR datetime(ended_at_utc) IS NOT NULL),
    tz_offset_minutes   INTEGER CHECK (tz_offset_minutes IS NULL OR tz_offset_minutes BETWEEN -840 AND 840),
    tz_name             TEXT,                    -- IANA name, e.g. 'America/Chicago'
    local_date          TEXT NOT NULL CHECK (date(local_date) IS NOT NULL),
    local_time          TEXT CHECK (local_time IS NULL OR time(local_time) IS NOT NULL),
    source_type         TEXT NOT NULL DEFAULT 'user_entered'
                            CHECK (source_type IN ('user_entered','file_import','ocr',
                                                   'ai_proposal','device','reference_db','calculated')),
    verification_status TEXT NOT NULL DEFAULT 'confirmed'
                            CHECK (verification_status IN ('confirmed','unverified','rejected')),
    notes               TEXT,
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    deleted_at_utc      TEXT,
    CHECK (ended_at_utc IS NULL OR ended_at_utc >= occurred_at_utc)
) STRICT;

CREATE INDEX ix_event_date      ON health_event(local_date, event_type);
CREATE INDEX ix_event_type_time ON health_event(event_type, occurred_at_utc);
CREATE INDEX ix_event_open      ON health_event(local_date) WHERE deleted_at_utc IS NULL;

-- ---------------------------------------------------------------------
-- 3. provenance — append-only. Serves BOTH field-level provenance (§9.2)
--    AND the audit log (§7.3). One row = one assertion about one field.
--    Current state of a field = latest row (see v_current_provenance).
--    record_table is a closed vocabulary, not a real FK: this table must be
--    able to describe deleted-by-soft-delete rows and pre-existing legacy data.
-- ---------------------------------------------------------------------
CREATE TABLE provenance (
    provenance_id       INTEGER PRIMARY KEY,
    record_table        TEXT NOT NULL CHECK (record_table IN (
                            'profile','health_event','food','meal_item','substance',
                            'regimen','dose_event','symptom_event','measurement','document')),
    record_id           INTEGER NOT NULL,
    field               TEXT NOT NULL,           -- '*' = record-level assertion
    change_type         TEXT NOT NULL CHECK (change_type IN (
                            'origin','correction','verification','rejection','deletion')),
    source_type         TEXT NOT NULL CHECK (source_type IN (
                            'user_entered','file_import','ocr','ai_proposal','device',
                            'reference_db','calculated','migration')),
    -- Where exactly: 'document:12 p.3', 'FDC:173944@2026-10', 'model:gpt-x@2026-11-02'
    source_ref          TEXT,
    confidence          REAL CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    value_before_json   TEXT CHECK (value_before_json IS NULL OR json_valid(value_before_json)),
    value_after_json    TEXT CHECK (value_after_json IS NULL OR json_valid(value_after_json)),
    actor               TEXT,                    -- 'local_user' or a provider/facility name
    recorded_at_utc     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    note                TEXT
) STRICT;

CREATE INDEX ix_prov_record ON provenance(record_table, record_id, field, recorded_at_utc DESC);
CREATE INDEX ix_prov_source ON provenance(source_type, recorded_at_utc);

-- ---------------------------------------------------------------------
-- 4. nutrient — definitions. Extensible rows, canonical units.
--    Adding a nutrient is an INSERT, never a schema change.
-- ---------------------------------------------------------------------
CREATE TABLE nutrient (
    nutrient_code       TEXT PRIMARY KEY,        -- stable code, never localized
    display_name        TEXT NOT NULL,
    canonical_unit      TEXT NOT NULL,           -- 'kcal','g','mg','mcg','mL','IU'
    category            TEXT CHECK (category IN ('energy','macro','mineral','vitamin','other')),
    default_priority    INTEGER NOT NULL DEFAULT 0 CHECK (default_priority IN (0,1)),
    data_quality_note   TEXT,                    -- e.g. oxalate's source problem
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
) STRICT;

INSERT INTO nutrient (nutrient_code, display_name, canonical_unit, category, default_priority, data_quality_note) VALUES
 ('energy_kcal',    'Energy',              'kcal', 'energy',  1, NULL),
 ('protein_g',      'Protein',             'g',    'macro',   1, NULL),
 ('carb_g',         'Total carbohydrate',  'g',    'macro',   1, NULL),
 ('fat_g',          'Total fat',           'g',    'macro',   1, NULL),
 ('sat_fat_g',      'Saturated fat',       'g',    'macro',   0, NULL),
 ('fiber_g',        'Fiber',               'g',    'macro',   1, NULL),
 ('sugar_g',        'Total sugars',        'g',    'macro',   0, NULL),
 ('added_sugar_g',  'Added sugars',        'g',    'macro',   0, NULL),
 ('sodium_mg',      'Sodium',              'mg',   'mineral', 1, NULL),
 ('cholesterol_mg', 'Cholesterol',         'mg',   'other',   0, NULL),
 ('calcium_mg',     'Calcium',             'mg',   'mineral', 1, NULL),
 ('potassium_mg',   'Potassium',           'mg',   'mineral', 1, NULL),
 ('phosphorus_mg',  'Phosphorus',          'mg',   'mineral', 1, NULL),
 ('magnesium_mg',   'Magnesium',           'mg',   'mineral', 0, NULL),
 ('oxalate_mg',     'Oxalate',             'mg',   'other',   0,
     'Not a standard FoodData Central nutrient. Published values trace to the 1984 USDA handbook and university assays with large cultivar variance; treat per-food values as low confidence.'),
 ('fluid_ml',       'Fluid',               'mL',   'other',   1, NULL);

-- ---------------------------------------------------------------------
-- 5. food — catalog. nutrients_json is per basis_amount/basis_unit and
--    MUTABLE (reference data may be corrected). Never read by history:
--    meal_item freezes its own copy.
-- ---------------------------------------------------------------------
CREATE TABLE food (
    food_id             INTEGER PRIMARY KEY,
    kind                TEXT NOT NULL DEFAULT 'custom'
                            CHECK (kind IN ('custom','fdc_foundation','fdc_sr_legacy',
                                            'fdc_branded','label','recipe')),
    name                TEXT NOT NULL,
    brand               TEXT,
    -- Upstream identity and the version we actually read. Never assume the
    -- remote record still says what it said when the user logged it.
    source_code         TEXT,                    -- 'FDC:173944'
    source_version      TEXT,                    -- release id or retrieval date
    source_retrieved_at TEXT,
    basis_amount        REAL NOT NULL DEFAULT 100 CHECK (basis_amount > 0),
    basis_unit          TEXT NOT NULL DEFAULT 'g' CHECK (basis_unit IN ('g','mL','serving')),
    -- {"sodium_mg":{"amt":36,"unit":"mg","basis":"db"},"protein_g":{...}}
    nutrients_json      TEXT NOT NULL DEFAULT '{}'
                            CHECK (json_valid(nutrients_json) AND json_type(nutrients_json) = 'object'),
    -- [{"label":"1 cup","grams":245},{"label":"1 tub","grams":170}]
    servings_json       TEXT NOT NULL DEFAULT '[]'
                            CHECK (json_valid(servings_json) AND json_type(servings_json) = 'array'),
    is_favorite         INTEGER NOT NULL DEFAULT 0 CHECK (is_favorite IN (0,1)),
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    deleted_at_utc      TEXT
) STRICT;

CREATE INDEX ix_food_name   ON food(name) WHERE deleted_at_utc IS NULL;
CREATE INDEX ix_food_source ON food(source_code);
CREATE UNIQUE INDEX ux_food_source ON food(source_code) WHERE source_code IS NOT NULL;

-- ---------------------------------------------------------------------
-- 6. meal_item — THE snapshot rule lives here.
--    nutrients_json is the frozen vector for what was eaten, with a basis
--    per value, copied at write time. It is never re-joined to food, so a
--    later catalog correction cannot rewrite history.
--    A meal itself is a health_event (event_type='meal').
-- ---------------------------------------------------------------------
CREATE TABLE meal_item (
    meal_item_id        INTEGER PRIMARY KEY,
    event_id            INTEGER NOT NULL REFERENCES health_event(event_id) ON DELETE RESTRICT,
    food_id             INTEGER REFERENCES food(food_id) ON DELETE SET NULL,  -- soft pointer only
    -- Frozen description: survives food deletion and catalog renames.
    food_name_snapshot  TEXT NOT NULL,
    brand_snapshot      TEXT,
    quantity            REAL NOT NULL CHECK (quantity > 0),
    unit                TEXT NOT NULL,           -- 'g','mL','cup','slice','serving'
    grams               REAL CHECK (grams IS NULL OR grams > 0),
    nutrients_json      TEXT NOT NULL
                            CHECK (json_valid(nutrients_json) AND json_type(nutrients_json) = 'object'),
    -- {"FDC:173944@2026-10","label:photo-2026-11-10"} — human-readable trail
    snapshot_source     TEXT,
    snapshot_version    INTEGER NOT NULL DEFAULT 1 CHECK (snapshot_version >= 1),
    verification_status TEXT NOT NULL DEFAULT 'confirmed'
                            CHECK (verification_status IN ('confirmed','unverified','rejected')),
    voided_at_utc       TEXT,
    superseded_by_item_id INTEGER REFERENCES meal_item(meal_item_id) ON DELETE SET NULL,
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
) STRICT;

CREATE INDEX ix_item_event ON meal_item(event_id);
CREATE INDEX ix_item_food  ON meal_item(food_id);

-- ---------------------------------------------------------------------
-- 7. substance — medications AND supplements in ONE identity table.
--    They share every behaviour that matters (dose, schedule, versions,
--    interaction with symptoms). A separate supplement table would have
--    duplicated the entire regimen/dose/versioning stack.
-- ---------------------------------------------------------------------
CREATE TABLE substance (
    substance_id        INTEGER PRIMARY KEY,
    kind                TEXT NOT NULL CHECK (kind IN (
                            'prescription','otc','supplement','herbal','vitamin_mineral','other')),
    name                TEXT NOT NULL,
    generic_name        TEXT,
    strength            TEXT,                    -- '10 mg per tablet' as printed
    form                TEXT,                    -- tablet, capsule, liquid, patch, injection
    rxcui               TEXT,                    -- optional external identity
    status              TEXT NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active','paused','discontinued','historical')),
    discontinued_on     TEXT,
    prescriber          TEXT,
    pharmacy            TEXT,
    indication          TEXT,                    -- user-entered reason, optional
    notes               TEXT,
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    deleted_at_utc      TEXT,
    CHECK (status <> 'discontinued' OR discontinued_on IS NOT NULL)
) STRICT;

CREATE INDEX ix_substance_status ON substance(status) WHERE deleted_at_utc IS NULL;

-- ---------------------------------------------------------------------
-- 8. regimen — dated versions. A dose change INSERTS a new row and closes
--    the old one; nothing is ever overwritten. "What was I taking on X"
--    is a range query, not an archaeology exercise.
--    Schedule is LOCAL WALL CLOCK + tz name (DST-safe): 08:00 stays 08:00
--    across a DST change; the UTC instant is derived per occurrence.
-- ---------------------------------------------------------------------
CREATE TABLE regimen (
    regimen_id          INTEGER PRIMARY KEY,
    substance_id        INTEGER NOT NULL REFERENCES substance(substance_id) ON DELETE RESTRICT,
    dose_amount         REAL CHECK (dose_amount IS NULL OR dose_amount > 0),
    dose_unit           TEXT,                    -- 'mg','mcg','tablet','mL','IU','drop'
    route               TEXT,                    -- oral, topical, inhaled, injected...
    schedule_kind       TEXT NOT NULL CHECK (schedule_kind IN ('fixed_times','interval','prn')),
    times_local_json    TEXT
                            CHECK (times_local_json IS NULL OR
                                   (json_valid(times_local_json) AND json_type(times_local_json) = 'array')),
    interval_hours      REAL CHECK (interval_hours IS NULL OR interval_hours > 0),
    tz_name             TEXT,                    -- schedule's home timezone
    starts_on           TEXT NOT NULL CHECK (date(starts_on) IS NOT NULL),   -- local date
    ends_on             TEXT CHECK (ends_on IS NULL OR date(ends_on) IS NOT NULL),
    status              TEXT NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active','paused','discontinued','superseded')),
    superseded_by_regimen_id INTEGER REFERENCES regimen(regimen_id) ON DELETE RESTRICT,
    change_reason       TEXT,                    -- 'dose increased', 'prescriber change'
    prn_instructions    TEXT,                    -- verbatim as the user recorded them
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    CHECK (ends_on IS NULL OR ends_on >= starts_on),
    CHECK (schedule_kind <> 'fixed_times' OR times_local_json IS NOT NULL),
    CHECK (schedule_kind <> 'interval'    OR interval_hours IS NOT NULL),
    CHECK (schedule_kind <> 'prn'         OR prn_instructions IS NOT NULL)
) STRICT;

CREATE INDEX ix_regimen_substance ON regimen(substance_id, starts_on, ends_on);

-- ---------------------------------------------------------------------
-- 9. dose_event — scheduled vs actual, as different facts.
--    Status defaults to 'scheduled'. A dose can NEVER become 'taken'
--    without a taken_at_utc, and a 'scheduled' row can never carry one.
-- ---------------------------------------------------------------------
CREATE TABLE dose_event (
    dose_event_id       INTEGER PRIMARY KEY,
    event_id            INTEGER NOT NULL UNIQUE REFERENCES health_event(event_id) ON DELETE RESTRICT,
    regimen_id          INTEGER NOT NULL REFERENCES regimen(regimen_id) ON DELETE RESTRICT,
    -- Wall-clock slot this dose belongs to. NULL only for PRN doses.
    scheduled_local_date TEXT CHECK (scheduled_local_date IS NULL OR date(scheduled_local_date) IS NOT NULL),
    scheduled_local_time TEXT CHECK (scheduled_local_time IS NULL OR time(scheduled_local_time) IS NOT NULL),
    scheduled_at_utc    TEXT CHECK (scheduled_at_utc IS NULL OR datetime(scheduled_at_utc) IS NOT NULL),
    is_prn              INTEGER NOT NULL DEFAULT 0 CHECK (is_prn IN (0,1)),
    status              TEXT NOT NULL DEFAULT 'scheduled'
                            CHECK (status IN ('scheduled','taken','taken_late','skipped','unknown')),
    taken_at_utc        TEXT CHECK (taken_at_utc IS NULL OR datetime(taken_at_utc) IS NOT NULL),
    -- What was actually swallowed, when it differs from the regimen.
    amount_taken        REAL CHECK (amount_taken IS NULL OR amount_taken > 0),
    unit_taken          TEXT,
    skip_reason         TEXT,
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    CHECK (status NOT IN ('taken','taken_late') OR taken_at_utc IS NOT NULL),
    CHECK (status <> 'scheduled' OR taken_at_utc IS NULL),
    CHECK (status <> 'skipped'   OR taken_at_utc IS NULL),
    CHECK (is_prn = 1 OR (scheduled_local_date IS NOT NULL AND scheduled_local_time IS NOT NULL))
) STRICT;

CREATE INDEX ix_dose_regimen ON dose_event(regimen_id, scheduled_local_date);
CREATE INDEX ix_dose_open    ON dose_event(scheduled_local_date) WHERE status = 'scheduled';
-- One scheduled slot per regimen per wall-clock time: makes schedule
-- materialisation idempotent (safe to re-run after a crash or re-open).
CREATE UNIQUE INDEX ux_dose_slot ON dose_event(
    regimen_id, scheduled_local_date, scheduled_local_time)
    WHERE scheduled_local_date IS NOT NULL;

-- ---------------------------------------------------------------------
-- 10. symptom_event — an episode, not a diagnosis (spec §5.4).
-- ---------------------------------------------------------------------
CREATE TABLE symptom_event (
    symptom_event_id    INTEGER PRIMARY KEY,
    event_id            INTEGER NOT NULL UNIQUE REFERENCES health_event(event_id) ON DELETE RESTRICT,
    symptom_name        TEXT NOT NULL,           -- user's own words; catalog deferred
    category            TEXT,
    severity            INTEGER CHECK (severity IS NULL OR severity BETWEEN 0 AND 10),
    severity_labels_json TEXT CHECK (severity_labels_json IS NULL OR json_valid(severity_labels_json)),
    -- ["abdomen","lower_left"] or [{"region":"head","side":"left"}]
    body_regions_json   TEXT NOT NULL DEFAULT '[]'
                            CHECK (json_valid(body_regions_json) AND json_type(body_regions_json) = 'array'),
    quality             TEXT,                    -- sharp, dull, burning, pressure
    course              TEXT CHECK (course IS NULL OR course IN (
                            'improving','worsening','intermittent','unchanged','resolved','unknown')),
    resolved_at_utc     TEXT CHECK (resolved_at_utc IS NULL OR datetime(resolved_at_utc) IS NOT NULL),
    intervention_text   TEXT,                    -- what the user did about it
    response_text       TEXT,                    -- self-reported response
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
) STRICT;

CREATE INDEX ix_symptom_name ON symptom_event(symptom_name, event_id);

-- ---------------------------------------------------------------------
-- 11. measurement — lab results AND vitals. Same shape: one analyte,
--     one value, one unit, one reported reference range.
--     unit is what the source printed. canonical_* is the computed form.
--     ref_unit must equal unit: reference ranges are NEVER converted.
-- ---------------------------------------------------------------------
CREATE TABLE measurement (
    measurement_id      INTEGER PRIMARY KEY,
    event_id            INTEGER NOT NULL REFERENCES health_event(event_id) ON DELETE RESTRICT,
    kind                TEXT NOT NULL CHECK (kind IN ('lab','vital')),
    analyte             TEXT NOT NULL,           -- 'Creatinine', 'Systolic BP'
    analyte_code        TEXT,                    -- optional LOINC
    panel               TEXT,                    -- 'CMP', 'Lipid panel'
    value_num           REAL,
    value_text          TEXT,                    -- non-numeric results ('negative')
    unit                TEXT NOT NULL,
    canonical_value     REAL,
    canonical_unit      TEXT,
    ref_low             REAL,
    ref_high            REAL,
    ref_text            TEXT,                    -- '0.60-1.10' or '<5.7'
    ref_unit            TEXT,
    abnormal_flag       TEXT CHECK (abnormal_flag IS NULL OR abnormal_flag IN
                            ('L','H','LL','HH','N','A')),
    flag_source         TEXT CHECK (flag_source IS NULL OR flag_source IN ('reported','derived')),
    lab_name            TEXT,
    facility            TEXT,
    method_device       TEXT,
    specimen            TEXT,
    document_id         INTEGER REFERENCES document(document_id) ON DELETE RESTRICT,
    document_page       INTEGER,
    -- A value that arrived from OCR is unverified until the user confirms it.
    verification_status TEXT NOT NULL DEFAULT 'confirmed'
                            CHECK (verification_status IN ('confirmed','unverified','rejected')),
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    CHECK (value_num IS NOT NULL OR value_text IS NOT NULL),
    CHECK ((canonical_value IS NULL) = (canonical_unit IS NULL)),
    CHECK (ref_low IS NULL OR ref_high IS NULL OR ref_low <= ref_high),
    CHECK (ref_unit IS NULL OR ref_unit = unit),
    CHECK (ref_low IS NULL OR value_num IS NOT NULL OR value_text IS NULL)
) STRICT;

CREATE INDEX ix_meas_analyte ON measurement(analyte, event_id);
CREATE INDEX ix_meas_doc     ON measurement(document_id);

-- ---------------------------------------------------------------------
-- 12. document — the original file, always retained (spec §5.7).
--     sha256 UNIQUE makes re-import of the same PDF a no-op instead of a
--     duplicate (import idempotency, §14.3 'duplicate records').
--     ocr_text is stored here so search works before FTS is added in 002.
-- ---------------------------------------------------------------------
CREATE TABLE document (
    document_id         INTEGER PRIMARY KEY,
    event_id            INTEGER REFERENCES health_event(event_id) ON DELETE RESTRICT,
    kind                TEXT NOT NULL DEFAULT 'report'
                            CHECK (kind IN ('report','lab','imaging','note','discharge',
                                            'pathology','med_list','attachment','other')),
    title               TEXT NOT NULL,
    doc_date            TEXT CHECK (doc_date IS NULL OR date(doc_date) IS NOT NULL),
    provider            TEXT,
    facility            TEXT,
    file_name           TEXT NOT NULL,
    -- Path is RELATIVE to the app data directory: the DB stays portable.
    stored_relpath      TEXT NOT NULL,
    mime_type           TEXT,
    byte_size           INTEGER CHECK (byte_size IS NULL OR byte_size >= 0),
    page_count          INTEGER CHECK (page_count IS NULL OR page_count > 0),
    sha256              TEXT NOT NULL CHECK (length(sha256) = 64),
    ocr_text            TEXT,
    extraction_state    TEXT NOT NULL DEFAULT 'none'
                            CHECK (extraction_state IN ('none','queued','extracted','failed')),
    extraction_model    TEXT,                    -- provider/model + version, if external
    extracted_at_utc    TEXT,
    verified_at_utc     TEXT,
    notes               TEXT,
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    deleted_at_utc      TEXT,
    CHECK (extraction_state <> 'extracted' OR ocr_text IS NOT NULL)
) STRICT;

CREATE UNIQUE INDEX ux_doc_sha ON document(sha256);
CREATE INDEX ix_doc_date ON document(doc_date) WHERE deleted_at_utc IS NULL;

-- =====================================================================
-- TRIGGERS — the invariants that are not expressible as CHECKs
-- =====================================================================

-- (a) A detail row may only attach to an event of its own type.
--     This replaces the polymorphic linked_record_type/gravity of §7.2.
CREATE TRIGGER trg_meal_item_event_type
BEFORE INSERT ON meal_item FOR EACH ROW
WHEN (SELECT event_type FROM health_event WHERE event_id = NEW.event_id) IS NOT 'meal'
BEGIN
    SELECT RAISE(ABORT, 'meal_item requires health_event.event_type = meal');
END;

CREATE TRIGGER trg_dose_event_event_type
BEFORE INSERT ON dose_event FOR EACH ROW
WHEN (SELECT event_type FROM health_event WHERE event_id = NEW.event_id) IS NOT 'dose'
BEGIN
    SELECT RAISE(ABORT, 'dose_event requires health_event.event_type = dose');
END;

CREATE TRIGGER trg_symptom_event_event_type
BEFORE INSERT ON symptom_event FOR EACH ROW
WHEN (SELECT event_type FROM health_event WHERE event_id = NEW.event_id) IS NOT 'symptom'
BEGIN
    SELECT RAISE(ABORT, 'symptom_event requires health_event.event_type = symptom');
END;

CREATE TRIGGER trg_measurement_event_type
BEFORE INSERT ON measurement FOR EACH ROW
WHEN (SELECT event_type FROM health_event WHERE event_id = NEW.event_id) IS NOT 'measurement'
BEGIN
    SELECT RAISE(ABORT, 'measurement requires health_event.event_type = measurement');
END;

-- (b) SNAPSHOT IMMUTABILITY. The frozen nutrition vector of a logged item can
--     never be edited in place. Corrections create a replacement item and set
--     superseded_by_item_id on the old one, so both states stay auditable.
CREATE TRIGGER trg_meal_item_snapshot_immutable
BEFORE UPDATE OF nutrients_json, food_name_snapshot, brand_snapshot,
                quantity, unit, grams ON meal_item FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'logged nutrition snapshot is immutable; insert a replacement item and void this one');
END;

-- (c) Provenance is append-only.
CREATE TRIGGER trg_provenance_no_update
BEFORE UPDATE ON provenance FOR EACH ROW
BEGIN SELECT RAISE(ABORT, 'provenance is append-only'); END;

CREATE TRIGGER trg_provenance_no_delete
BEFORE DELETE ON provenance FOR EACH ROW
BEGIN SELECT RAISE(ABORT, 'provenance is append-only'); END;

-- (d) Soft delete only, on the spine and every clinical detail table.
CREATE TRIGGER trg_event_no_hard_delete
BEFORE DELETE ON health_event FOR EACH ROW
BEGIN SELECT RAISE(ABORT, 'hard delete disabled: set deleted_at_utc instead'); END;

CREATE TRIGGER trg_item_no_hard_delete
BEFORE DELETE ON meal_item FOR EACH ROW
BEGIN SELECT RAISE(ABORT, 'hard delete disabled: set voided_at_utc instead'); END;

CREATE TRIGGER trg_dose_no_hard_delete
BEFORE DELETE ON dose_event FOR EACH ROW
BEGIN SELECT RAISE(ABORT, 'hard delete disabled'); END;

CREATE TRIGGER trg_symptom_no_hard_delete
BEFORE DELETE ON symptom_event FOR EACH ROW
BEGIN SELECT RAISE(ABORT, 'hard delete disabled'); END;

CREATE TRIGGER trg_meas_no_hard_delete
BEFORE DELETE ON measurement FOR EACH ROW
BEGIN SELECT RAISE(ABORT, 'hard delete disabled'); END;

CREATE TRIGGER trg_regimen_no_hard_delete
BEFORE DELETE ON regimen FOR EACH ROW
BEGIN SELECT RAISE(ABORT, 'hard delete disabled: close the regimen with ends_on instead'); END;

CREATE TRIGGER trg_substance_no_hard_delete
BEFORE DELETE ON substance FOR EACH ROW
BEGIN SELECT RAISE(ABORT, 'hard delete disabled: set status/discontinued_on instead'); END;

-- (e) updated_at maintenance (one trigger per mutable table).
CREATE TRIGGER trg_profile_touch AFTER UPDATE ON profile FOR EACH ROW
BEGIN UPDATE profile SET updated_at_utc = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE profile_id = NEW.profile_id; END;

CREATE TRIGGER trg_event_touch AFTER UPDATE ON health_event FOR EACH ROW
BEGIN UPDATE health_event SET updated_at_utc = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE event_id = NEW.event_id; END;

CREATE TRIGGER trg_food_touch AFTER UPDATE ON food FOR EACH ROW
BEGIN UPDATE food SET updated_at_utc = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE food_id = NEW.food_id; END;

CREATE TRIGGER trg_substance_touch AFTER UPDATE ON substance FOR EACH ROW
BEGIN UPDATE substance SET updated_at_utc = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE substance_id = NEW.substance_id; END;

CREATE TRIGGER trg_regimen_touch AFTER UPDATE ON regimen FOR EACH ROW
BEGIN UPDATE regimen SET updated_at_utc = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE regimen_id = NEW.regimen_id; END;

CREATE TRIGGER trg_measurement_touch AFTER UPDATE ON measurement FOR EACH ROW
BEGIN UPDATE measurement SET updated_at_utc = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE measurement_id = NEW.measurement_id; END;

-- =====================================================================
-- VIEWS — read models. Views are not tables; they are the query surface.
-- =====================================================================

-- Unified timeline: one row per event with whatever label its detail supplies.
CREATE VIEW v_timeline AS
SELECT
    e.event_id, e.event_type, e.event_subtype, e.local_date, e.local_time,
    e.occurred_at_utc, e.tz_offset_minutes, e.source_type, e.verification_status,
    COALESCE(mi.item_count, 0)  AS meal_item_count,
    d.status                    AS dose_status,
    sy.symptom_name, sy.severity AS symptom_severity,
    ms.analyte                  AS measurement_analyte,
    ms.value_num                AS measurement_value,
    ms.unit                     AS measurement_unit,
    dc.title                    AS document_title,
    e.notes
FROM health_event e
LEFT JOIN (SELECT event_id, COUNT(*) AS item_count
             FROM meal_item WHERE voided_at_utc IS NULL GROUP BY event_id) mi
       ON mi.event_id = e.event_id
LEFT JOIN dose_event    d  ON d.event_id  = e.event_id
LEFT JOIN symptom_event sy ON sy.event_id = e.event_id
LEFT JOIN measurement   ms ON ms.event_id = e.event_id
LEFT JOIN document      dc ON dc.event_id = e.event_id
WHERE e.deleted_at_utc IS NULL;

-- Explode the frozen nutrition vector for SQL. Read-only projection of
-- meal_item.nutrients_json; json_each yields one row per nutrient code
-- (j.key), with the frozen amount/unit/basis/source in j.value.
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
WHERE mi.voided_at_utc IS NULL AND e.deleted_at_utc IS NULL;

-- Daily totals. Sums ONLY rows whose unit is the nutrient's canonical unit;
-- anything else is excluded here and listed in v_unit_mismatch, never silently
-- added across incompatible units.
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

-- Rows that cannot be totalled without a conversion. Surfaced, not dropped.
CREATE VIEW v_unit_mismatch AS
SELECT n.*, nd.canonical_unit AS expected_unit
FROM v_meal_item_nutrient n
JOIN nutrient nd ON nd.nutrient_code = n.nutrient_code
WHERE n.amount IS NOT NULL AND n.unit <> nd.canonical_unit;

-- "What was I taking on a given date?" — filter with :on_date.
CREATE VIEW v_regimen_span AS
SELECT
    r.regimen_id, r.substance_id, s.name AS substance_name, s.kind,
    r.dose_amount, r.dose_unit, r.route, r.schedule_kind, r.times_local_json,
    r.tz_name,
    r.interval_hours, r.prn_instructions, r.starts_on, r.ends_on,
    r.status, r.change_reason, r.superseded_by_regimen_id
FROM regimen r
JOIN substance s ON s.substance_id = r.substance_id
WHERE s.deleted_at_utc IS NULL;

-- Regimen overlaps that should be impossible but are not CHECK-able.
CREATE VIEW v_regimen_overlap AS
SELECT a.substance_id, a.regimen_id AS regimen_a, b.regimen_id AS regimen_b,
       a.starts_on AS a_start, COALESCE(a.ends_on,'9999-12-31') AS a_end,
       b.starts_on AS b_start, COALESCE(b.ends_on,'9999-12-31') AS b_end
FROM regimen a
JOIN regimen b
  ON b.substance_id = a.substance_id
 AND b.regimen_id > a.regimen_id
 AND a.starts_on <= COALESCE(b.ends_on,'9999-12-31')
 AND b.starts_on <= COALESCE(a.ends_on,'9999-12-31');

-- Doses that still need an answer from the user (never assumed taken).
CREATE VIEW v_dose_pending AS
SELECT d.dose_event_id, d.scheduled_local_date, d.scheduled_local_time, d.status,
       s.name AS substance_name, r.dose_amount, r.dose_unit
FROM dose_event d
JOIN regimen r   ON r.regimen_id = d.regimen_id
JOIN substance s ON s.substance_id = r.substance_id
WHERE d.status = 'scheduled';

-- Latest assertion per (record, field) = current provenance, one row per field.
CREATE VIEW v_current_provenance AS
SELECT record_table, record_id, field, change_type, source_type, source_ref,
       confidence, value_after_json, actor, recorded_at_utc
FROM (
    SELECT p.*,
           ROW_NUMBER() OVER (
               PARTITION BY p.record_table, p.record_id, p.field
               ORDER BY p.recorded_at_utc DESC, p.provenance_id DESC
           ) AS rn
    FROM provenance p
) WHERE rn = 1;

-- Everything awaiting explicit user confirmation: the review queue (§6.2).
CREATE VIEW v_review_queue AS
SELECT 'measurement' AS record_table, measurement_id AS record_id, analyte AS label,
       value_num AS value, unit, document_id, verification_status
  FROM measurement WHERE verification_status = 'unverified'
UNION ALL
SELECT 'meal_item', meal_item_id, food_name_snapshot, quantity, unit, NULL, verification_status
  FROM meal_item WHERE verification_status = 'unverified' AND voided_at_utc IS NULL
UNION ALL
SELECT 'document', document_id, title, NULL, NULL, document_id, 'unverified'
  FROM document WHERE extraction_state = 'extracted' AND verified_at_utc IS NULL;

-- Referential lint: an event whose type implies a detail row that is missing.
CREATE VIEW v_event_integrity AS
SELECT e.event_id, e.event_type, e.local_date,
       CASE e.event_type
         WHEN 'meal'        THEN (SELECT COUNT(*) FROM meal_item     x WHERE x.event_id = e.event_id) > 0
         WHEN 'dose'        THEN (SELECT COUNT(*) FROM dose_event    x WHERE x.event_id = e.event_id) > 0
         WHEN 'symptom'     THEN (SELECT COUNT(*) FROM symptom_event x WHERE x.event_id = e.event_id) > 0
         WHEN 'measurement' THEN (SELECT COUNT(*) FROM measurement   x WHERE x.event_id = e.event_id) > 0
       END AS has_detail
FROM health_event e
WHERE e.deleted_at_utc IS NULL
  AND e.event_type IN ('meal','dose','symptom','measurement');

-- =====================================================================
-- OPTIONAL — full-text search index (an INDEX object, not one of the 12
-- tables). Ship in migration 002; external-content FTS5 over document.ocr_text.
-- =====================================================================
-- CREATE VIRTUAL TABLE document_fts USING fts5(
--     ocr_text, content='document', content_rowid='document_id', tokenize='unicode61');
-- CREATE TRIGGER trg_doc_fts_ai AFTER INSERT ON document BEGIN
--   INSERT INTO document_fts(rowid, ocr_text) VALUES (NEW.document_id, NEW.ocr_text); END;
-- CREATE TRIGGER trg_doc_fts_ad AFTER DELETE ON document BEGIN
--   INSERT INTO document_fts(document_fts, rowid, ocr_text)
--   VALUES ('delete', OLD.document_id, OLD.ocr_text); END;
-- CREATE TRIGGER trg_doc_fts_au AFTER UPDATE OF ocr_text ON document BEGIN
--   INSERT INTO document_fts(document_fts, rowid, ocr_text)
--   VALUES ('delete', OLD.document_id, OLD.ocr_text);
--   INSERT INTO document_fts(rowid, ocr_text) VALUES (NEW.document_id, NEW.ocr_text); END;
