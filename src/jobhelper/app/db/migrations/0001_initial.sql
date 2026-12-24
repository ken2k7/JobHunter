CREATE TABLE schema_migrations (
  version INTEGER PRIMARY KEY,
  applied_at TEXT NOT NULL
);

CREATE TABLE settings (
  key TEXT PRIMARY KEY,
  value_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE contact_details (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  data_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE profiles (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  version INTEGER NOT NULL UNIQUE,
  data_json TEXT NOT NULL,
  source_file TEXT,
  state TEXT NOT NULL CHECK (state IN ('draft', 'approved', 'replaced')),
  created_at TEXT NOT NULL,
  approved_at TEXT
);
CREATE UNIQUE INDEX one_approved_profile ON profiles(state) WHERE state = 'approved';

CREATE TABLE preferences (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  data_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE employers (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  website TEXT,
  careers_url TEXT,
  country TEXT,
  why TEXT,
  source TEXT NOT NULL CHECK (source IN ('ai', 'dad', 'helper')),
  adapter TEXT,
  adapter_config_json TEXT NOT NULL DEFAULT '{}',
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
  last_checked_at TEXT,
  last_result TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE requests (
  id TEXT PRIMARY KEY,
  type TEXT NOT NULL CHECK (type IN ('profile', 'employer_list', 'batch')),
  state TEXT NOT NULL CHECK (state IN
    ('queued', 'accepted', 'running', 'ready', 'partial', 'imported', 'failed', 'cancelled')),
  stage TEXT,
  stage_number INTEGER,
  stage_count INTEGER,
  progress_json TEXT NOT NULL DEFAULT '{}',
  error_code TEXT,
  error_message TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  finished_at TEXT
);

CREATE TABLE batches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  request_id TEXT NOT NULL UNIQUE REFERENCES requests(id),
  local_date TEXT NOT NULL,
  day_number INTEGER NOT NULL,
  profile_id INTEGER NOT NULL REFERENCES profiles(id),
  preferences_json TEXT NOT NULL,
  summary_json TEXT NOT NULL DEFAULT '{}',
  folder_path TEXT,
  created_at TEXT NOT NULL,
  imported_at TEXT,
  UNIQUE (local_date, day_number)
);

CREATE TABLE statuses (
  id TEXT PRIMARY KEY,
  label TEXT NOT NULL COLLATE NOCASE UNIQUE,
  color TEXT NOT NULL,
  sort_order INTEGER NOT NULL,
  is_builtin INTEGER NOT NULL DEFAULT 0 CHECK (is_builtin IN (0, 1)),
  is_archived INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1))
);

CREATE TABLE jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id INTEGER NOT NULL REFERENCES batches(id),
  position INTEGER NOT NULL,
  fingerprint TEXT NOT NULL UNIQUE,
  company TEXT NOT NULL,
  title TEXT NOT NULL,
  location TEXT,
  posting_url TEXT NOT NULL,
  apply_url TEXT,
  canonical_url TEXT NOT NULL,
  source TEXT NOT NULL,
  posted_on TEXT,
  closes_on TEXT,
  salary_text TEXT,
  description_text TEXT NOT NULL,
  verification_json TEXT NOT NULL,
  fit_score INTEGER NOT NULL CHECK (fit_score BETWEEN 0 AND 100),
  fit_label TEXT NOT NULL CHECK (fit_label IN ('strong', 'good', 'stretch')),
  fit_json TEXT NOT NULL,
  notes_json TEXT NOT NULL,
  resume_json TEXT NOT NULL,
  changes_json TEXT NOT NULL,
  folder_path TEXT,
  files_state TEXT NOT NULL DEFAULT 'pending' CHECK (files_state IN ('pending', 'ready', 'failed')),
  status_id TEXT NOT NULL DEFAULT 'to_apply' REFERENCES statuses(id),
  note TEXT NOT NULL DEFAULT '',
  applied_on TEXT,
  follow_up_on TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (batch_id, position)
);
CREATE INDEX jobs_by_status ON jobs(status_id);
CREATE INDEX jobs_by_batch ON jobs(batch_id);

CREATE TABLE job_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN
    ('created', 'status', 'note', 'opened_posting', 'opened_resume', 'follow_up')),
  old_value TEXT,
  new_value TEXT,
  origin TEXT NOT NULL CHECK (origin IN ('app', 'excel', 'system')),
  created_at TEXT NOT NULL
);

CREATE TABLE files (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id INTEGER NOT NULL REFERENCES batches(id),
  job_id INTEGER REFERENCES jobs(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('resume', 'notes', 'posting', 'batch_summary')),
  path TEXT NOT NULL UNIQUE,
  sha256 TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

CREATE TABLE excel_snapshot (
  job_id INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
  status_label TEXT NOT NULL,
  note TEXT NOT NULL,
  exported_at TEXT NOT NULL
);

CREATE TABLE chats (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER UNIQUE REFERENCES jobs(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE chat_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
  content TEXT NOT NULL,
  had_image INTEGER NOT NULL DEFAULT 0 CHECK (had_image IN (0, 1)),
  state TEXT NOT NULL CHECK (state IN ('complete', 'stopped', 'failed')),
  created_at TEXT NOT NULL
);

CREATE TABLE ai_usage (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task TEXT NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  search_count INTEGER NOT NULL DEFAULT 0,
  cost_micro_usd INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

INSERT INTO statuses (id, label, color, sort_order, is_builtin) VALUES
  ('to_apply', 'To apply', 'blue', 1, 1),
  ('applying', 'Applying', 'amber', 2, 1),
  ('applied', 'Applied', 'teal', 3, 1),
  ('interview', 'Interview', 'purple', 4, 1),
  ('offer', 'Offer', 'green', 5, 1),
  ('rejected', 'Rejected', 'red', 6, 1),
  ('not_interested', 'Not interested', 'grey', 7, 1),
  ('closed', 'Closed', 'grey', 8, 1);
