#!/usr/bin/env python3
"""End-to-end smoke test of the running app (stdlib only).

Runs *inside* the container started from the built image, against the real Kea:
startup, hot reload (SIGHUP), lease deletion, restart and the health check after Kea died. Environment:
  SMOKE_BASE      Web UI base URL            (default http://127.0.0.1:8099)
  SMOKE_DATA_DIR  where Kea keeps its leases (default /config/kea)
Exit code 0 = all good; otherwise the last status/logs are printed and 1 is returned.
"""
import copy
import csv
import json
import os
import signal
import socket
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("SMOKE_BASE", "http://127.0.0.1:8099")
DATA_DIR = os.environ.get("SMOKE_DATA_DIR", "/config/kea")
RUN_DIR = os.environ.get("SMOKE_RUN_DIR", "/run/kea")        # where Kea 3.0 keeps its control sockets
# Kea log message ids that mean "the configuration or the lease file was not accepted".
BAD_LOG_MARKERS = ("CONFIG_LOAD_FAIL", "CONFIG_FAILED", "LEASE_LOAD_ROW_ERROR", "LOAD_ROW_ERROR",
                   "LEASE_LOAD_ERROR", "FATAL")
DEFAULT_V4_HEADER = ("address,hwaddr,client_id,valid_lifetime,expire,subnet_id,fqdn_fwd,fqdn_rev,"
                     "hostname,state,user_context,pool_id")


class Failure(Exception):
    pass


def call(method, path, data=None):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(BASE + path, data=body, method=method)
    if method != "GET":
        req.add_header("Content-Type", "application/json")
        req.data = req.data or b"{}"
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode() or "null")
    except urllib.error.HTTPError as err:
        if err.code == 403:
            raise Failure("the Web UI answered 403 (forbidden): KEA_UI_ALLOWED did not reach the "
                          "server; check that run.sh uses with-contenv")
        try:
            return err.code, json.loads(err.read().decode())
        except ValueError:
            return err.code, None


def wait_for(predicate, what, timeout=60, interval=1.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            value = predicate()
        except Failure:
            raise
        except Exception:
            value = None
        if value:
            return value
        time.sleep(interval)
    raise Failure(f"timed out after {timeout}s waiting for: {what}")


def status():
    return call("GET", "/api/status")[1]


def daemon(name="dhcp4"):
    return status()["daemons"][name]


def health():
    """The status code Home Assistant's watchdog gets (`watchdog` in config.yaml): below 300 means fine."""
    return call("GET", "/api/health")[0]


def log_entries():
    return (call("GET", "/api/logs?limit=3000")[1] or {}).get("entries", [])


def check_log_clean(since_seq, what):
    bad = [e["line"] for e in log_entries() if e["seq"] > since_seq
           and e["source"] != "addon" and any(m in e["line"] for m in BAD_LOG_MARKERS)]
    if bad:
        raise Failure(f"Kea reported a problem after {what}:\n  " + "\n  ".join(bad[:8]))


def last_seq():
    return call("GET", "/api/logs?limit=1")[1]["last_seq"]


def step(message):
    print(f"==> {message}", flush=True)


def apply_settings(settings):
    code, body = call("PUT", "/api/settings", settings)
    if code != 200 or not body.get("ok"):
        raise Failure(f"applying settings failed (HTTP {code}): {body}")
    return body


def kea_command(name, arguments=None, daemon_name="kea4"):
    """One command to the daemon's control socket (what the app itself does), without the app's help."""
    request = {"command": name}
    if arguments is not None:
        request["arguments"] = arguments
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(20)
        sock.connect(os.path.join(RUN_DIR, f"{daemon_name}-ctrl.sock"))
        sock.sendall(json.dumps(request).encode())
        data = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
            try:
                return json.loads(data)
            except ValueError:
                continue
    return json.loads(data)


def control_lease_deletion():
    """Kea's own lease commands: add a lease, see it in the app, delete it through the app without a restart."""
    added = kea_command("lease4-add", {"ip-address": "192.168.1.150", "hw-address": "aa:bb:cc:dd:ee:99",
                                       "subnet-id": 1, "valid-lft": 86400, "hostname": "smoke"})
    if added.get("result") != 0:
        raise Failure(f"Kea refused lease4-add: {added}")
    leases = call("GET", "/api/leases")[1]["dhcp4"]
    mine = [l for l in leases if l["address"] == "192.168.1.150"]
    if not mine or mine[0]["identifier"] != "aa:bb:cc:dd:ee:99" or mine[0]["hostname"] != "smoke":
        raise Failure(f"the lease added through Kea is not listed correctly by /api/leases: {mine}")
    print("    the lease is listed (read through lease4-get-all)")
    pid, mark = daemon()["pid"], last_seq()
    code, body = call("DELETE", "/api/leases/dhcp4/192.168.1.150")
    if code != 200:
        raise Failure(f"deleting the lease failed (HTTP {code}): {body}")
    d = daemon()
    if not d["running"] or d["pid"] != pid:
        raise Failure(f"kea-dhcp4 was restarted by the lease deletion (pid {pid} -> {d['pid']}); it should not be")
    if "192.168.1.150" in [l["address"] for l in call("GET", "/api/leases")[1]["dhcp4"]]:
        raise Failure("the lease is still listed after deletion")
    again = kea_command("lease4-get", {"ip-address": "192.168.1.150"})
    if again.get("result") != 3:
        raise Failure(f"Kea still knows the deleted lease: {again}")
    code, body = call("DELETE", "/api/leases/dhcp4/192.168.1.150")
    if code != 400:
        raise Failure(f"deleting a lease that does not exist should be refused, got HTTP {code}: {body}")
    check_log_clean(mark, "the lease deletion")
    print(f"    deleted without a restart (pid {pid}); deleting it again is refused: {(body or {}).get('errors')}")


def kea_dies():
    """Kill Kea behind the app's back: /api/health has to fail, and Kea has to come back in spite of what it left behind
    (pid file, control socket)."""
    pid, mark = daemon()["pid"], last_seq()
    os.kill(pid, signal.SIGKILL)
    wait_for(lambda: health() == 503, "/api/health to fail after kea-dhcp4 was killed", timeout=10, interval=0.2)
    wait_for(lambda: "exited unexpectedly" in (status()["last_error"] or ""), "the app to report it", timeout=10)
    code, body = call("POST", "/api/restart")
    if code != 200 or not body.get("ok"):
        raise Failure(f"restarting Kea after it was killed failed (HTTP {code}): {body}")
    time.sleep(3)
    d = daemon()
    if health() != 200 or not d["running"] or d["pid"] == pid:
        raise Failure(f"Kea does not run again after it was killed (health {health()}): {d}")
    check_log_clean(mark, "the restart of a killed Kea")
    print(f"    the health check failed while pid {pid} was dead and passes again with pid {d['pid']}")


def agent_call(method, path, token=None, data=None, headers=None, port=8100):
    """A call to the agent API (its own port), as a script or an AI agent would make it."""
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                     data=json.dumps(data).encode() if data is not None else None)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    try:
        with urllib.request.urlopen(request, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode() or "null")
    except urllib.error.HTTPError as err:
        try:
            return err.code, json.loads(err.read().decode())
        except ValueError:
            return err.code, None


def agent_api_flow():
    time.sleep(3)          # the previous step restarted Kea; the app restarts (not reloads) a daemon younger than 2 s
    code, body = call("PUT", "/api/agent/config", {"enabled": True, "port": 8100, "allowed_cidrs": "127.0.0.0/8"})
    if code != 200 or not body["server"]["running"]:
        raise Failure(f"the agent API did not start (HTTP {code}): {body}")
    code, body = call("POST", "/api/agent/tokens", {"name": "smoke", "scopes": ["propose", "apply"]})
    if code != 200:
        raise Failure(f"creating a token failed (HTTP {code}): {body}")
    token = body["secret"]
    if agent_call("GET", "/v1/health")[0] != 401:
        raise Failure("the agent API answered without a token")
    code, body = agent_call("GET", "/v1/health", token)
    if code != 200 or not body["data"]["daemons"]["dhcp4"]["running"]:
        raise Failure(f"/v1/health failed (HTTP {code}): {body}")
    first = body["data"]["revision"]
    pid = daemon()["pid"]
    add = [{"op": "add_reservation", "family": "dhcp4", "subnet_id": 1, "identifier": "aa:bb:cc:dd:ee:77",
            "ip_address": "192.168.1.77", "hostname": "smoke-api"}]

    code, body = agent_call("POST", "/v1/validate", token, {"operations": add})
    if code != 200 or not body["data"]["ok"] or not body["data"]["changes"]:
        raise Failure(f"the dry run (Kea's own test) failed (HTTP {code}): {body}")
    print(f"    dry run ok: {body['data']['changes'][0]}")
    if "smoke-api" in json.dumps(call("GET", "/api/state")[1]["settings"]):
        raise Failure("the dry run changed the settings")

    code, body = agent_call("POST", "/v1/proposals", token, {"operations": add, "note": "smoke test"})
    if code != 201:
        raise Failure(f"proposing failed (HTTP {code}): {body}")
    proposal = body["data"]["id"]
    if "smoke-api" in json.dumps(call("GET", "/api/state")[1]["settings"]):
        raise Failure("a proposal was applied before a person approved it")
    code, body = call("POST", f"/api/agent/proposals/{proposal}/approve")
    if code != 200 or not body["ok"]:
        raise Failure(f"approving the proposal failed (HTTP {code}): {body}")
    if "smoke-api" not in json.dumps(call("GET", "/api/state")[1]["settings"]):
        raise Failure("the approved proposal is not in the settings")
    if daemon()["pid"] != pid or not daemon()["running"]:
        raise Failure("approving a proposal restarted Kea; it should have been reloaded")
    print("    proposal approved and applied by a reload (same Kea process)")

    stale = agent_call("PUT", "/v1/settings", token, {"settings": call("GET", "/api/state")[1]["settings"]},
                       {"If-Match": "000000000000"})
    if stale[0] != 412:
        raise Failure(f"a stale If-Match was not refused: {stale}")
    code, body = agent_call("POST", "/v1/rollback", token, {"revision": first, "note": "smoke test"})
    if code != 200:
        raise Failure(f"rollback failed (HTTP {code}): {body}")
    if "smoke-api" in json.dumps(call("GET", "/api/state")[1]["settings"]):
        raise Failure("the rollback left the reservation in place")
    print(f"    rolled back to revision {first}")

    code, _ = call("PUT", "/api/agent/config", {"enabled": False, "port": 8100, "allowed_cidrs": "127.0.0.0/8"})
    try:
        agent_call("GET", "/v1/health", token)
        raise Failure("the agent API still answers after it was switched off")
    except urllib.error.URLError:
        print("    switched off again: the port is closed")


def run():
    step("a fresh install serves nothing until the first Save & apply")
    first = wait_for(lambda: call("GET", "/api/state")[1], "the Web UI to answer", timeout=90)
    st = first["status"]
    if not st.get("awaiting_setup"):
        raise Failure(f"a fresh install should wait for the first Save & apply: {st}")
    time.sleep(3)
    if daemon()["running"] or any(e["source"] == "dhcp4" for e in log_entries()):
        raise Failure("kea-dhcp4 was started on a fresh install, before anything was saved")
    code, body = call("POST", "/api/restart")
    if code == 200:
        raise Failure("Restart Kea started Kea although nothing has been saved yet")
    if health() != 200:
        raise Failure("the health check fails before the first save, so Home Assistant's watchdog would restart the app "
                      "again and again")
    print(f"    waiting for setup, Kea not started; Restart is refused: {(body or {}).get('errors', ['?'])[0][:80]}")

    step("the first Save & apply starts Kea DHCPv4")
    result = apply_settings(first["settings"])
    if result["action"] != "restarted":
        raise Failure(f"the first save should start Kea, got action {result['action']!r}")
    if status().get("awaiting_setup"):
        raise Failure("still waiting for setup after the first save")

    def started():
        st = status()
        if st["daemons"]["dhcp4"]["running"]:
            return True
        if st["daemons"]["dhcp4"]["exit_code"] is not None or st["last_error"]:
            raise Failure("kea-dhcp4 exited right after starting: " + str(st["last_error"]))
        return False

    wait_for(started, "kea-dhcp4 running", timeout=90)
    d = daemon()
    if not d["installed"]:
        raise Failure("kea-dhcp4 is not installed in the image")
    v4_lines = [e["line"] for e in log_entries() if e["source"] == "dhcp4"]
    print(f"    kea-dhcp4 pid {d['pid']}, {len(v4_lines)} log lines; first: {v4_lines[0][:140] if v4_lines else '-'}")
    time.sleep(3)          # the app restarts (rather than signals) a daemon younger than 2 s
    if not daemon()["running"]:
        raise Failure("kea-dhcp4 exited shortly after start")
    check_log_clean(0, "startup")
    if health() != 200:
        raise Failure("the health check fails although Kea is running")

    step("hot reload: apply a feature-rich configuration (same process, no restart)")
    settings = call("GET", "/api/state")[1]["settings"]
    rich = copy.deepcopy(settings)
    sub = rich["dhcp4"]["subnets"][0]
    sub["pools"].append({"start": "192.168.1.10", "end": "192.168.1.20"})
    rich["global"].update(authoritative=True, allow_shared_ips=True)
    sub.update(domain_name="home.lan", domain_search="home.lan, lan", ntp_servers="192.168.1.2, no-such-host.invalid",
               lease_time=3600, max_lease_time=7200,
               custom_options=[{"name": "tftp-server-name", "data": "192.168.1.5"}],
               reservations=[{"hw_address": "aa:bb:cc:dd:ee:01", "ip_address": "192.168.1.50",
                              "hostname": "nas_1"},
                             {"hw_address": "aa:bb:cc:dd:ee:02", "ip_address": "192.168.1.50",
                              "hostname": "nas_1-wifi"}])
    pid, mark = daemon()["pid"], last_seq()
    result = apply_settings(rich)
    if result["action"] != "reloaded":
        raise Failure(f"expected action 'reloaded', got {result['action']!r}")
    if not any("no-such-host.invalid" in w for w in result.get("warnings", [])):
        raise Failure(f"a host name that cannot be resolved should be reported as a warning: {result.get('warnings')}")
    time.sleep(4)
    d = daemon()
    if not d["running"] or d["pid"] != pid:
        raise Failure(f"kea-dhcp4 did not survive the reload (running={d['running']}, pid {pid} -> {d['pid']})")
    check_log_clean(mark, "the SIGHUP reload")
    if status().get("control_api"):
        if not any("(control channel)" in e["line"] for e in log_entries() if e["seq"] > mark and e["source"] == "addon"):
            raise Failure("the reload did not go through Kea's control channel although it is switched on")
        print("    the reload went through the control channel (config-reload)")
    else:
        print("    NOTICE: the control channel is off (no lease hook installed); the reload used SIGHUP")
    reload_lines = [e["line"] for e in log_entries() if e["seq"] > mark and e["source"] == "dhcp4"]
    print(f"    still running as pid {pid}; Kea logged {len(reload_lines)} lines after the signal")

    # Real Kea 3.0.3 already rejects this in `kea -t`, so this checks the refusal and that nothing changed; the
    # watch-and-roll-back path for a config that passes `-t` but cannot run is covered by the unit tests (fake Kea).
    step("a configuration Kea cannot run is refused and the previous one restored")
    good_interface = status()["interface"]
    bad = copy.deepcopy(rich)
    bad["global"]["interface"] = "nonexistent0"
    code, body = call("PUT", "/api/settings", bad)
    if code == 200 and body.get("ok"):
        raise Failure("an interface that does not exist was accepted")
    first_error = ((body or {}).get("errors") or ["(no message)"])[0].splitlines()[0]
    print(f"    refused (HTTP {code}): {first_error[:150]}")
    wait_for(lambda: daemon()["running"], "kea-dhcp4 running again after the rollback", timeout=60)
    if status()["interface"] != good_interface:
        raise Failure(f"the interface changed to {status()['interface']!r} although the apply was refused")
    saved_interface = call("GET", "/api/state")[1]["settings"]["global"]["interface"]
    if saved_interface != good_interface:
        raise Failure(f"settings.json kept the refused interface {saved_interface!r}")
    time.sleep(3)
    if not daemon()["running"]:
        raise Failure("kea-dhcp4 is not running after the rollback")
    print(f"    still running on {good_interface}, settings unchanged")

    if status().get("control_api"):
        step("lease deletion through Kea's control channel (no restart)")
        control_lease_deletion()
    else:
        step("lease deletion: Kea must accept the lifetime-0 row we append")
        lease_file = os.path.join(DATA_DIR, "kea-leases4.csv")
        if os.path.isfile(lease_file):
            with open(lease_file, newline="", encoding="utf-8") as fh:
                header = next(csv.reader(fh))
        else:
            header = DEFAULT_V4_HEADER.split(",")
            with open(lease_file, "w", newline="", encoding="utf-8") as fh:
                csv.writer(fh, lineterminator="\n").writerow(header)
        # Kea parses every non-text column as a number, so an empty value (e.g. pool_id) makes it
        # discard the row ("bad lexical cast"). Real Kea writes 0 there; do the same.
        text_columns = {"address", "hwaddr", "client_id", "hostname", "user_context", "duid"}
        row = {name: ("" if name in text_columns else "0") for name in header}
        row.update(address="192.168.1.150", hwaddr="aa:bb:cc:dd:ee:99", valid_lifetime="86400",
                   expire=str(int(time.time()) + 86400), subnet_id="1", hostname="smoke")
        with open(lease_file, "a", newline="", encoding="utf-8") as fh:
            csv.DictWriter(fh, fieldnames=header, lineterminator="\n").writerow(row)
        leases = call("GET", "/api/leases")[1]["dhcp4"]
        if "192.168.1.150" not in [l["address"] for l in leases]:
            raise Failure("the seeded lease is not listed by /api/leases")
        pid, mark = daemon()["pid"], last_seq()
        code, body = call("DELETE", "/api/leases/dhcp4/192.168.1.150")
        if code != 200:
            raise Failure(f"deleting the lease failed (HTTP {code}): {body}")
        wait_for(lambda: daemon()["running"] and daemon()["pid"] != pid, "kea-dhcp4 restarted after the delete")
        time.sleep(4)
        if not daemon()["running"]:
            raise Failure("kea-dhcp4 died after reading the lease file with the deleted-lease row")
        try:
            check_log_clean(mark, "the lease deletion")
        except Failure as exc:
            with open(lease_file, encoding="utf-8") as fh:
                tail = fh.read().splitlines()
            raise Failure(f"{exc}\n  lease file header : {tail[0] if tail else '(empty)'}\n"
                          + "\n".join(f"  lease file row {i}  : {line}" for i, line in enumerate(tail[1:][-4:], 1)))
        if "192.168.1.150" in [l["address"] for l in call("GET", "/api/leases")[1]["dhcp4"]]:
            raise Failure("the lease is still listed after deletion")

    step("restart endpoint")
    pid = daemon()["pid"]
    code, body = call("POST", "/api/restart")
    if code != 200 or not body.get("ok"):
        raise Failure(f"restart failed (HTTP {code}): {body}")
    wait_for(lambda: daemon()["running"] and daemon()["pid"] != pid, "kea-dhcp4 restarted")

    step("Kea dies on its own: the health check for Home Assistant's watchdog fails until it runs again")
    kea_dies()

    step("agent API: token, dry run, proposal approved by a person, rollback")
    agent_api_flow()

    step("DHCPv6 (best effort: IPv6 support of CI runners and containers varies)")
    v6 = copy.deepcopy(rich)
    v6["global"]["enable_dhcp6"] = True
    v6["dhcp6"]["subnets"][0].update(
        domain_search="home.lan", ntp_servers="2001:db8::123, ff05::101, pool.example",
        pd_pools=[{"prefix": "2001:db8:1::", "prefix_len": 48, "delegated_len": 64}])
    apply_settings(v6)
    try:
        wait_for(lambda: daemon("dhcp6")["running"], "kea-dhcp6 running", timeout=20)
        print("    kea-dhcp6 is running")
    except Failure as exc:
        print(f"    NOTICE: {exc} (not a failure; the config itself was accepted by `kea-dhcp6 -t`)")
        for e in [e for e in log_entries() if e["source"] == "dhcp6"][-5:]:
            print("      " + e["line"][:160])


def main(test=run, name="SMOKE TEST"):
    try:
        test()
        print(f"\n{name} PASSED")
        return 0
    except Failure as exc:
        print(f"\n{name} FAILED: {exc}", file=sys.stderr)
    except Exception as exc:                      # unexpected: still show the diagnostics
        print(f"\n{name} ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
    try:
        print("--- status ---\n" + json.dumps(status(), indent=2), file=sys.stderr)
        print("--- last 60 log lines ---", file=sys.stderr)
        for e in log_entries()[-60:]:
            print(f"[{e['source']}] {e['line']}", file=sys.stderr)
    except Exception as exc:
        print(f"(could not collect diagnostics: {exc})", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
