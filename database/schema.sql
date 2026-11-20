-- REAN LVPEI Clinician Review Portal schema (SQLite / PostgreSQL compatible)
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, display_name TEXT, role TEXT NOT NULL,
  password_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, created_at TEXT);
CREATE TABLE IF NOT EXISTS cases(id TEXT PRIMARY KEY, case_code TEXT UNIQUE NOT NULL, session_id TEXT, language TEXT, procedure TEXT,
  postoperative_phase TEXT, conversation_number TEXT, case_category TEXT, transcript_text TEXT, questionnaire_version TEXT,
  status TEXT, created_at TEXT, created_by TEXT, is_demo INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS messages(id TEXT PRIMARY KEY, case_id TEXT NOT NULL, turn_number INTEGER, speaker TEXT, message_text TEXT,
  timestamp_text TEXT, reply_to TEXT, message_type TEXT);
CREATE TABLE IF NOT EXISTS assignments(id TEXT PRIMARY KEY, case_id TEXT NOT NULL, reviewer_id TEXT NOT NULL, status TEXT, assigned_at TEXT);
CREATE TABLE IF NOT EXISTS reviews(id TEXT PRIMARY KEY, assignment_id TEXT NOT NULL, status TEXT, reference_submitted_at TEXT,
  submitted_at TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS item_responses(id TEXT PRIMARY KEY, review_id TEXT NOT NULL, phase TEXT, item_code TEXT, response TEXT, comments TEXT);
CREATE TABLE IF NOT EXISTS reference_outcomes(id TEXT PRIMARY KEY, review_id TEXT NOT NULL, payload TEXT);
CREATE TABLE IF NOT EXISTS symptom_assessments(id TEXT PRIMARY KEY, review_id TEXT NOT NULL, symptom TEXT, recognition TEXT,
  follow_up TEXT, patient_words TEXT, comments TEXT);
CREATE TABLE IF NOT EXISTS text_assessments(id TEXT PRIMARY KEY, review_id TEXT NOT NULL, payload TEXT);
CREATE TABLE IF NOT EXISTS review_details(id TEXT PRIMARY KEY, review_id TEXT NOT NULL, payload TEXT);
CREATE TABLE IF NOT EXISTS adjudications(id TEXT PRIMARY KEY, case_id TEXT NOT NULL, decision TEXT, rationale TEXT,
  adjudicator_id TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS audit_log(id TEXT PRIMARY KEY, user_id TEXT, action TEXT, entity_type TEXT, entity_id TEXT,
  detail TEXT, created_at TEXT);

CREATE TABLE IF NOT EXISTS app_settings(key TEXT PRIMARY KEY, value TEXT, updated_at TEXT);
