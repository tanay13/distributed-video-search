-- Aditya (A4). Scenes: cuts detected per segment, merged per video by indexing.finalize_video.

-- Which scene each frame belongs to (set by finalize_video once the whole video is indexed).
ALTER TABLE frames ADD COLUMN IF NOT EXISTS scene_id INTEGER;
CREATE INDEX IF NOT EXISTS frames_video_scene_idx ON frames (video_id, scene_id);

-- Raw cuts, written per segment by save_segment (replaced as a whole when the segment is re-indexed).
CREATE TABLE IF NOT EXISTS scene_cuts (
    video_id   UUID    NOT NULL,
    segment_id INTEGER NOT NULL,
    cut_sec    DOUBLE PRECISION NOT NULL,          -- global video seconds
    PRIMARY KEY (video_id, segment_id, cut_sec),
    FOREIGN KEY (video_id, segment_id) REFERENCES segments(video_id, segment_id) ON DELETE CASCADE
);

-- One row per scene; rebuilt by finalize_video (delete + insert per video). Scenes without any indexed frame
-- are left out (they have no embedding).
CREATE TABLE IF NOT EXISTS scenes (
    video_id       UUID    NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE,
    scene_id       INTEGER NOT NULL,
    start_sec      DOUBLE PRECISION NOT NULL,
    end_sec        DOUBLE PRECISION NOT NULL,
    frame_count    INTEGER NOT NULL,
    embedding      VECTOR(512) NOT NULL,            -- normalized mean of the scene's frame embeddings
    config_version TEXT,
    PRIMARY KEY (video_id, scene_id),
    CHECK (end_sec > start_sec)
);

-- Cosine distance (<=>), the same operator search uses for frames.
CREATE INDEX IF NOT EXISTS scenes_embedding_hnsw_idx ON scenes USING hnsw (embedding vector_cosine_ops);
