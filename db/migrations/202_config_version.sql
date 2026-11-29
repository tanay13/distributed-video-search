-- Aditya (A5). Which indexing settings produced each row, from indexing.config_version(), so Experiment B can
-- compare settings side by side (index the same file once per setting: each ingest is its own video_id).
-- Nullable: rows written before this migration get their video's value (videos.config_version, set at ingest).
ALTER TABLE frames      ADD COLUMN IF NOT EXISTS config_version TEXT;
ALTER TABLE transcripts ADD COLUMN IF NOT EXISTS config_version TEXT;

UPDATE frames f SET config_version = v.config_version
FROM videos v WHERE f.video_id = v.video_id AND f.config_version IS NULL;

UPDATE transcripts t SET config_version = v.config_version
FROM videos v WHERE t.video_id = v.video_id AND t.config_version IS NULL;

CREATE INDEX IF NOT EXISTS frames_config_version_idx      ON frames (config_version);
CREATE INDEX IF NOT EXISTS transcripts_config_version_idx ON transcripts (config_version);
