"""Download the openly licensed lecture recordings used for the speech half of the evaluation.

    uv run python -m eval.lectures            # downloads about 366 MB into eval/data/lectures/

Three full lectures from MIT OpenCourseWare, published on the Internet Archive under Creative Commons
BY-NC-SA (non-commercial, attribution, share-alike). Each file is checked against the size and SHA-1 that
the archive lists for it. Resumable: finished files are skipped, partial ones continue where they stopped.
Standard library only. Attribution text is written next to the videos (use it in the report).
"""
import argparse
import hashlib
import json
import urllib.request
from pathlib import Path

DEFAULT_OUT = Path(__file__).resolve().parent / "data" / "lectures"

# (archive item, file name, course title, licence)
LECTURES = [
    ("MIT6.006S20", "MIT6_006S20_02_04_Lecture_1_300k.mp4",
     "MIT 6.006 Introduction to Algorithms, Spring 2020, Lecture 1", "CC BY-NC-SA 4.0"),
    ("MIT6.006S20", "MIT6_006S20_02_06_Lecture_2_300k.mp4",
     "MIT 6.006 Introduction to Algorithms, Spring 2020, Lecture 2", "CC BY-NC-SA 4.0"),
    ("MIT6.172F18", "MIT6_172F18_lecture_01_300k.mp4",
     "MIT 6.172 Performance Engineering of Software Systems, Fall 2018, Lecture 1", "CC BY-NC-SA 4.0"),
]


def file_url(item: str, name: str) -> str:
    return f"https://archive.org/download/{item}/{name}"


def expected_file(metadata: dict, name: str) -> dict:
    """Size and SHA-1 the archive lists for `name`. Raises KeyError if the file is not in the item."""
    for f in metadata["files"]:
        if f["name"] == name:
            return {"size": int(f["size"]), "sha1": f["sha1"]}
    raise KeyError(f"{name} is not listed in the archive item")


def sha1_of(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def attribution(lectures=LECTURES) -> str:
    lines = ["These recordings are from MIT OpenCourseWare (https://ocw.mit.edu), published on the Internet Archive,",
             "and are used under Creative Commons Attribution-NonCommercial-ShareAlike licences",
             "(https://creativecommons.org/licenses/by-nc-sa/4.0/). Copyright MIT and the lecturers. Not modified.", ""]
    lines += [f"- {title} ({lic}): https://archive.org/details/{item}" for item, _, title, lic in lectures]
    return "\n".join(lines) + "\n"


def fetch_metadata(item: str) -> dict:
    with urllib.request.urlopen(f"https://archive.org/metadata/{item}", timeout=60) as resp:
        return json.load(resp)


def download(url: str, target: Path, size: int) -> None:
    """Download with resume (HTTP Range) into target.part, then rename."""
    part = target.with_suffix(target.suffix + ".part")
    have = part.stat().st_size if part.exists() else 0
    if have < size:
        req = urllib.request.Request(url, headers={"Range": f"bytes={have}-"} if have else {})
        with urllib.request.urlopen(req, timeout=120) as resp, open(part, "ab" if have else "wb") as out:
            while chunk := resp.read(1 << 20):
                out.write(chunk)
    part.replace(target)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "ATTRIBUTION.txt").write_text(attribution(), encoding="utf-8")
    metadata = {}
    for item, name, title, _ in LECTURES:
        target = args.out / name
        meta = metadata.setdefault(item, fetch_metadata(item))
        want = expected_file(meta, name)
        if target.exists() and target.stat().st_size == want["size"] and sha1_of(target) == want["sha1"]:
            print(f"ok (already there)  {name}")
            continue
        print(f"downloading {name}  {want['size'] / 1e6:.0f} MB  ({title})", flush=True)
        download(file_url(item, name), target, want["size"])
        if target.stat().st_size != want["size"] or sha1_of(target) != want["sha1"]:
            target.unlink()
            raise SystemExit(f"{name}: size or SHA-1 does not match the archive's listing; deleted. Run again.")
        print(f"verified            {name}", flush=True)
    print(f"done: {args.out}")


if __name__ == "__main__":
    main()
