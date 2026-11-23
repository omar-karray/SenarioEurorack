#!/usr/bin/env python3
"""Where the staged routing stands, at any time (also while run_stages.py is running).

  routing_status.py                 one block per stage that has finished (DRC errors, open connections by role) and the job that is running now
  routing_status.py --nets STAGE    the open connections of a finished stage, net by net (STAGE = s1, s1b, s2, s3)
  routing_status.py --svg STAGE     write routing/staged6/STAGE.svg (copper layers + board outline) to look at in a browser; or open routing/staged6/STAGE_out.kicad_pcb in KiCad

Reads routing/staged6/<stage>_drc.json (written by run_stages.py after each stage) and the Freerouting server's REST API. Run from SenarioHW/Kicad with the system python3."""
import argparse
import collections
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import netroles as NR
import toolenv as TE

KDIR = Path(__file__).resolve().parent.parent
OUT = KDIR / "routing" / "staged6"
STAGES = [("s1", "power"), ("s1b", "power leftovers"), ("s2", "audio / CV"), ("s3", "other signals")]
BAD = ("clearance", "shorting_items", "hole_clearance", "copper_edge_clearance")

ap = argparse.ArgumentParser()
ap.add_argument("--nets", metavar="STAGE")
ap.add_argument("--svg", metavar="STAGE")
a = ap.parse_args()


def load(stage):
    f = OUT / f"{stage}_drc.json"
    return json.load(open(f)) if f.exists() else None


def open_by_net(d):
    c = collections.Counter()
    for x in d["unconnected_items"]:
        ds = x["items"][0]["description"]
        c[ds.split("[")[1].split("]")[0] if "[" in ds else "?"] += 1
    return c


if a.nets:
    d = load(a.nets)
    if not d:
        sys.exit(f"stage {a.nets} has no DRC report yet")
    by = open_by_net(d)
    for role in ("plane", "rail", "audio", "signal"):
        rows = sorted((n, v) for n, v in by.items() if NR.role(n) == role)
        if rows:
            print(f"{role}: " + ", ".join(f"{n} {v}" for n, v in rows))
    sys.exit(0)

if a.svg:
    board = OUT / f"{a.svg}_out.kicad_pcb"
    if not board.exists():
        sys.exit(f"{board} does not exist yet")
    out = OUT / f"{a.svg}.svg"
    r = subprocess.run([TE.KICAD_CLI, "pcb", "export", "svg", "--layers", "F.Cu,In2.Cu,B.Cu,Edge.Cuts", "--mode-single", "--exclude-drawing-sheet", "-o", str(out), str(board)], capture_output=True, text=True)
    print(out if out.exists() else "svg export failed: " + (r.stdout + r.stderr)[-300:])
    sys.exit(0)

for stage, label in STAGES:
    d = load(stage)
    if not d:
        continue
    types = collections.Counter(v["type"] for v in d["violations"])
    bad = {k: types[k] for k in BAD if types[k]}
    by = open_by_net(d)
    roles = collections.Counter()
    for n, v in by.items():
        roles["unknown" if n == "?" else NR.role(n)] += v
    print(f"[{stage}] {label}: DRC errors {bad or 'none'}; open connections: plane nets {roles['plane']}, rails {roles['rail']}, audio/CV {roles['audio']}, other signals {roles['signal']}")

try:
    req = urllib.request.Request(f"http://127.0.0.1:{TE.freerouting_port()}/v1/jobs/list/all", headers={"Freerouting-Profile-ID": TE.FREEROUTING_PROFILE, "Freerouting-Environment-Host": TE.FREEROUTING_HOST})
    jobs = json.load(urllib.request.urlopen(req, timeout=10))
    live = [j for j in jobs if j.get("state") in ("RUNNING", "READY_TO_START", "QUEUED", "STOPPING")]
    for j in live:
        r2 = urllib.request.Request(f"http://127.0.0.1:{TE.freerouting_port()}/v1/jobs/{j['id']}?compact=true", headers=req.headers)
        d = json.load(urllib.request.urlopen(r2, timeout=10))
        print(f"running now: {d.get('name')} | pass {d.get('current_pass')} | unrouted connections {d.get('statistics', {}).get('unrouted_connections')} | {int(d.get('duration_seconds') or 0)} s")
    if not live:
        print("no Freerouting job is running")
except Exception as e:
    print(f"(Freerouting server not reachable: {e})")
