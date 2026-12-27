-- What Dad asked for in this search only. Empty means that he only used his preferences.
ALTER TABLE batches ADD COLUMN instructions TEXT NOT NULL DEFAULT '';
