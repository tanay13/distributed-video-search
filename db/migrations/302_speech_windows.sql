-- Overlapping windows of speech per video, built by search.timeline.build_timeline (owner: Darshil).
-- A transcript piece is one sentence-sized fragment; a human-sized answer ("where does he explain X") is a few
-- sentences. Windows of about 20 s (stride 10 s) let full-text ranking see several sentences together and
-- return answers of that size. Rebuilt per video (delete + insert), so they can always be regenerated.
CREATE TABLE IF NOT EXISTS speech_windows (
    window_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    video_id UUID NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE,
    start_sec DOUBLE PRECISION NOT NULL,
    end_sec DOUBLE PRECISION NOT NULL,
    text TEXT NOT NULL,
    search_vector TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', text)) STORED,
    CHECK (end_sec > start_sec)
);

CREATE INDEX IF NOT EXISTS speech_windows_fulltext_idx ON speech_windows USING GIN (search_vector);
CREATE INDEX IF NOT EXISTS speech_windows_video_start_idx ON speech_windows (video_id, start_sec);
