-- Cover letters. Nothing refers to this table, so it can be built again with one more kind.
CREATE TABLE new_files (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id INTEGER NOT NULL REFERENCES batches(id),
  job_id INTEGER REFERENCES jobs(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN
    ('resume', 'cover_letter', 'notes', 'posting', 'batch_summary')),
  path TEXT NOT NULL UNIQUE,
  sha256 TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 1,
  document_version INTEGER,  -- Which one of ``document_versions`` this file shows.
  created_at TEXT NOT NULL
);
INSERT INTO new_files (id, batch_id, job_id, kind, path, sha256, version, created_at)
  SELECT id, batch_id, job_id, kind, path, sha256, version, created_at FROM files;
DROP TABLE files;
ALTER TABLE new_files RENAME TO files;

-- The letter as it is now. Empty for a job that has none yet.
ALTER TABLE jobs ADD COLUMN letter_json TEXT;

-- Every version of a resume or a letter, with what is different and why. ``jobs`` has the newest.
CREATE TABLE document_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('resume', 'cover_letter')),
  version INTEGER NOT NULL,
  content_json TEXT NOT NULL,
  reasons_json TEXT NOT NULL DEFAULT '[]',
  additions_json TEXT NOT NULL DEFAULT '[]',
  left_out_json TEXT NOT NULL DEFAULT '[]',
  changes_json TEXT NOT NULL DEFAULT '[]',
  made_by TEXT NOT NULL CHECK (made_by IN
    ('search', 'older', 'asked', 'chat', 'together', 'undo')),
  same_as INTEGER,  -- After "Undo": the version whose words these are.
  created_at TEXT NOT NULL,
  UNIQUE (job_id, kind, version)
);

-- What an answer of the chat changed. Empty for a normal answer.
ALTER TABLE chat_messages ADD COLUMN details_json TEXT;
