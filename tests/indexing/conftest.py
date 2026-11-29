"""Shared fakes for indexing tests."""
import pytest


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


@pytest.fixture
def fake_conn():
    """Records every SQL call; fails the test if anything commits (save_segment must not)."""
    return FakeConn()
