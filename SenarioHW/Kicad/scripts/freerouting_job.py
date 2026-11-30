#!/usr/bin/env python3
"""One Freerouting job through the local server's REST API (no MCP needed), start to finish, with the whole job specification declared up front.

  freerouting_job.py in.dsn out.ses --name NAME --layers 1,0,1,0,0,1 [--port 59644] [--max-minutes 45] [--poll 20]

  1. create a session, enqueue the job, upload the DSN
  2. send the complete settings (layers routable 1 / 0 in DSN layer order, neckdown off, optimizer off, fanout off, vias allowed)
  3. read the job back and STOP if any of those settings did not stick (a job is never started with a wrong spec)
  4. start, poll every --poll seconds (state, pass, unrouted connections), and when the job is COMPLETED download the session to out.ses
  5. if it runs longer than --max-minutes: cancel and download the partial result immediately (while the job is still STOPPING), as a cancelled job's output goes away

Exit code 0 when the session was written. Prints one line per poll; the last line is the final count of unrouted connections.
The server port is the one in the `--api_server.endpoints` of the Freerouting process (ps aux | grep freerouting)."""
import argparse
import base64
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import toolenv as TE

ap = argparse.ArgumentParser()
ap.add_argument("dsn")
ap.add_argument("ses")
ap.add_argument("--name", default="Senario job")
ap.add_argument("--layers", required=True, help="comma list, one 1 / 0 per DSN layer in order (F.Cu, In1.Cu, ..., B.Cu): 1 = routable")
ap.add_argument("--port", type=int, default=None, help="REST port (default: found from the running Freerouting server)")
ap.add_argument("--max-minutes", type=float, default=45)
ap.add_argument("--poll", type=float, default=20)
a = ap.parse_args()

PORT = a.port or TE.freerouting_port()
BASE = f"http://127.0.0.1:{PORT}/v1"
PROFILE = TE.FREEROUTING_PROFILE        # one fixed profile id for every job of this project: the server shows a job only to the profile that made it, so a later call
                                                      # (cancel, list, download) from another shell or tool can reach it with the same header
HEAD = {"Content-Type": "application/json", "Freerouting-Profile-ID": PROFILE, "Freerouting-Environment-Host": TE.FREEROUTING_HOST}


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, headers=HEAD, data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def must(method, path, body=None):
    st, js = call(method, path, body)
    if st >= 300:
        sys.exit(f"{method} {path} -> HTTP {st}: {str(js)[:300]}")
    return js


layers = [bool(int(x)) for x in a.layers.split(",")]
sess = must("POST", "/sessions/create")["id"]
job = must("POST", "/jobs/enqueue", {"session_id": sess, "name": a.name, "priority": "NORMAL"})["id"]
must("POST", f"/jobs/{job}/input", {"filename": a.name.replace(" ", "_") + ".dsn", "data": base64.b64encode(open(a.dsn, "rb").read()).decode()})
settings = {"automaticNeckdown": False, "viasAllowed": True, "maxThreads": 7,
            "autorouter": {"enabled": True, "maxThreads": 7}, "fanout": {"enabled": False}, "optimizer": {"enabled": False},
            "layers": [{"routable": x} for x in layers]}
must("POST", f"/jobs/{job}/settings", settings)

# read the job back: refuse to start on a wrong spec
d = must("GET", f"/jobs/{job}")
rs = d.get("router_settings", {})
got = [bool(x.get("routable")) for x in rs.get("layers", [])]
checks = {"layers": got == layers, "neckdown off": rs.get("automatic_neckdown") is False, "optimizer off": rs.get("optimizer", {}).get("enabled") is False,
          "fanout off": rs.get("fanout", {}).get("enabled") is False, "autorouter on": rs.get("autorouter", {}).get("enabled") is True}
nl = d.get("input", {}).get("statistics", {}).get("layers", {}).get("total_count")
checks["DSN layer count"] = nl == len(layers)
print(f"job id {job} (cancel: curl -X PUT -H 'Freerouting-Profile-ID: {PROFILE}' -H 'Freerouting-Environment-Host: KiCad/10.0' http://127.0.0.1:{PORT}/v1/jobs/{job}/cancel)", flush=True)
print(f"job {job[:6].upper()} ({a.name}): spec read back: " + ", ".join(f"{k} {'ok' if v else 'WRONG'}" for k, v in checks.items()), flush=True)
if not all(checks.values()):
    sys.exit(f"spec did not stick (layers asked {layers}, got {got}, DSN has {nl} layers): job NOT started")
must("PUT", f"/jobs/{job}/start")

t0 = time.time()
last = None
cancelled = False
while True:
    time.sleep(a.poll)
    d = must("GET", f"/jobs/{job}?compact=true")
    st = d.get("state")
    stat = d.get("statistics", {})
    last = stat.get("unrouted_connections", last)
    print(f"{int(time.time() - t0):5d}s state {st} pass {d.get('current_pass')} unrouted {stat.get('unrouted_connections')}", flush=True)
    if st in ("COMPLETED", "TIMED_OUT", "TERMINATED", "INVALID", "CANCELLED"):
        break
    if time.time() - t0 > a.max_minutes * 60 and not cancelled:
        print("time limit: cancelling and taking the partial result", flush=True)
        call("PUT", f"/jobs/{job}/cancel")
        cancelled = True
        for _ in range(10):                      # download right away, while STOPPING
            stc, js = call("GET", f"/jobs/{job}/output")
            if stc in (200, 202) and js and js.get("data"):
                open(a.ses, "wb").write(base64.b64decode(js["data"]))
                print(f"partial session written to {a.ses}; unrouted {last}")
                sys.exit(0)
            time.sleep(1)
        sys.exit("cancelled, but no output could be downloaded")

stc, js = call("GET", f"/jobs/{job}/output")
if stc not in (200, 202) or not js or not js.get("data"):
    sys.exit(f"job ended in state {st}, output HTTP {stc}: {str(js)[:200]}")
open(a.ses, "wb").write(base64.b64decode(js["data"]))
print(f"done: state {st}, session written to {a.ses}, unrouted connections {last}")
