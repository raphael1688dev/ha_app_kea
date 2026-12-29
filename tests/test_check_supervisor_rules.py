"""The download part of scripts/check_supervisor_rules.py (CI runs the check itself against the live source)."""
import importlib.util
import io
import os
import urllib.error

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
spec = importlib.util.spec_from_file_location(
    "check_supervisor_rules", os.path.join(ROOT, "scripts", "check_supervisor_rules.py"))
rules = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rules)


def http_error(code):
    return urllib.error.HTTPError("https://example.test/x", code, "error", {}, io.BytesIO())


@pytest.fixture
def server(monkeypatch):
    """`answers` are given one after the other: an exception is raised, bytes are the file.
    `pauses` collects how long the script would have waited."""
    class Server:
        def __init__(self):
            self.answers, self.pauses = [], []

        def open(self, url, timeout):
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return io.BytesIO(answer)

    fake = Server()
    monkeypatch.setattr(rules.urllib.request, "urlopen", fake.open)
    monkeypatch.setattr(rules.time, "sleep", fake.pauses.append)
    return fake


@pytest.mark.parametrize("error", [http_error(503), http_error(429), urllib.error.URLError("no route"),
                                   TimeoutError("timed out"), ConnectionResetError("reset")])
def test_a_passing_error_is_retried(server, error):
    server.answers = [error, error, b"source"]
    assert rules.fetch("main", "supervisor/const.py") == "source"
    assert server.pauses == [2, 5]


def test_it_gives_up_after_the_last_pause(server):
    server.answers = [http_error(503)] * 9
    with pytest.raises(urllib.error.HTTPError):
        rules.fetch("main", "supervisor/const.py")
    assert server.pauses == [2, 5, 15, 30] and len(server.answers) == 4


def test_a_missing_file_is_reported_at_once(server):
    server.answers = [http_error(404), b"never asked for"]
    with pytest.raises(urllib.error.HTTPError):
        rules.fetch("main", "supervisor/moved.py")
    assert server.pauses == [] and len(server.answers) == 1
