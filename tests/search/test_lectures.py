import hashlib

import pytest

from eval import lectures

META = {"files": [{"name": "a.mp4", "size": "5", "sha1": "abc"}, {"name": "b.mp4", "size": "7", "sha1": "def"}]}


def test_expected_file():
    assert lectures.expected_file(META, "b.mp4") == {"size": 7, "sha1": "def"}
    with pytest.raises(KeyError):
        lectures.expected_file(META, "missing.mp4")


def test_sha1_of(tmp_path):
    p = tmp_path / "x.bin"
    p.write_bytes(b"hello")
    assert lectures.sha1_of(p) == hashlib.sha1(b"hello").hexdigest()


def test_urls_and_attribution_cover_every_lecture():
    assert lectures.file_url("MIT6.006S20", "f.mp4") == "https://archive.org/download/MIT6.006S20/f.mp4"
    text = lectures.attribution()
    assert all(item in text for item, *_ in lectures.LECTURES) and "NonCommercial" in text
    assert len(lectures.LECTURES) == 3


def test_all_lectures_are_cc_by_nc_sa():
    assert all("BY-NC-SA" in lic for *_, lic in lectures.LECTURES)
