"""Download a small, reproducible Charades-STA subset for evaluation.

    uv run python -m eval.charades_sta --dry-run            # show what would be fetched (small download)
    uv run python -m eval.charades_sta --videos 150         # fetch the videos + write queries.jsonl

What it does
  1. Downloads the Charades-STA test annotations ("VIDEO start end##sentence") and the original Charades
     annotations (for each video's length and the license text).
  2. Picks N videos of a laptop-friendly length with a fixed random seed, so everyone gets the same subset.
  3. Fetches ONLY those videos out of the 16 GB Charades_v1_480.zip using HTTP range requests (the server
     supports them), so the whole archive is never downloaded.
  4. Writes out/queries.jsonl in our evaluation format and out/license.txt.

Everything lands in eval/data/ which is git-ignored: the Charades license is non-commercial research use and
does not allow giving the data to third parties, so it must never be committed or pushed.
Resumable: files that are already complete are skipped. Standard library only.
"""
import argparse
import csv
import hashlib
import io
import json
import random
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

ANNOTATIONS_URL = "https://huggingface.co/datasets/jwnt4/charades-sta-test/resolve/main/charades_sta_test.txt"
CHARADES_ANNOTATIONS_URL = "https://ai2-public-datasets.s3-us-west-2.amazonaws.com/charades/Charades.zip"
VIDEOS_ZIP_URL = "https://ai2-public-datasets.s3-us-west-2.amazonaws.com/charades/Charades_v1_480.zip"
VIDEO_PREFIX = "Charades_v1_480/"
EXPECTED_QUERIES, EXPECTED_VIDEOS = 3720, 1334          # the published Charades-STA test set
DEFAULT_OUT = Path(__file__).resolve().parent / "data" / "charades_sta"


# ------------------------------------------------------------------ pure helpers (tested)

def parse_annotations(text: str) -> list[dict]:
    """'3MSZA 24.3 30.4##person turn a light on.' -> {video, start_sec, end_sec, query}"""
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        head, _, sentence = line.partition("##")
        video, start, end = head.split()
        rows.append({"video": video, "start_sec": float(start), "end_sec": float(end),
                     "query": sentence.strip()})
    return rows


def parse_lengths(charades_csv: str) -> dict[str, float]:
    """Video id -> length in seconds, from Charades_v1_test.csv."""
    return {r["id"]: float(r["length"]) for r in csv.DictReader(io.StringIO(charades_csv)) if r.get("length")}


def select_videos(rows: list[dict], lengths: dict[str, float], n: int, seed: int = 0,
                  min_len: float = 20.0, max_len: float = 40.0) -> list[str]:
    """n video ids that have annotations and a known length in [min_len, max_len]. Same inputs -> same answer."""
    eligible = sorted({r["video"] for r in rows if min_len <= lengths.get(r["video"], -1) <= max_len})
    return sorted(random.Random(seed).sample(eligible, min(n, len(eligible))))


def build_queries(rows: list[dict], videos: list[str]) -> list[dict]:
    """Our query format (README §9). `video` is the file name: the database knows videos by filename,
    its video_id is a fresh UUID per ingest. Every Charades-STA query is a single-moment description."""
    chosen, out = set(videos), []
    for r in rows:
        if r["video"] in chosen:
            out.append({"id": f"cs{len(out) + 1:04d}", "level": "simple", "query": r["query"],
                        "video": f"{r['video']}.mp4", "start_sec": r["start_sec"], "end_sec": r["end_sec"]})
    return out


# ------------------------------------------------------------------ reading a remote zip with range requests

class RangeFile(io.RawIOBase):
    """A read-only, seekable file backed by HTTP range requests, so `zipfile` can pull single members
    out of a huge remote archive. Reads are done in `block` sized, cached chunks."""

    def __init__(self, size: int, fetch, block: int = 4 * 1024 * 1024):
        self.size, self._fetch, self._block, self._pos = size, fetch, block, 0
        self._cache: dict[int, bytes] = {}
        self.requests = 0

    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self._pos

    def seek(self, offset, whence=0):
        self._pos = {0: offset, 1: self._pos + offset, 2: self.size + offset}[whence]
        return self._pos

    def _get_block(self, index: int) -> bytes:
        if index not in self._cache:
            if len(self._cache) > 8:                       # keep memory small
                self._cache.pop(next(iter(self._cache)))
            start = index * self._block
            self._cache[index] = self._fetch(start, min(start + self._block, self.size) - 1)
            self.requests += 1
        return self._cache[index]

    def read(self, n=-1):
        n = self.size - self._pos if n is None or n < 0 else min(n, self.size - self._pos)
        out = bytearray()
        while n > 0:
            index, offset = divmod(self._pos, self._block)
            chunk = self._get_block(index)[offset:offset + n]
            if not chunk:
                break
            out += chunk
            self._pos += len(chunk)
            n -= len(chunk)
        return bytes(out)

    def readinto(self, buf):
        data = self.read(len(buf))
        buf[:len(data)] = data
        return len(data)


def http_fetch(url: str, retries: int = 4):
    def fetch(start: int, end: int) -> bytes:
        for attempt in range(retries):
            try:
                req = urllib.request.Request(url, headers={"Range": f"bytes={start}-{end}"})
                with urllib.request.urlopen(req, timeout=60) as resp:
                    return resp.read()
            except OSError:
                if attempt == retries - 1:
                    raise
                time.sleep(2 ** attempt)
    return fetch


def remote_size(url: str) -> int:
    with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=60) as resp:
        return int(resp.headers["Content-Length"])


def download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=120) as resp:
        return resp.read()


# ------------------------------------------------------------------ command line

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--videos", type=int, default=150, help="how many videos (default 150, about 1.2 h)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--min-len", type=float, default=20.0)
    ap.add_argument("--max-len", type=float, default=40.0)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--dry-run", action="store_true", help="show the selection and download size, fetch no videos")
    args = ap.parse_args()
    out = args.out
    (out / "videos").mkdir(parents=True, exist_ok=True)

    ann_path = out / "charades_sta_test.txt"
    if not ann_path.exists():
        print("downloading Charades-STA test annotations ...")
        ann_path.write_bytes(download(ANNOTATIONS_URL))
    text = ann_path.read_text(encoding="utf-8")
    rows = parse_annotations(text)
    n_videos = len({r["video"] for r in rows})
    if (len(rows), n_videos) != (EXPECTED_QUERIES, EXPECTED_VIDEOS):
        sys.exit(f"annotation file looks wrong: {len(rows)} queries / {n_videos} videos, "
                 f"expected {EXPECTED_QUERIES} / {EXPECTED_VIDEOS}. Delete {ann_path} and retry.")

    meta_zip = out / "Charades_annotations.zip"
    if not meta_zip.exists():
        print("downloading Charades annotations (video lengths + license, 3.5 MB) ...")
        meta_zip.write_bytes(download(CHARADES_ANNOTATIONS_URL))
    with zipfile.ZipFile(meta_zip) as z:
        lengths = parse_lengths(z.read("Charades/Charades_v1_test.csv").decode("utf-8"))
        (out / "license.txt").write_bytes(z.read("Charades/license.txt"))

    videos = select_videos(rows, lengths, args.videos, args.seed, args.min_len, args.max_len)
    queries = build_queries(rows, videos)
    hours = sum(lengths[v] for v in videos) / 3600

    remote = RangeFile(remote_size(VIDEOS_ZIP_URL), http_fetch(VIDEOS_ZIP_URL))
    with zipfile.ZipFile(remote) as z:                       # reads only the zip's index, not the videos
        infos = {i.filename: i for i in z.infolist()}
        missing = [v for v in videos if f"{VIDEO_PREFIX}{v}.mp4" not in infos]
        if missing:
            sys.exit(f"{len(missing)} selected videos are not in the archive, e.g. {missing[:3]}")
        total = sum(infos[f"{VIDEO_PREFIX}{v}.mp4"].file_size for v in videos)
        print(f"\nselected {len(videos)} videos = {hours:.2f} hours, {len(queries)} queries, "
              f"{total / 1e6:.0f} MB to download (seed {args.seed}, {args.min_len:g}-{args.max_len:g} s each)")
        if args.dry_run:
            print("dry run: no videos downloaded. Licence: non-commercial research use, no redistribution "
                  f"(see {out / 'license.txt'}).")
            return
        for i, v in enumerate(videos, 1):
            info, target = infos[f"{VIDEO_PREFIX}{v}.mp4"], out / "videos" / f"{v}.mp4"
            if target.exists() and target.stat().st_size == info.file_size:
                continue
            tmp = target.with_suffix(".part")
            with z.open(info) as src, open(tmp, "wb") as dst:    # zipfile checks the CRC at the end
                while chunk := src.read(1 << 20):
                    dst.write(chunk)
            tmp.replace(target)
            if i % 10 == 0 or i == len(videos):
                print(f"  {i}/{len(videos)} videos", flush=True)

    with open(out / "queries.jsonl", "w", encoding="utf-8") as f:
        for q in queries:
            f.write(json.dumps(q) + "\n")
    manifest = {"videos": videos, "seed": args.seed, "annotations_sha256": hashlib.sha256(text.encode()).hexdigest()}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(f"done: {out / 'videos'} and {out / 'queries.jsonl'}")


if __name__ == "__main__":
    main()
