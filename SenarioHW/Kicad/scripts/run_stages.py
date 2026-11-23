#!/usr/bin/env python3
"""Staged routing, end to end: power -> power leftovers -> audio / CV -> the other signals.

  run_stages.py [--board routing/staged6/s0_prep.kicad_pcb] [--first s1] [--last s3] [--port 59844]

The input board is the prepared one (route_stage.py prep: every plane pad has its stub); when it does not exist yet the runner makes it from Senario.kicad_pcb (step s0: fan-out stubs of connector contacts and fine-pitch IC pins, then the plane stubs). For each stage:
  1. export the DSN with the nets of the stage (route_stage.py dsn)        2. run the Freerouting job with the full spec read back (freerouting_job.py)
  3. import the session and put the fixed copper back (route_stage.py ses)  4. DRC with zones refilled, one summary line
The next stage starts from the board the stage before wrote. It stops when the DRC shows a clearance / short / hole / edge error (the stage's copper is then not fit to build on).
Stages:  s1 power (net classes of the project)  s1b the leftovers of the power nets (Rail 0.2 mm, Power 0.3 mm)  s2 audio / CV  s3 every other signal.
Files: routing/staged6/<stage>_in.*, <stage>.dsn, <stage>.ses, <stage>_out.*  (a .kicad_pro / .kicad_dru next to each board).
Run from SenarioHW/Kicad with the system python3; KiCad's Python and kicad-cli are called as subprocesses."""
import argparse
import collections
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import netroles as NR
import toolenv as TE

KDIR = Path(__file__).resolve().parent.parent
STAGES = [("s1", "power", False), ("s1b", "power", True), ("s2", "audio", True), ("s3", "signals", True), ("s3b", "signals", True), ("s3c", "signals", True), ("s3d", "signals", True), ("s3e", "signals", True), ("s3f", "signals", True)]      # (name, DSN stage, narrow classes); s3b, s3c, s3d, s3e, s3f = second passes (each rips up the open signal nets of the board it starts from), see below
BAD = ("clearance", "shorting_items", "hole_clearance", "copper_edge_clearance")

ap = argparse.ArgumentParser()
ap.add_argument("--board", default="routing/staged6/s0_prep.kicad_pcb")
ap.add_argument("--first", default="s1")
ap.add_argument("--last", default="s3", help="s3b is the second pass: it rips up the signal nets still open after s3 (not the rails) and routes them again as whole nets (run_stages.py --board routing/staged6/s3_out.kicad_pcb --first s3b --last s3b)")
ap.add_argument("--port", type=int, default=None, help="Freerouting REST port (default: found from the running server)")
a = ap.parse_args()
OUT = KDIR / "routing" / "staged6"
OUT.mkdir(parents=True, exist_ok=True)
PORT = a.port or TE.freerouting_port()


def run(cmd, **kw):
    r = subprocess.run(cmd, cwd=KDIR, text=True, capture_output=True, **kw)
    return r


def companions(src, dst, narrow):
    """copy the project / rules file of a board next to its new name; narrow = the leftover widths (Rail 0.2, Power 0.3)"""
    pro = json.load(open(Path(src).with_suffix(".kicad_pro")))
    if narrow:
        for c in pro["net_settings"]["classes"]:
            if c["name"] == "Rail":
                c["track_width"] = 0.2
            if c["name"] == "Power":
                c["track_width"] = 0.3
    json.dump(pro, open(Path(dst).with_suffix(".kicad_pro"), "w"), indent=2)
    shutil.copy(Path(src).with_suffix(".kicad_dru"), Path(dst).with_suffix(".kicad_dru"))


def drc(board, tag):
    """DRC with the zones refilled -> (error counts that matter, open connections by role)"""
    js = OUT / f"{tag}_drc.json"
    run([TE.KICAD_CLI, "pcb", "drc", "--refill-zones", "--format", "json", "--severity-all", "-o", str(js), str(board)])
    d = json.load(open(js))
    types = collections.Counter(v["type"] for v in d["violations"])
    open_ = collections.Counter()
    for x in d["unconnected_items"]:
        ds = x["items"][0]["description"]
        net = ds.split("[")[1].split("]")[0] if "[" in ds else None
        open_[NR.role(net) if net else "unknown"] += 1
    return {k: types[k] for k in BAD if types[k]}, open_


names = [s[0] for s in STAGES]
board = Path(a.board)
if not board.is_absolute():
    board = KDIR / board
if not board.exists():                               # step 0: fan-out stubs of the fine-pitch pads (connectors, then ICs: the harder job first), then the plane stubs; Senario.kicad_pcb is never changed
    board.parent.mkdir(parents=True, exist_ok=True)
    fo = board.with_name("s0_fanout.kicad_pcb")
    r1 = run([TE.KICAD_PY, "-I", "scripts/route_stage.py", "fanout", str(KDIR / "Senario.kicad_pcb"), str(fo), "all"])
    r2 = run([TE.KICAD_PY, "-I", "scripts/route_stage.py", "prep", str(fo), str(board)])
    lines = [l for l in (r1.stdout + r2.stdout).splitlines() if "pads with a stub" in l]
    print("[s0] stubs: " + " | ".join(l[:150] for l in lines), flush=True)
    shutil.copy(KDIR / "Senario.kicad_pro", board.with_suffix(".kicad_pro"))
    shutil.copy(KDIR / "Senario.kicad_dru", board.with_suffix(".kicad_dru"))
    if not lines or any("no room for: 0" not in l for l in lines):
        sys.exit("[s0] some pad has no room for its stub: stop (check_flow.py says which)")
for name, dsn_stage, narrow in STAGES[names.index(a.first):names.index(a.last) + 1]:
    inp = OUT / f"{name}_in.kicad_pcb"
    if name in ("s3b", "s3c", "s3d", "s3e", "s3f"):                       # second pass: rip up the unfinished SIGNAL nets of s3 (the rails and the stubs stay: ripping up an unfinished rail made it worse), then route the whole stage again
        r = run([TE.KICAD_PY, "-I", "scripts/route_stage.py", "ripup", str(board), str(inp), str(board.with_name(board.name.replace("_out.kicad_pcb", "_drc.json"))), "signals"])        # the DRC report of the board the pass starts from
        print(f"[{name}] " + next((l for l in r.stdout.splitlines() if l.startswith("ripped")), r.stdout[-200:] + r.stderr[-200:])[:200], flush=True)
    else:
        shutil.copy(board, inp)
    companions(board, inp, narrow and name != "s1")
    r = run([TE.KICAD_PY, "-I", "scripts/route_stage.py", "dsn", str(inp), str(OUT / f"{name}.dsn"), dsn_stage])
    print(f"[{name}] dsn: " + next((l for l in r.stdout.splitlines() if l.startswith("export")), r.stdout[-200:] + r.stderr[-200:]), flush=True)
    r = run([sys.executable, "scripts/freerouting_job.py", str(OUT / f"{name}.dsn"), str(OUT / f"{name}.ses"), "--name", f"Senario 6L {name} {dsn_stage}",
             "--layers", "1,0,1,0,0,1", "--port", str(PORT), "--poll", "30", "--max-minutes", "60"])
    lines = r.stdout.strip().splitlines()
    print(f"[{name}] job: " + (lines[-1] if lines else "no output") + (" | " + r.stderr[-200:] if r.returncode else ""), flush=True)
    if r.returncode:
        sys.exit(f"[{name}] the job failed: stop")
    outb = OUT / f"{name}_out.kicad_pcb"
    r = run([TE.KICAD_PY, "-I", "scripts/route_stage.py", "ses", str(inp), str(OUT / f"{name}.ses"), str(outb)])
    print(f"[{name}] import: " + " / ".join(l for l in r.stdout.splitlines() if l.startswith(("import", "put back"))), flush=True)
    companions(inp, outb, False)
    bad, open_ = drc(outb, name)
    print(f"[{name}] DRC: errors {bad or 'none'}; open connections: plane nets {open_['plane']}, rails {open_['rail']}, audio/CV {open_['audio']}, other signals {open_['signal']}", flush=True)
    if bad:
        sys.exit(f"[{name}] DRC errors in the stage's copper: stop")
    board = outb
print(f"RESULT: last board {board}", flush=True)
