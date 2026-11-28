-- Merged speech + visual intervals per video, built by search.timeline.build_timeline (owner: Darshil).
-- Rebuilt per video (delete + insert), so rows can always be regenerated from frames + transcripts.
CREATE TABLE IF NOT EXISTS timeline (
    timeline_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    video_id UUID NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE,
    start_sec DOUBLE PRECISION NOT NULL,
    end_sec DOUBLE PRECISION NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('visual', 'speech')),
    text TEXT,
    CHECK (end_sec > start_sec)
);

CREATE INDEX IF NOT EXISTS timeline_video_start_idx ON timeline (video_id, start_sec);
