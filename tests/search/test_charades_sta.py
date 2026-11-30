import io
import zipfile

from eval import charades_sta as cs

ANN = """3MSZA 24.3 30.4##person turn a light on.
3MSZA 24.3 30.4##person flipped the light switch near the door.
AMT7R 4.3 12.5##a person is putting a picture onto the wall.
ZZZZ1 1.0 2.0##person sits down.
"""
LENGTHS = {"3MSZA": 30.0, "AMT7R": 25.0, "ZZZZ1": 5.0}      # ZZZZ1 is too short, and ZZZZ2 has no length


def test_parse_annotations():
    rows = cs.parse_annotations(ANN)
    assert len(rows) == 4 and rows[0] == {"video": "3MSZA", "start_sec": 24.3, "end_sec": 30.4,
                                          "query": "person turn a light on."}


def test_selection_filters_by_length_and_is_deterministic():
    rows = cs.parse_annotations(ANN)
    assert cs.select_videos(rows, LENGTHS, 10, seed=0) == ["3MSZA", "AMT7R"]
    big = {f"V{i}": 30.0 for i in range(100)}
    many = [{"video": v, "start_sec": 0, "end_sec": 1, "query": "x"} for v in big]
    a, b = cs.select_videos(many, big, 10, seed=1), cs.select_videos(many, big, 10, seed=1)
    assert a == b and len(a) == 10 and a != cs.select_videos(many, big, 10, seed=2)


def test_build_queries_format():
    rows = cs.parse_annotations(ANN)
    qs = cs.build_queries(rows, ["3MSZA"])
    assert [q["id"] for q in qs] == ["cs0001", "cs0002"]
    assert qs[0] == {"id": "cs0001", "level": "simple", "query": "person turn a light on.",
                     "video": "3MSZA.mp4", "start_sec": 24.3, "end_sec": 30.4}


def test_parse_lengths():
    assert cs.parse_lengths("id,length\nAAA,12.5\nBBB,\n") == {"AAA": 12.5}


def test_range_file_extracts_one_member_without_reading_the_rest():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for i in range(50):
            z.writestr(f"Charades_v1_480/V{i}.mp4", bytes([i]) * 20000)
    data = buf.getvalue()
    fetched = []

    def fetch(start, end):
        fetched.append((start, end))
        return data[start:end + 1]

    remote = cs.RangeFile(len(data), fetch, block=16384)
    with zipfile.ZipFile(remote) as z:
        assert len(z.infolist()) == 50
        with z.open("Charades_v1_480/V7.mp4") as f:
            assert f.read() == bytes([7]) * 20000
    assert sum(e - s + 1 for s, e in fetched) < len(data) / 2          # only part of the archive was read
