"""Speech -> transcript pieces with GLOBAL timestamps (A3). faster-whisper on each segment's audio.

Segments overlap (pipeline SEGMENT_OVERLAP_SEC), so the same speech is heard by two segments. To store it
once, every WORD belongs to exactly one segment: the one whose core [lo, hi) contains the word's midpoint.

Where to put the boundary between two neighbours' cores? A fixed time (the overlap's middle) is not enough:
each segment runs whisper on its own audio, so the two estimate a word's time slightly differently, and a word
near the boundary can be claimed by both or by neither. So the boundary is put in a PAUSE instead: the
quietest moment of the overlap's middle half. Both neighbours compute it from the same overlap audio, on the
same global time grid, so they agree; and no word sits in a pause, so small timing differences can't move a
word across it. lo/hi are -inf/+inf at the video's first/last segment. A sentence still running across the
boundary is split into two pieces (one per segment); search.timeline joins them again.
"""
import json
import math
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from vsearch.indexing import settings

MIN_PIECE_SEC = 0.05     # transcripts.end_sec > start_sec is a CHECK constraint; whisper words can be 0 s long
EDGE_EPS = 0.05          # a segment ending within this of the video's end is the last segment
CUT_FRAME_SEC = 0.05     # loudness is measured in 50 ms frames on the GLOBAL time grid (same for both neighbours)
SAMPLE_RATE = 16000


@dataclass(frozen=True)
class Word:
    start: float          # global seconds
    end: float
    text: str             # whisper keeps the leading space: " hello"


@dataclass(frozen=True)
class Piece:
    """One whisper segment (roughly a sentence), split into words."""
    words: tuple[Word, ...]


# ------------------------------------------------------------------ pure rules (unit-tested)

def middle_of(a: float, b: float) -> float:
    return (a + b) / 2


def core_bounds(start: float, end: float, overlap: float, duration: float | None,
                cut=middle_of) -> tuple[float, float]:
    """The part of [start, end) whose speech this segment owns.

    `cut(a, b)` picks the boundary inside the overlap's middle half [a, b): `quietest_point` in production,
    the plain middle (start + overlap/2) by default. The overlap with the previous segment is
    [start, start + overlap), with the next one [end - overlap, end).
    """
    q = overlap / 4
    lo = -math.inf if start <= EDGE_EPS else cut(start + q, start + overlap - q)
    last = duration is None or end >= duration - EDGE_EPS
    hi = math.inf if last else cut(end - overlap + q, end - q)
    return lo, hi


def quietest_point(samples: np.ndarray, offset: float, a: float, b: float,
                   rate: int = SAMPLE_RATE, frame: float = CUT_FRAME_SEC) -> float:
    """Global time (centre of the quietest 50 ms frame) in [a, b). `samples` start at global time `offset`.

    Frames sit on the global grid (k * frame), not relative to this segment, so two segments holding the same
    audio choose the same frame. Ties go to the earliest frame. If [a, b) isn't fully inside the audio,
    falls back to the middle of [a, b).
    """
    first, last = math.ceil(a / frame - 1e-9), math.floor(b / frame + 1e-9)   # frames [k*frame, (k+1)*frame)
    best, best_k = None, None
    for k in range(first, last):
        i = round((k * frame - offset) * rate)
        j = round(((k + 1) * frame - offset) * rate)
        if i < 0 or j > len(samples) or j <= i:
            return middle_of(a, b)
        energy = float(np.mean(np.square(samples[i:j], dtype=np.float64)))
        if best is None or energy < best - 1e-12:
            best, best_k = energy, k
    return middle_of(a, b) if best_k is None else round((best_k + 0.5) * frame, 3)


def keep_core(pieces: list[Piece], lo: float, hi: float) -> list[tuple[float, float, str]]:
    """Keep the words whose midpoint is in [lo, hi); regroup them per piece -> [(start, end, text)]."""
    out = []
    for piece in pieces:
        words = [w for w in piece.words if lo <= (w.start + w.end) / 2 < hi]
        text = "".join(w.text for w in words).strip()
        if not text:
            continue
        s, e = round(float(words[0].start), 3), round(float(words[-1].end), 3)
        out.append((s, max(e, round(s + MIN_PIECE_SEC, 3)), text))
    return out


# ------------------------------------------------------------------ ffmpeg / ffprobe

def probe(video_url: str) -> tuple[bool, float | None]:
    """(has an audio stream, duration in seconds or None)."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration", "-of", "json", video_url],
        capture_output=True, text=True, check=True).stdout
    info = json.loads(out)
    has_audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    duration = info.get("format", {}).get("duration")
    return has_audio, float(duration) if duration else None


def extract_audio(video_url: str, start: float, end: float, out_path: Path) -> Path:
    """[start, end) of the first audio track as 16 kHz mono wav (what whisper expects)."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-i", video_url, "-t", str(end - start),
         "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out_path)],
        check=True)
    return out_path


# ------------------------------------------------------------------ whisper

_model = None


def load():
    """Load the whisper model once per process (the first run downloads it: small ~ 460 MB)."""
    global _model
    if _model is None:
        import ctranslate2
        from faster_whisper import WhisperModel
        device = settings.WHISPER_DEVICE
        if device == "auto":
            device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        compute = settings.WHISPER_COMPUTE
        if compute == "auto":
            compute = "float16" if device == "cuda" else "int8"
        _model = WhisperModel(settings.WHISPER_MODEL, device=device, compute_type=compute)
    return _model


def read_wav(path: Path) -> np.ndarray:
    """16-bit mono wav -> float32 samples in [-1, 1]. We pass samples to whisper instead of a file path so
    faster-whisper never decodes with PyAV (whose newer versions break it, and which bundles a second ffmpeg)."""
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise ValueError(f"{path}: expected 16-bit mono wav")
        data = w.readframes(w.getnframes())
    return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0


def run_whisper(samples: np.ndarray, offset: float) -> list[Piece]:
    """Transcribe 16 kHz samples; word times are shifted by `offset` to global video seconds.
    Beam search at temperature 0 (no random fallback) and no conditioning on earlier text: same audio -> same words."""
    segments, _ = load().transcribe(
        samples, language=settings.WHISPER_LANGUAGE, beam_size=5, temperature=0.0,
        condition_on_previous_text=False, vad_filter=settings.WHISPER_VAD, word_timestamps=True)
    return [Piece(tuple(Word(offset + w.start, offset + w.end, w.word) for w in seg.words or []))
            for seg in segments]


def transcribe_segment(video_url: str, start: float, end: float, work_dir: Path) -> list[tuple[float, float, str]]:
    """Transcript pieces this segment owns, [(global_start, global_end, text)]. No audio track -> []."""
    has_audio, duration = probe(video_url)
    if not has_audio:
        return []
    samples = read_wav(extract_audio(video_url, start, end, work_dir / "audio.wav"))
    lo, hi = core_bounds(start, end, settings.SEGMENT_OVERLAP_SEC, duration,
                         cut=lambda a, b: quietest_point(samples, start, a, b))
    return keep_core(run_whisper(samples, offset=start), lo, hi)
