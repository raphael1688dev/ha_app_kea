"""The filter boxes of the Web UI (reservations, leases): which text finds which device.

The comparison lives in kea/app/static/index.html, so it is run with Node.js. Without Node.js the tests are skipped;
CI sets REQUIRE_NODE=1 for the unit tests: there a missing Node.js must fail, never skip silently.
"""
import json
import os
import re
import shutil
import subprocess

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
NODE = shutil.which("node")
REQUIRED = bool(os.environ.get("REQUIRE_NODE"))
pytestmark = pytest.mark.skipif(not NODE and not REQUIRED, reason="Node.js is not installed")

MAC = "0e:0a:0b:0c:0d:0e"
CAMERA = "0c:a6:4c:e0:e3:30"
DUID = "00:01:00:01:2a:00:00:00:0c:a6:4c:00:00:10"

# (what is typed, MAC/DUID of the row, its IP, its hostname, is the row shown?)
CASES = [
    # the two spellings the owner asked about, and the full one
    ("0E:a:b:c:d:e", MAC, "", "", True),
    ("0e:0a:0b:c:d:e", MAC, "", "", True),
    ("0e:0a:0b:0c:0d:0e", MAC, "", "", True),
    # other separators, only a part of the address, no separators
    ("0E-A-B-C-D-E", MAC, "", "", True),
    ("0e 0a 0b", MAC, "", "", True),
    ("a:b:c", MAC, "", "", True),
    ("e:a:b", MAC, "", "", True),
    (":a:b", MAC, "", "", True),
    ("0e0a0b", MAC, "", "", True),
    ("0ca64c", CAMERA, "", "", True),
    ("0C-A6-4C", CAMERA, "", "", True),
    ("c:a6:4c", CAMERA, "", "", True),
    # while typing: the row stays through every keystroke, also with "-" and with zeros left out
    ("0e:a:", MAC, "", "", True),
    ("0c:a", CAMERA, "", "", True),
    ("0C-A6-4C-E0-E3-3", CAMERA, "", "", True),
    ("c:a6:4c:e0:e3:3", CAMERA, "", "", True),
    ("0:1:0:1:2a:0:0:0:c:a6:4c:0:0:1", DUID, "", "", True),
    # a row that was typed but not saved yet may be in any spelling the editor accepts
    ("0e:0a:0b", "0e:a:b:c:d:e", "", "", True),
    ("0c:a6:4c", "0ca64ce0e330", "", "", True),
    ("0c:a6:4c", "0ca6.4ce0.e330", "", "", True),
    ("0ca64c", "0CA6.4CE0.E330", "", "", True),
    ("c:a6", "0C-A6-4C-E0-E3-30", "", "", True),
    # IP and hostname, in any case
    (".131", CAMERA, "192.168.88.131", "cam", True),
    ("TL-IPC48DW", "60:a3:e3:fa:a2:e2", "192.168.88.146", "tl-ipc48dw-j264166001418", True),
    ("tl-ipc", "60:a3:e3:fa:a2:e2", "192.168.88.146", "TL-IPC48DW-J264166001418", True),
    ("fd00::10", DUID, "fd00::10", "", True),
    ("", MAC, "", "", True),
    # a different address is not found
    ("0e:a:b:c:d:e", "e0:a0:b0:c0:d0:e0", "", "", False),
    ("0e:a:b", "0e:ab:11:22:33:44", "", "", False),
    ("0e:0a:0b:0c:0d:0e", "0e:0a:0b:0c:0d:1e", "", "", False),
    ("nas-1", "aa:bb:cc:dd:ee:ff", "192.168.1.9", "printer", False),
    ("a:b", "", "192.168.1.9", "printer", False),
    # part of an IP is not looked up in MAC addresses/DUIDs (found in 2.6.15 before it was released)
    ("113", "0c:a6:4c:11:33:77", "192.168.1.117", "thermostat", False),
    ("1.13", "0c:a6:4c:11:33:77", "192.168.1.117", "thermostat", False),
    ("::10", DUID, "fd00::20", "", False),
    ("fd00::10", DUID, "fd00::20", "", False),
]

RUNNER = """
const cases = JSON.parse(require("fs").readFileSync(0, "utf8"));
console.log(JSON.stringify(cases.map(([q, id, ip, name]) => filterMatches(q.trim().toLowerCase(), id, ip, name))));
"""


@pytest.fixture(scope="module")
def shown():
    assert NODE, "REQUIRE_NODE is set but Node.js is not installed"
    with open(os.path.join(ROOT, "kea", "app", "static", "index.html"), encoding="utf-8") as fh:
        page = fh.read()
    section = re.search(r"// -+ text filters[^\n]*\n(.*?)\n// -+ subnet editor", page, re.S)
    assert section, "the 'text filters' section of index.html was not found"
    # Both filter boxes must use it, with the text trimmed and in lower case, as RUNNER does.
    for call in ('const q = (resFilter[key] || "").trim().toLowerCase();',
                 "filterMatches(q, r[idKey], r.ip_address, r.hostname)",
                 "const q = leaseView.filter.trim().toLowerCase();",
                 "filterMatches(q, l.identifier, l.address, l.hostname)"):
        assert call in page, call
    # Row numbers count from 1 over the whole list, like the ones in the error messages (test_settings.py).
    assert 's.reservations.map((r, i) => h("tr", {},\n    h("td", { class: "num" }, i + 1),' in page
    result = subprocess.run([NODE, "-e", section.group(1) + RUNNER], input=json.dumps([c[:4] for c in CASES]),
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize("index", range(len(CASES)), ids=[f"{c[0]!r} in {c[1] or c[3]!r}" for c in CASES])
def test_filter_finds_the_right_rows(index, shown):
    typed, ident, ip, name, expected = CASES[index]
    assert shown[index] is expected, f"typing {typed!r}: row {ident} / {ip} / {name}"
