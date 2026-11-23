#!/usr/bin/env python3
"""Placement repair for the plane stubs: give every SMD GND / +3V3 pad of a back part room for its stub and via.

route_stage.py prep puts a short track and a via on every SMD pad of a plane net (GND, +3V3). A pad that is boxed in by its neighbours has no free site (the list "no room for" of prep).
This pass takes the back-side SMD parts that own such a pad and tries small moves for each one, nearest first: shifts on a STEP grid up to RADIUS and the four quarter turns. A move is kept when
  - it is legal in the same sense as place_back.py (inside the board, GAP between courtyards, clear of through-hole pads, the Seed module and the bus header), and
  - the plane pads around the part (WIN mm) have fewer pads without room than before (stubs planned again for that window, the stubs outside it stay where they are).
Front parts (hand placed) and fixed parts are never moved. Deterministic.

Run with KiCad's Python from SenarioHW/Kicad:  fix_stub_room.py board.kicad_pcb [out.kicad_pcb]   (build.sh runs it after place_back.py)"""
import math
import sys
from collections import defaultdict
from pathlib import Path

import pcbnew

sys.path.insert(0, str(Path(__file__).parent))
import route_stage as RS
import stubplan as SP

mm, tomm = pcbnew.FromMM, pcbnew.ToMM
VIA_D = RS.VIA_D
GAP, THT_INFL, EDGE_PART = 0.3, 0.5, 0.8          # GAP: place_back.py uses 0.6 but its own result has pairs at 0.4, so the repair only keeps 0.3 (the courtyards carry their own margin)
RADIUS, STEP, WIN = 4.0, 0.25, 11.0
FIXED_REFS = {"U_SEED1", "J_PWR1", "J_SEED_A", "J_SEED_B", "J_SEED_C", "J_SEED_D", "J_SEED_E"}

src = Path(sys.argv[1])
dst = Path(sys.argv[2]) if len(sys.argv) > 2 else src
b = pcbnew.LoadBoard(str(src))
bb = b.GetBoardEdgesBoundingBox()
BX0, BY0, BX1, BY1 = tomm(bb.GetLeft()), tomm(bb.GetTop()), tomm(bb.GetRight()), tomm(bb.GetBottom())
fps = {f.GetReference(): f for f in b.GetFootprints() if f.GetReference() != "FACEPLATE1" and BX0 - 1 <= tomm(f.GetPosition().x) <= BX1 + 1}
bx = SP.bx
Grid = SP.Grid


def static_grid(skip=None):
    return SP.static_grid(fps, skip=skip)


def pad_entries(f):
    return SP.pad_entries(f)


def plane_pads(refs=None):
    """(key, net, x, y, layer) of the SMD plane pads, in the order route_stage.prep plans them"""
    out = []
    for ref, f in fps.items():
        if refs is not None and ref not in refs:
            continue
        lay = SP.layer_of(f)
        for p in f.Pads():
            n = p.GetNetname()
            if n in RS.PLANE_NETS and not p.HasHole():
                out.append(((ref, p.GetNumber()), n, tomm(p.GetPosition().x), tomm(p.GetPosition().y), lay))
    out.sort(key=lambda r: (r[1] != "+3V3", r[0][0]))
    return out


def plan(pads, static, dyn, extra=None):
    """plan the stubs of these pads one after the other (each placed stub blocks the next ones); returns ({key: entries}, [keys without room])
    extra: {net: [(x, y)]} vias that already exist (anchors)"""
    site = SP.Site((BX0, BY0, BX1, BY1), static, dyn, VIA_D)
    ext = defaultdict(list)
    for n, l in (extra or {}).items():
        ext[n] = list(l)
    placed, bad = {}, []
    for key, net, px, py, lay in pads:
        hit = SP.find_stub(site, px, py, lay, net, SP.anchors_for(fps, net, ext[net]))
        if hit is None:
            bad.append(key)
            continue
        ents = SP.stub_entries(px, py, hit, VIA_D, lay, net)
        for e in ents:
            dyn.add(*e)
        if hit["via"]:
            ext[net].append(hit["via"])
        placed[key] = (ents, hit["via"], net)
    return placed, bad


# ---------------------------------------------------------------- legality of a part's place (as place_back.py)
MOVABLE = {r for r, f in fps.items() if f.GetLayer() == pcbnew.B_Cu and r not in FIXED_REFS and not any(p.HasHole() for p in f.Pads())}


# ---------------------------------------------------------------- legality of a part's place (as place_back.py)
def part_box(f):
    lay = pcbnew.B_CrtYd if f.GetLayer() == pcbnew.B_Cu else pcbnew.F_CrtYd
    c = f.GetCourtyard(lay).BBox()
    box = [1e9, 1e9, -1e9, -1e9]
    if c.GetWidth() > 0:
        box = [tomm(c.GetLeft()), tomm(c.GetTop()), tomm(c.GetRight()), tomm(c.GetBottom())]
    for p in f.Pads():
        q = bx(p)
        box = [min(box[0], q[0]), min(box[1], q[1]), max(box[2], q[2]), max(box[3], q[3])]
    return box


def obstacles(ref):
    tht = []
    for r, f in fps.items():
        for p in f.Pads():
            if p.HasHole():
                q = bx(p)
                tht.append((q[0] - THT_INFL, q[1] - THT_INFL, q[2] + THT_INFL, q[3] + THT_INFL))
    for r in FIXED_REFS:
        if r in fps:
            q = fps[r].GetBoundingBox(False)
            tht.append((tomm(q.GetLeft()) - 0.3, tomm(q.GetTop()) - 0.3, tomm(q.GetRight()) + 0.3, tomm(q.GetBottom()) + 0.3))
    others = [part_box(f) for r, f in fps.items() if r != ref and r in MOVABLE]        # the Seed module, its sockets and the header are in `tht` by their bounding box, as place_back.py does
    return tht, others


def legal(box, tht, others):
    if box[0] < BX0 + EDGE_PART or box[1] < BY0 + EDGE_PART or box[2] > BX1 - EDGE_PART or box[3] > BY1 - EDGE_PART:
        return False
    for o in tht:
        if box[2] > o[0] and box[0] < o[2] and box[3] > o[1] and box[1] < o[3]:
            return False
    for o in others:
        if box[2] + GAP > o[0] and box[0] - GAP < o[2] and box[3] + GAP > o[1] and box[1] - GAP < o[3]:
            return False
    return True


# ---------------------------------------------------------------- repair
movable = sorted(MOVABLE)


def baseline():
    placed, bad = plan(plane_pads(), static_grid(), Grid())
    return placed, bad


placed0, bad0 = baseline()
print(f"before: {len(bad0)} plane pads without room for a stub: {sorted(bad0)}")
moves = []
for ref in sorted({k[0] for k in bad0 if k[0] in movable}):
    placed, bad = baseline()
    mine = [k for k in bad if k[0] == ref]
    if not mine:
        continue
    f = fps[ref]
    cx, cy = tomm(f.GetPosition().x), tomm(f.GetPosition().y)
    a0 = f.GetOrientationDegrees()
    win = {k for k, n, x, y, l in plane_pads() if math.hypot(x - cx, y - cy) <= WIN}
    base_bad_win = len([k for k in bad if k in win])
    static = static_grid(skip=ref)
    tht, others = obstacles(ref)
    cands = []
    n = int(RADIUS / STEP)
    for ix in range(-n, n + 1):
        for iy in range(-n, n + 1):
            for rot in range(4):
                d = math.hypot(ix * STEP, iy * STEP)
                if d <= RADIUS and (ix or iy or rot):
                    cands.append((d + (0.3 if rot else 0), ix * STEP, iy * STEP, rot))
    cands.sort()
    done = None
    for cost, dx, dy, rot in cands:
        f.SetOrientationDegrees((a0 + 90 * rot) % 360)
        f.SetPosition(pcbnew.VECTOR2I(mm(cx + dx), mm(cy + dy)))
        if not legal(part_box(f), tht, others):
            continue
        dyn = Grid()
        outside = defaultdict(list)                                  # stubs outside the window stay: obstacles, and their vias are anchors
        for k, (ents, via, net) in placed.items():
            if k not in win:
                for e in ents:
                    dyn.add(*e)
                if via:
                    outside[net].append(via)
        for e in pad_entries(f):
            dyn.add(*e)
        _, bad_w = plan([r for r in plane_pads() if r[0] in win], static, dyn, extra=outside)
        if len(bad_w) < base_bad_win and not any(k[0] == ref for k in bad_w):
            done = (dx, dy, rot, len(bad_w))
            break
    if done:
        dx, dy, rot, left = done
        moves.append((ref, dx, dy, rot))
        print(f"  {ref}: moved by ({dx:+.1f}, {dy:+.1f}) mm, turned {90 * rot} deg: its plane pads have room; window without room {base_bad_win} -> {left}")
    else:
        f.SetOrientationDegrees(a0)
        f.SetPosition(pcbnew.VECTOR2I(mm(cx), mm(cy)))
        print(f"  {ref}: no legal move gives room to {sorted(k[1] for k in mine)} (kept in place)")

placed1, bad1 = baseline()
print(f"after: {len(bad1)} plane pads without room for a stub: {sorted(bad1)}; {len(moves)} parts moved")
pcbnew.SaveBoard(str(dst), b)
print("saved", dst)
