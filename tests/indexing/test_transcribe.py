"""A3: transcripts. The overlap rule and persistence are tested without whisper; ffmpeg/ffprobe on generated
videos; the real model (spoken audio made with macOS `say`) is opt-in: RUN_WHISPER_TESTS=1."""
import math
import os
import shutil
import subprocess

import pytest

from vsearch.common.contracts import SegmentResult, SegmentTask, TranscriptRow
from vsearch.indexing import persist, settings, transcribe
from vsearch.indexing.transcribe import Piece, Word, core_bounds, keep_core


def piece(*words):
    """piece((start, end, text), ...)"""
    return Piece(tuple(Word(s, e, t) for s, e, t in words))


# ------------------------------------------------------------------ core bounds

def test_core_bounds_interior_first_last():
    # make_segments(70, 30, 2) = (0,30) (28,58) (56,70)
    assert core_bounds(0, 30, 2, 70) == (-math.inf, 29)
    assert core_bounds(28, 58, 2, 70) == (29, 57)
    assert core_bounds(56, 70, 2, 70) == (57, math.inf)
    assert core_bounds(0, 70, 2, 70) == (-math.inf, math.inf)       # one-segment video
    assert core_bounds(28, 58, 2, None) == (29, math.inf)           # unknown duration: don't drop speech


def test_quietest_point_finds_the_pause_on_the_global_grid():
    import numpy as np
    rate = 16000
    offset = 28.0                                             # samples cover global 28.0 .. 30.0
    samples = np.full(2 * rate, 0.5, dtype=np.float32)        # loud everywhere ...
    pause = slice(int((29.30 - offset) * rate), int((29.40 - offset) * rate))
    samples[pause] = 0.0                                      # ... except a pause at 29.30-29.40
    assert transcribe.quietest_point(samples, offset, 28.5, 29.5) == 29.325
    # the next segment holds the same audio from a different start: it must pick the same point
    later = samples[int(0.5 * rate):]                         # starts at global 28.5
    assert transcribe.quietest_point(later, 28.5, 28.5, 29.5) == 29.325
    # window outside the audio -> the middle of the window
    assert transcribe.quietest_point(samples, offset, 31.0, 32.0) == 31.5


def test_core_bounds_use_cut_inside_overlap_middle_half():
    seen = []
    def cut(a, b):
        seen.append((a, b))
        return 99.0
    assert core_bounds(28, 58, 2, 70, cut=cut) == (99.0, 99.0)
    assert seen == [(28.5, 29.5), (56.5, 57.5)]               # middle half of each overlap


def test_jittered_word_times_still_owned_once():
    """The two segments disagree on 'progress' by 0.3 s. With the boundary in the pause (7.8) it doesn't matter."""
    seg0 = [piece((6.9, 7.4, " make"), (7.4, 7.75, " progress")), piece((8.0, 8.4, " and"))]
    seg1 = [piece((6.9, 7.4, " make"), (7.1, 7.45, " progress")), piece((7.95, 8.35, " and"))]
    boundary = 7.8
    a = keep_core(seg0, -math.inf, boundary)
    b = keep_core(seg1, boundary, math.inf)
    assert [t for *_, t in a + b] == ["make progress", "and"]


# ------------------------------------------------------------------ overlap rule

def test_overlapping_segments_store_each_word_once():
    """The same sentence (27.0-31.0 s) is heard by segment 0 (0-30) and segment 1 (28-58)."""
    seg0 = [piece((27.0, 27.6, " the"), (27.6, 28.4, " deadlock"), (28.4, 29.4, " happens"))]   # audio ends at 30
    seg1 = [piece((28.4, 29.4, " happens"), (29.4, 30.2, " when"), (30.2, 31.0, " locks"))]     # audio starts at 28
    a = keep_core(seg0, *core_bounds(0, 30, 2, 70))
    b = keep_core(seg1, *core_bounds(28, 58, 2, 70))
    # boundary between the two cores is 29.0. "happens" (midpoint 28.9) belongs to segment 0 only.
    assert a == [(27.0, 29.4, "the deadlock happens")]
    assert b == [(29.4, 31.0, "when locks")]


def test_word_midpoint_decides_owner():
    words = piece((28.6, 29.2, " happens"))                    # midpoint 28.9 -> segment 0
    assert keep_core([words], -math.inf, 29) == [(28.6, 29.2, "happens")]
    assert keep_core([words], 29, 57) == []


def test_pieces_kept_whole_inside_core_and_empty_dropped():
    pieces = [piece((35.0, 35.5, " hello"), (35.5, 36.0, " world")), piece(), piece((60.0, 61.0, " later"))]
    assert keep_core(pieces, 29, 57) == [(35.0, 36.0, "hello world")]


def test_zero_length_word_gets_min_duration():
    assert keep_core([piece((40.0, 40.0, " ok"))], 29, 57) == [(40.0, 40.05, "ok")]


# ------------------------------------------------------------------ persistence (fake connection)

class FakeCursor:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params):
        self.log.append(("execute", sql.split()[0], params))

    def executemany(self, sql, rows):
        self.log.append(("executemany", sql.split()[0], list(rows)))


class FakeConn:
    def __init__(self):
        self.log = []

    def cursor(self):
        return FakeCursor(self.log)

    def commit(self):
        raise AssertionError("save_segment must not commit")


TASK = SegmentTask("vid", 1, 28.0, 58.0, "raw/vid/original.mp4", 0, "cfg")


def test_save_segment_replaces_this_segments_transcripts():
    conn = FakeConn()
    rows = [TranscriptRow("vid", 1, 29.4, 31.0, "when locks")]
    persist.save_segment(conn, TASK, SegmentResult(frames=[], transcripts=rows, stats={}))
    ops = [(kind, verb) for kind, verb, _ in conn.log]
    assert ops == [("executemany", "INSERT"), ("execute", "DELETE"), ("executemany", "INSERT")]
    assert conn.log[1][2] == ("vid", 1)
    assert conn.log[2][2] == [("vid", 1, 29.4, 31.0, "when locks")]


def test_save_segment_without_speech_still_clears_old_rows():
    conn = FakeConn()
    persist.save_segment(conn, TASK, SegmentResult(frames=[], transcripts=[], stats={}))
    assert [verb for _, verb, _ in conn.log] == ["INSERT", "DELETE"]      # frames (none) + delete, no insert


# ------------------------------------------------------------------ ffmpeg / ffprobe on generated videos

def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def test_video_without_audio_gives_no_transcripts(tmp_path, monkeypatch):
    video = tmp_path / "silent.mp4"
    _ffmpeg("-f", "lavfi", "-i", "color=c=blue:size=160x90:rate=10:duration=5", "-pix_fmt", "yuv420p", str(video))
    monkeypatch.setattr(transcribe, "run_whisper", lambda *a, **k: pytest.fail("whisper must not run"))
    assert transcribe.probe(str(video)) == (False, pytest.approx(5.0, abs=0.1))
    assert transcribe.transcribe_segment(str(video), 0.0, 5.0, tmp_path) == []


def test_audio_is_cut_to_the_segment_at_16k_mono(tmp_path):
    video = tmp_path / "tone.mp4"
    _ffmpeg("-f", "lavfi", "-i", "color=c=blue:size=160x90:rate=10:duration=10",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=10", "-pix_fmt", "yuv420p", "-shortest", str(video))
    assert transcribe.probe(str(video))[0] is True
    wav = transcribe.extract_audio(str(video), 4.0, 7.0, tmp_path / "a.wav")
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=sample_rate,channels:format=duration",
                          "-of", "default=nw=1", str(wav)], capture_output=True, text=True, check=True).stdout
    assert "sample_rate=16000" in out and "channels=1" in out
    assert abs(float(out.split("duration=")[1].split()[0]) - 3.0) < 0.05
    samples = transcribe.read_wav(wav)
    assert samples.dtype.name == "float32" and len(samples) == pytest.approx(48000, abs=800)
    assert 0.1 < abs(samples).max() <= 1.0


def test_whisper_times_are_shifted_to_global(tmp_path, monkeypatch):
    class Seg:
        words = [type("W", (), {"start": 0.5, "end": 1.0, "word": " hi"})()]

    class Model:
        def transcribe(self, *a, **k):
            return iter([Seg()]), None

    monkeypatch.setattr(transcribe, "_model", Model())
    assert transcribe.run_whisper(None, offset=28.0) == [piece((28.5, 29.0, " hi"))]


# ------------------------------------------------------------------ real whisper (opt-in)

@pytest.mark.skipif(os.getenv("RUN_WHISPER_TESTS") != "1" or not shutil.which("say"),
                    reason="real whisper model + macOS `say`; set RUN_WHISPER_TESTS=1")
def test_real_whisper_two_overlapping_segments(tmp_path, monkeypatch):
    """Speech spoken across a segment boundary comes out with global times and no repeated words."""
    monkeypatch.setattr(settings, "WHISPER_LANGUAGE", "en")
    text = ("The scheduler picks a thread. A deadlock happens when two threads wait for each other's locks. "
            "Then nobody can make progress and the system stops.")
    subprocess.run(["say", "-r", "160", "-o", str(tmp_path / "speech.aiff"), text], check=True)
    video = tmp_path / "talk.mp4"
    _ffmpeg("-f", "lavfi", "-i", "color=c=gray:size=160x90:rate=10", "-i", str(tmp_path / "speech.aiff"),
            "-af", "apad=pad_dur=1", "-shortest", "-pix_fmt", "yuv420p", str(video))
    _, duration = transcribe.probe(str(video))
    mid = round(duration / 2, 1)
    seg0 = transcribe.transcribe_segment(str(video), 0.0, mid + 1.0, tmp_path)
    seg1 = transcribe.transcribe_segment(str(video), mid - 1.0, duration, tmp_path)
    pieces = seg0 + seg1
    print("\n".join(f"{s:6.2f}-{e:6.2f} {t}" for s, e, t in pieces))
    words = " ".join(t for _, _, t in pieces).lower().replace(".", "").replace(",", "").split()
    assert "deadlock" in words
    assert len(words) == len(text.lower().replace(".", "").replace(",", "").split()), "a word was lost or doubled"
    assert all(0 <= s < e <= duration + 0.5 for s, e, _ in pieces)
    assert max(e for _, e, _ in seg0) <= min(s for s, _, _ in seg1) + 0.1     # no word claimed by both
