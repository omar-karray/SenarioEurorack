#!/usr/bin/env python3
"""Stop a stalled Freerouting job and keep what it has: salvage_stage.py STAGE   (STAGE = s1, s1b, s2, s3 ...; run from SenarioHW/Kicad with the system python3)

  1. download the partial session of the running job (while it is still running: the output is there), write routing/staged6/STAGE.ses
  2. cancel the job (the stage runner then ends with an error: that is expected, the rest is done here)
  3. import the session into routing/staged6/STAGE_in.kicad_pcb (route_stage.py ses: the fixed copper is put back) -> STAGE_out.kicad_pcb
  4. DRC with the zones refilled -> STAGE_drc.json, and one summary line (the same one the runner prints)
The later stages of the runner are NOT run: start them with run_stages.py --board routing/staged6/STAGE_out.kicad_pcb --first NEXT."""
import base64
import collections
import json
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import netroles as NR
import toolenv as TE

KDIR = Path(__file__).resolve().parent.parent
OUT = KDIR / "routing" / "staged6"
stage = sys.argv[1]
port = TE.freerouting_port()
H = {"Freerouting-Profile-ID": TE.FREEROUTING_PROFILE, "Freerouting-Environment-Host": TE.FREEROUTING_HOST}


def call(method, path):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1{path}", method=method, headers=H)
    return json.load(urllib.request.urlopen(req, timeout=60))


jobs = [j for j in call("GET", "/jobs/list/all") if j.get("state") == "RUNNING"]
if not jobs:
    sys.exit("no running job")
job = jobs[0]["id"]
out = call("GET", f"/jobs/{job}/output")
(OUT / f"{stage}.ses").write_bytes(base64.b64decode(out["data"]))
print(f"partial session of {jobs[0].get('name')}: {out['size']} bytes")
d = call("PUT", f"/jobs/{job}/cancel")
print("job state:", d.get("state"), "pass", d.get("current_pass"))
inp, outb = OUT / f"{stage}_in.kicad_pcb", OUT / f"{stage}_out.kicad_pcb"
r = subprocess.run([TE.KICAD_PY, "-I", "scripts/route_stage.py", "ses", str(inp), str(OUT / f"{stage}.ses"), str(outb)], cwd=KDIR, text=True, capture_output=True)
print(" / ".join(l for l in r.stdout.splitlines() if l.startswith(("import", "put back"))))
shutil.copy(inp.with_suffix(".kicad_pro"), outb.with_suffix(".kicad_pro"))
shutil.copy(inp.with_suffix(".kicad_dru"), outb.with_suffix(".kicad_dru"))
subprocess.run([TE.KICAD_CLI, "pcb", "drc", "--refill-zones", "--format", "json", "--severity-all", "-o", str(OUT / f"{stage}_drc.json"), str(outb)], capture_output=True)
rep = json.load(open(OUT / f"{stage}_drc.json"))
types = collections.Counter(v["type"] for v in rep["violations"])
bad = {k: types[k] for k in ("clearance", "shorting_items", "hole_clearance", "copper_edge_clearance") if types[k]}
roles = collections.Counter()
for x in rep["unconnected_items"]:
    ds = x["items"][0]["description"]
    roles[NR.role(ds.split("[")[1].split("]")[0]) if "[" in ds else "unknown"] += 1
print(f"[{stage}] salvaged: DRC errors {bad or 'none'}; open connections: plane nets {roles['plane']}, rails {roles['rail']}, audio/CV {roles['audio']}, other signals {roles['signal']}")
