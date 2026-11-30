#!/usr/bin/env python3
"""One command that checks the generated project: PASS / FAIL per step, exit code 1 when a step fails.

  check_flow.py [--board Senario.kicad_pcb]            run from SenarioHW/Kicad with the system python3

  1. ERC of the schematic                              0 violations
  2. schematic vs PCB nets (check_netlist.py)          0 mismatches
  3. back placement audit (audit_placement.py)         no pair of back parts closer than GAP
  4. stubs (route_stage.py fanout, prep)               every fine-pitch connector / IC pad has room for its fan-out stub, every SMD GND / +3V3 pad for its plane stub
  5. DRC of the prepared board, zones refilled         no clearance / short / hole / edge error, no plane pad open
The board checks run on copies in a temporary folder (KiCad rewrites the project file of a board it opens: the files in the repository stay as they are)."""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import toolenv as TE

KDIR = Path(__file__).resolve().parent.parent
BAD = ("clearance", "shorting_items", "hole_clearance", "copper_edge_clearance")
ap = argparse.ArgumentParser()
ap.add_argument("--board", default="Senario.kicad_pcb")
a = ap.parse_args()
board = (KDIR / a.board).resolve()
results = []


def run(cmd):
    return subprocess.run(cmd, cwd=KDIR, text=True, capture_output=True)


def report(name, ok, detail):
    results.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)


tmp = Path(tempfile.mkdtemp(prefix="check_flow_"))
try:
    # 1. ERC (the schematic folder is the project folder: the ERC report goes to the temp folder)
    sch = KDIR / "Senario.kicad_sch"
    run([TE.KICAD_CLI, "sch", "erc", "--format", "json", "--severity-all", "-o", str(tmp / "erc.json"), str(sch)])
    try:
        d = json.load(open(tmp / "erc.json"))
        n = sum(len(s.get("violations", [])) for s in d.get("sheets", []))
        report("ERC", n == 0, f"{n} violations")
    except Exception as e:
        report("ERC", False, f"no report ({e})")
    # 2. netlist
    run([TE.KICAD_CLI, "sch", "export", "netlist", "--format", "kicadxml", "-o", str(tmp / "n.xml"), str(sch)])
    shutil.copy(board, tmp / "b.kicad_pcb")
    r = run([TE.KICAD_PY, "-I", "scripts/check_netlist.py", str(tmp / "n.xml"), str(tmp / "b.kicad_pcb")])
    m = re.search(r"mismatches: (\d+)", r.stdout)
    report("netlist", bool(m) and m.group(1) == "0", f"{m.group(1) if m else '?'} mismatches")
    # 3. placement audit
    r = run([TE.KICAD_PY, "-I", "scripts/audit_placement.py", str(tmp / "b.kicad_pcb")])
    line = next((l for l in r.stdout.splitlines() if l.startswith("pairs closer")), r.stdout[-120:] + r.stderr[-120:])
    report("placement audit", r.returncode == 0, line)
    # 4. stubs: fan-out first (connectors, ICs), then the plane stubs
    shutil.copy(KDIR / "Senario.kicad_pro", tmp / "b.kicad_pro")
    shutil.copy(KDIR / "Senario.kicad_dru", tmp / "b.kicad_dru")
    r1 = run([TE.KICAD_PY, "-I", "scripts/route_stage.py", "fanout", str(tmp / "b.kicad_pcb"), str(tmp / "f.kicad_pcb"), "all"])
    r2 = run([TE.KICAD_PY, "-I", "scripts/route_stage.py", "prep", str(tmp / "f.kicad_pcb"), str(tmp / "p.kicad_pcb")])
    lines = [l for l in (r1.stdout + r2.stdout).splitlines() if "pads with a stub" in l]
    nr = [re.search(r"no room for: (\d+)", l) for l in lines]
    ok = len(lines) == 3 and all(m and m.group(1) == "0" for m in nr)
    report("fan-out and plane stubs", ok, " | ".join(re.sub(r" \(.*?no new via\)", "", l)[:110] for l in lines) or (r1.stderr + r2.stderr)[-200:])
    # 5. DRC of the prepared board
    shutil.copy(tmp / "b.kicad_pro", tmp / "p.kicad_pro")
    shutil.copy(tmp / "b.kicad_dru", tmp / "p.kicad_dru")
    run([TE.KICAD_CLI, "pcb", "drc", "--refill-zones", "--format", "json", "--severity-all", "-o", str(tmp / "drc.json"), str(tmp / "p.kicad_pcb")])
    try:
        d = json.load(open(tmp / "drc.json"))
        types = {}
        for v in d["violations"]:
            types[v["type"]] = types.get(v["type"], 0) + 1
        bad = {k: types[k] for k in BAD if k in types}      # via_dangling is only a warning before routing: the fan-out vias have nothing on the other layers yet
        plane_open = sum(1 for x in d["unconnected_items"] if re.search(r"\[(GND|\+3V3)\]", x["items"][0]["description"]))
        report("DRC (prepared board)", not bad and plane_open == 0, f"errors {bad or 'none'}; plane pads open {plane_open}")
    except Exception as e:
        report("DRC (prepared board)", False, f"no report ({e})")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
print("RESULT:", "all steps pass" if all(results) else f"{results.count(False)} step(s) FAIL")
sys.exit(0 if all(results) else 1)
