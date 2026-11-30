#!/usr/bin/env python3
"""Back-side (bottom) placement pass: simulated annealing on the SMD parts of the back, run after gen_pcb.py (build.sh does it).

gen_pcb.py puts every back part next to what it connects to with a greedy ring search (locally good, but packed tighter than GAP in places: some pairs are 0.35 mm apart). This pass first LEGALISES that start
(every part that breaks GAP or an obstacle moves to the nearest legal place, out to 30 mm, repeated until stable), then moves / turns the parts to shorten the wiring, keeping the blocks together only loosely:

  cost = sum over signal nets of the half-perimeter wire length of the pads (rails and GND are planes / pours: not counted)
       + DECOUPLE * distance from each bypass / rail-only part to the nearest rail pad of the IC of its block it serves
       + COHESION * distance of each part to the centre of its block (to the bus header for the power block): weak, so a part may leave its block for a better place.
       + RAIL_ATT * distance of each rail pad to the nearest pad of its own rail + RAIL_REP * closeness of pads of other rails (rail clustering: each rail gets a region for a pour / plane; env RAIL_ATT, RAIL_REP, 0 = off)
  moves: small shifts, jumps next to a connected part, quarter turns, swaps of two parts with the same footprint. A move is legal only if the part's courtyard keeps GAP (0.5 mm) from the other back parts,
  of every through-hole pad / hole of the front parts (inflated 0.5 mm), of the Seed module and its sockets, of the bus header, and stays 0.8 mm inside the board.

Fixed: U_SEED1, the five Seed sockets, J_PWR1 and every back part with a through-hole pad. Deterministic: seed 8 (best of 8 seeds on 2026-11-23: least crowding, mean bypass distance 4.35 mm; env SEED), parts taken in the order of their reference (the footprint order of a freshly generated
file changes from run to run). At the end an AUDIT checks every pair of parts against GAP with the placer's own boxes and prints the count (0 is the goal).
Run with KiCad's Python from SenarioHW/Kicad:  place_back.py [board.kicad_pcb] [iterations]
"""
import math
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

import pcbnew

sys.path.insert(0, str(Path(__file__).parent))
import design as D
import netroles as NR

KDIR = Path(__file__).resolve().parent.parent
BOARD_FILE = Path(sys.argv[1]) if len(sys.argv) > 1 else KDIR / "Senario.kicad_pcb"
ITER = int(sys.argv[2]) if len(sys.argv) > 2 else 260000
W, H = D.BOARD["w"], D.BOARD["h"]
EDGE = 0.8                      # keep-out from the board edge
GAP = 0.5                       # HARD minimum between two back parts (courtyard + pads boxes; JLC assembly needs 0.3): the routing room comes from the soft spacing SOFT / SOFT_IC
THT_INFL = 0.5                  # a body may not sit within this of a through-hole pad of the front parts
import os
DECOUPLE = float(os.environ.get("DECOUPLE", "20.0"))        # weight (per mm) of the bypass parts to their IC (20: measured, see the placement experiments of 2026-11-23: mean bypass distance 4.9 mm against 6.0 at 5)
COHESION = float(os.environ.get("COHESION", "0.12"))       # weight (per mm) of the soft block pull
SPREAD = float(os.environ.get("SPREAD", "3.0"))            # weight (per mm of missing space) of the soft spacing: routing room around every part, 0 = off
SOFT = float(os.environ.get("SOFT", "1.2"))                # soft spacing between two parts (mm); the hard minimum is GAP
SOFT_IC = float(os.environ.get("SOFT_IC", "2.0"))          # soft spacing when one of the two is an IC (pins on all sides need escape room)
SOFT_BYPASS = float(os.environ.get("SOFT_BYPASS", "0.7"))  # soft spacing between a bypass capacitor and the IC it serves: it belongs close, so no push away
mm = pcbnew.FromMM
tomm = pcbnew.ToMM
V = lambda x, y: pcbnew.VECTOR2I(mm(x), mm(y))

random.seed(int(__import__("os").environ.get("SEED", "8")))
board = pcbnew.LoadBoard(str(BOARD_FILE))
block_of = {p["ref"]: p["block"] for p in D.PARTS}

FIXED_REFS = {"U_SEED1", "J_PWR1", "J_SEED_A", "J_SEED_B", "J_SEED_C", "J_SEED_D", "J_SEED_E"}


def is_rail(n):
    return NR.is_rail_for_placement(n)


# ---------------------------------------------------------------- read the board
fps = {f.GetReference(): f for f in board.GetFootprints()}
movable, fixed_back = [], []
for ref, f in fps.items():
    if f.GetLayerName() != "B.Cu" or tomm(f.GetPosition().x) > W + 1.0:
        continue
    if ref in FIXED_REFS or any(p.HasHole() for p in f.Pads()) or ref == "FACEPLATE1":
        fixed_back.append(ref)
    else:
        movable.append(ref)
movable.sort()                                      # by reference: the footprint order of a freshly generated file changes from run to run, and the annealing picks parts by index
fixed_back.sort()
idx = {r: i for i, r in enumerate(movable)}
N = len(movable)

# obstacles: boxes (l, t, r, b)
obst = []
for ref, f in fps.items():
    if tomm(f.GetPosition().x) > W + 1.0 or ref == "FACEPLATE1":
        continue
    if f.GetLayerName() == "F.Cu" or ref in fixed_back:
        for p in f.Pads():
            if p.HasHole():
                bb = p.GetBoundingBox()
                obst.append((tomm(bb.GetLeft()) - THT_INFL, tomm(bb.GetTop()) - THT_INFL, tomm(bb.GetRight()) + THT_INFL, tomm(bb.GetBottom()) + THT_INFL))
for ref in ("U_SEED1", "J_SEED_A", "J_SEED_B", "J_SEED_C", "J_SEED_D", "J_SEED_E", "J_PWR1"):     # the Seed module (outline of its 3D footprint) and the sockets, the bus header
    if ref in fps:
        bb = fps[ref].GetBoundingBox(False)
        obst.append((tomm(bb.GetLeft()) - 0.3, tomm(bb.GetTop()) - 0.3, tomm(bb.GetRight()) + 0.3, tomm(bb.GetBottom()) + 0.3))

# per part: the four orientations: pad offsets (net, dx, dy) and the courtyard box offsets
info = []
for ref in movable:
    f = fps[ref]
    a0 = f.GetOrientationDegrees()
    x0, y0 = f.GetPosition().x, f.GetPosition().y
    rots = []
    for k in range(4):
        f.SetOrientationDegrees((a0 + 90 * k) % 360)
        pads = [(p.GetNetname(), tomm(p.GetPosition().x - x0), tomm(p.GetPosition().y - y0)) for p in f.Pads()]
        c = f.GetCourtyard(pcbnew.B_CrtYd).BBox()
        if c.GetWidth() > 0:
            box = [tomm(c.GetLeft() - x0), tomm(c.GetTop() - y0), tomm(c.GetRight() - x0), tomm(c.GetBottom() - y0)]
        else:
            box = [1e9, 1e9, -1e9, -1e9]
        for p in f.Pads():
            bb = p.GetBoundingBox()
            box = [min(box[0], tomm(bb.GetLeft() - x0)), min(box[1], tomm(bb.GetTop() - y0)), max(box[2], tomm(bb.GetRight() - x0)), max(box[3], tomm(bb.GetBottom() - y0))]
        rots.append((pads, box))
    f.SetOrientationDegrees(a0)
    info.append(dict(ref=ref, a0=a0, x=tomm(x0), y=tomm(y0), rots=rots, rot=0))

# nets: signal nets (HPWL) over movable pads + fixed pads
fixed_pads = defaultdict(list)                      # net -> [(x, y)]
for ref in fixed_back + [r for r, f in fps.items() if f.GetLayerName() == "F.Cu" and tomm(f.GetPosition().x) <= W + 1.0 and r != "FACEPLATE1"]:
    for p in fps[ref].Pads():
        n = p.GetNetname()
        if n and not is_rail(n):
            fixed_pads[n].append((tomm(p.GetPosition().x), tomm(p.GetPosition().y)))
net_parts = defaultdict(set)                        # net -> movable part indices
for i, d in enumerate(info):
    for n, dx, dy in d["rots"][0][0]:
        if n and not is_rail(n):
            net_parts[n].add(i)
sig_nets = [n for n in net_parts if len(net_parts[n]) + (1 if fixed_pads[n] else 0) >= 2 and len(net_parts[n]) <= 40]
part_nets = defaultdict(list)
for n in sig_nets:
    for i in net_parts[n]:
        part_nets[i].append(n)


def net_cost(n):
    xs, ys = [], []
    for (x, y) in fixed_pads[n]:
        xs.append(x)
        ys.append(y)
    for i in net_parts[n]:
        d = info[i]
        for nn, dx, dy in d["rots"][d["rot"]][0]:
            if nn == n:
                xs.append(d["x"] + dx)
                ys.append(d["y"] + dy)
    return (max(xs) - min(xs)) + (max(ys) - min(ys))


# bypass parts: only rail / GND nets; partner = the IC of the same block sharing a rail (nearest at the start), or, for the parts behind a front control (the LED of an MX key), the front part's rail pad
ic_idx = [i for i, d in enumerate(info) if d["ref"].startswith("U")]
partner = {}
front_rail = defaultdict(list)                       # (block, rail) -> [(x, y)] pads of FRONT parts on that rail
for ref, f in fps.items():
    if f.GetLayerName() == "F.Cu" and tomm(f.GetPosition().x) <= W + 1.0 and ref != "FACEPLATE1" and ref not in ("H1", "H2", "H3", "H4", "H5", "H6"):
        for pd in f.Pads():
            n = pd.GetNetname()
            if n and is_rail(n) and n != "GND":
                front_rail[(block_of.get(ref), n)].append((ref, tomm(pd.GetPosition().x), tomm(pd.GetPosition().y)))


def rail_pads(i, rail):
    d = info[i]
    return [(d["x"] + dx, d["y"] + dy) for nn, dx, dy in d["rots"][d["rot"]][0] if nn == rail]


value_of = {p["ref"]: p["value"] for p in D.PARTS}


def farads(v):
    m = re.match(r"^\s*([0-9.]+)\s*([pnuµ]?)F", v or "")
    return float(m.group(1)) * {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "": 1.0}[m.group(2)] if m else None


for i, d in enumerate(info):
    if not d["ref"].startswith("C"):                  # only capacitors are bypass parts (a diode or a ferrite bead of the supply input is not pulled to an IC)
        continue
    if block_of.get(d["ref"]) == "power" and (farads(value_of.get(d["ref"])) or 0) > 1.1e-6:
        continue                                      # the bulk capacitors of the supply input filter the header, not one chip
    nets = sorted({n for n, dx, dy in d["rots"][0][0] if n})
    if any(not is_rail(n) for n in nets):
        continue
    rails = [n for n in nets if is_rail(n) and n != "GND"]
    cands = []
    for j in ic_idx:                                  # every IC of the block on one of its rails
        if block_of.get(info[j]["ref"]) != block_of.get(d["ref"]) and block_of.get(d["ref"]) not in ("seedpwr",):
            continue
        for r in rails:
            if rail_pads(j, r):
                cands.append(("ic", j, r))
    for r in rails:                                   # the front parts of the block on the rail too (the LED of an MX key): all their pads, fixed; the nearest one counts
        pts = [(q[1], q[2]) for q in front_rail.get((block_of.get(d["ref"]), r), [])]
        if pts:
            cands.append(("front", pts, r))
    if cands:
        partner[i] = cands


def dec_cost(i):
    d = info[i]
    best = 1e9
    for kind, j, r in partner[i]:
        pts = rail_pads(j, r) if kind == "ic" else j
        for x, y in pts:
            dd = math.hypot(x - d["x"], y - d["y"])
            if dd < best:
                best = dd
    return best


# ---------------------------------------------------------------- rail clustering
# For pours / planes every rail should own a region of the board: a rail pad should sit near the other pads of its own rail (ATT, per mm to the nearest, capped) and away from pads of OTHER rails
# (REP, a pair closer than R_REP costs up to REP). Pads of the same part do not count against each other (an op-amp's +12V and -12V pins are next to each other whatever we do).
# Front parts and fixed parts are obstacles of this term (their pads cannot move), so the back parts move toward / away from them.
RAIL_ATT = float(__import__("os").environ.get("RAIL_ATT", "0.25"))
RAIL_REP = float(__import__("os").environ.get("RAIL_REP", "3.0"))
R_REP = 3.5
CAP_ATT = 12.0
PX, PY, PR, PO = [], [], [], []                       # every rail pad: x, y, rail name, owner (movable part index or -1)
pcell = defaultdict(set)
by_rail = defaultdict(list)
mpads = defaultdict(list)                             # movable part -> pad ids (same order as roff)
roff = {}                                             # part -> rot -> [(dx, dy)]


def rcell(x, y):
    return (int(x // R_REP), int(y // R_REP))


def add_rail_pad(x, y, rail, owner):
    k = len(PX)
    PX.append(x)
    PY.append(y)
    PR.append(rail)
    PO.append(owner)
    pcell[rcell(x, y)].add(k)
    by_rail[rail].append(k)
    return k


for ref, f in fps.items():
    if tomm(f.GetPosition().x) > W + 1.0 or ref == "FACEPLATE1" or ref in idx:
        continue
    for pd in f.Pads():
        n = pd.GetNetname()
        if n and is_rail(n) and n != "GND" and pd.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH:
            add_rail_pad(tomm(pd.GetPosition().x), tomm(pd.GetPosition().y), n, -1)
for i, d in enumerate(info):
    roff[i] = {}
    for rot in range(4):
        roff[i][rot] = [(dx, dy) for n, dx, dy in d["rots"][rot][0] if n and is_rail(n) and n != "GND"]
    for (n, dx, dy) in [q for q in d["rots"][0][0] if q[0] and is_rail(q[0]) and q[0] != "GND"]:
        mpads[i].append(add_rail_pad(d["x"] + dx, d["y"] + dy, n, i))
    # roff pads are in the same order as the pad list of rot 0 filtered the same way (rot does not change the pad order)


def rail_cost(i, x=None, y=None, rot=None):
    d = info[i]
    x = d["x"] if x is None else x
    y = d["y"] if y is None else y
    rot = d["rot"] if rot is None else rot
    tot = 0.0
    for k, (dx, dy) in zip(mpads[i], roff[i][rot]):
        px, py, r = x + dx, y + dy, PR[k]
        best = CAP_ATT
        for q in by_rail[r]:
            if PO[q] != i:
                dd = math.hypot(PX[q] - px, PY[q] - py)
                if dd < best:
                    best = dd
        tot += RAIL_ATT * best
        cx, cy = rcell(px, py)
        for ax in (cx - 1, cx, cx + 1):
            for ay in (cy - 1, cy, cy + 1):
                for q in pcell.get((ax, ay), ()):
                    if PR[q] != r and PO[q] != i:
                        dd = math.hypot(PX[q] - px, PY[q] - py)
                        if dd < R_REP:
                            tot += 2 * RAIL_REP * (R_REP - dd) / R_REP
    return tot


def rail_sync(i):
    d = info[i]
    for k, (dx, dy) in zip(mpads[i], roff[i][d["rot"]]):
        pcell[rcell(PX[k], PY[k])].discard(k)
        PX[k], PY[k] = d["x"] + dx, d["y"] + dy
        pcell[rcell(PX[k], PY[k])].add(k)


def rail_metrics():
    mix, near, n = 0, 0.0, 0
    for i in range(N):
        for k in mpads[i]:
            n += 1
            near += min([math.hypot(PX[q] - PX[k], PY[q] - PY[k]) for q in by_rail[PR[k]] if PO[q] != i] + [CAP_ATT])
            cx, cy = rcell(PX[k], PY[k])
            for ax in (cx - 1, cx, cx + 1):
                for ay in (cy - 1, cy, cy + 1):
                    for q in pcell.get((ax, ay), ()):
                        if PR[q] != PR[k] and PO[q] != i and math.hypot(PX[q] - PX[k], PY[q] - PY[k]) < R_REP:
                            mix += 1
    return mix / max(1, n), near / max(1, n)


# block centres (the power block is pulled to the bus header)
members = defaultdict(list)
for i, d in enumerate(info):
    members[block_of.get(d["ref"], "?")].append(i)
centre = {}


def update_centres():
    for b, lst in members.items():
        if b == "power" and "J_PWR1" in fps:
            centre[b] = (tomm(fps["J_PWR1"].GetPosition().x), tomm(fps["J_PWR1"].GetPosition().y))
        else:
            centre[b] = (sum(info[i]["x"] for i in lst) / len(lst), sum(info[i]["y"] for i in lst) / len(lst))


def coh_cost(i):
    c = centre[block_of.get(info[i]["ref"], "?")]
    return math.hypot(info[i]["x"] - c[0], info[i]["y"] - c[1])


# ---------------------------------------------------------------- collisions (uniform grid)
CELL = 3.0
grid = defaultdict(set)


def part_box(i, x=None, y=None, rot=None):
    d = info[i]
    b = d["rots"][d["rot"] if rot is None else rot][1]
    x = d["x"] if x is None else x
    y = d["y"] if y is None else y
    return (x + b[0], y + b[1], x + b[2], y + b[3])


def cells(b):
    for cx in range(int(b[0] // CELL), int(b[2] // CELL) + 1):
        for cy in range(int(b[1] // CELL), int(b[3] // CELL) + 1):
            yield (cx, cy)


def grid_add(i):
    for c in cells(part_box(i)):
        grid[c].add(i)


def grid_del(i):
    for c in cells(part_box(i)):
        grid[c].discard(i)


for i in range(N):
    grid_add(i)
ogrid = defaultdict(list)
for k, b in enumerate(obst):
    for c in cells(b):
        ogrid[c].append(k)


def legal(i, b):
    if b[0] < EDGE or b[1] < EDGE or b[2] > W - EDGE or b[3] > H - EDGE:
        return False
    for c in cells((b[0] - GAP, b[1] - GAP, b[2] + GAP, b[3] + GAP)):         # the cells of the box grown by the gap: a neighbour GAP away may sit in the next cell
        for k in ogrid.get(c, ()):
            o = obst[k]
            if b[2] > o[0] and b[0] < o[2] and b[3] > o[1] and b[1] < o[3]:
                return False
        for j in grid.get(c, ()):
            if j != i:
                o = part_box(j)
                if b[2] + GAP > o[0] and b[0] - GAP < o[2] and b[3] + GAP > o[1] and b[1] - GAP < o[3]:
                    return False
    return True


def box_dist(a, b):
    dx, dy = max(a[0] - b[2], b[0] - a[2], 0.0), max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def crowd(i):
    """missing space around part i: sum over the parts j nearer than their soft spacing of (soft - distance); the pair counts once for the part that is being moved"""
    b = part_box(i)
    ic_i = info[i]["ref"].startswith("U")
    m = SOFT_IC
    seen = set()
    tot = 0.0
    for c in cells((b[0] - m, b[1] - m, b[2] + m, b[3] + m)):
        for j in grid.get(c, ()):
            if j == i or j in seen:
                continue
            seen.add(j)
            if (i, j) in bypass_pairs or (j, i) in bypass_pairs:
                soft = SOFT_BYPASS
            else:
                soft = SOFT_IC if (ic_i or info[j]["ref"].startswith("U")) else SOFT
            d = box_dist(b, part_box(j))
            if d < soft:
                tot += soft - d
    return tot


def boxes_apart(a, b):
    """two part boxes keep GAP between them (the swap move checks the two swapped parts against each other: the grid has neither of them while they are tested)"""
    return not (a[2] + GAP > b[0] and a[0] - GAP < b[2] and a[3] + GAP > b[1] and a[1] - GAP < b[3])


def local_cost(ids):
    """HPWL of the nets of these parts + their bypass / cohesion terms."""
    ns = list(dict.fromkeys(n for i in ids for n in part_nets[i]))        # in a fixed order: iterating a set of net names changes the float sums from run to run (hash seed)
    c = sum(net_cost(n) for n in ns)
    for i in ids:
        if i in partner:
            c += DECOUPLE * dec_cost(i)
        c += COHESION * coh_cost(i)
        c += rail_cost(i)
        if SPREAD:
            c += SPREAD * crowd(i)
    # the bypass parts of an IC that moves
    for j in ids:
        if j in ic_users:
            for i in ic_users[j]:
                if i not in ids:
                    c += DECOUPLE * dec_cost(i)
    return c


ic_users = defaultdict(list)
for i, cands in partner.items():
    for kind, j, r in cands:
        if kind == "ic" and i not in ic_users[j]:
            ic_users[j].append(i)

bypass_pairs = {(i, j) for i, cands in partner.items() for kind, j, r in cands if kind == "ic"}      # (bypass part, IC it serves)
update_centres()
mix0, near0 = rail_metrics()

total0 = sum(net_cost(n) for n in sig_nets)
dec0 = sum(dec_cost(i) for i in partner) / max(1, len(partner))
print(f"back parts moved by the optimizer: {N}; signal nets {len(sig_nets)}; HPWL {total0:.0f} mm; mean bypass distance {dec0:.2f} mm ({len(partner)} bypass parts)")

# ---------------------------------------------------------------- legalise the start
stuck = []


def legalize():
    """the greedy start of gen_pcb.py keeps only 0.35 mm between some parts: move every part that breaks GAP / the obstacles to the nearest legal place (spiral, four turns) before the annealing"""
    moved = 0
    for i in range(N):
        d = info[i]
        if legal(i, part_box(i)):
            continue
        grid_del(i)
        found = None
        radii = [0.05 * k for k in range(1, 11)] + [0.5 + 0.25 * k for k in range(1, 31)] + [8 + 0.5 * k for k in range(1, 45)]     # fine steps first (a pair 0.05 mm short needs a 0.05 mm shift), out to 30 mm
        for r in radii:
            n_a = max(8, int(2 * math.pi * r / (0.1 if r <= 0.5 else 0.5)))
            q = 20 if r <= 0.5 else 4                    # position grid: 0.05 mm for the small corrections, 0.25 mm otherwise
            for k in range(n_a):
                a = 2 * math.pi * k / n_a
                nx, ny = round((d["x"] + r * math.cos(a)) * q) / q, round((d["y"] + r * math.sin(a)) * q) / q
                for rot in (d["rot"], (d["rot"] + 1) % 4, (d["rot"] + 2) % 4, (d["rot"] + 3) % 4):
                    if legal(i, part_box(i, nx, ny, rot)):
                        found = (nx, ny, rot)
                        break
                if found:
                    break
            if found:
                break
        if found:
            d["x"], d["y"], d["rot"] = found
            moved += 1
        else:
            stuck.append(d["ref"])
        grid_add(i)
    return moved


legalized = 0
for _pass in range(12):                              # clusters: each part waits for a neighbour that is also too close, so repeat until nothing moves
    stuck.clear()
    m = legalize()
    legalized += m
    if m == 0 or not stuck:
        break
update_centres()
print(f"{legalized} parts moved to a legal place before the annealing; no legal place within 30 mm for: {stuck}")

# ---------------------------------------------------------------- annealing
same_fp = defaultdict(list)
for i, ref in enumerate(movable):
    same_fp[fps[ref].GetFPIDAsString()].append(i)
neigh = {}
for i in range(N):
    s = set()
    for n in part_nets[i]:
        s |= net_parts[n]
    if i in partner:
        for kind, j, r in partner[i]:
            if kind == "ic":
                s.add(j)
    s.discard(i)
    neigh[i] = list(s)
T0, T1 = 2.5, 0.01
accepted = 0
for it in range(ITER):
    t = it / ITER
    T = T0 * (T1 / T0) ** t
    sigma = 3.0 * (1 - t) ** 2 + 0.25
    if it % 5000 == 0:
        update_centres()
    i = random.randrange(N)
    d = info[i]
    r = random.random()
    old = (d["x"], d["y"], d["rot"])
    if r < 0.55:
        nx, ny, nrot = d["x"] + random.gauss(0, sigma), d["y"] + random.gauss(0, sigma), d["rot"]
        swap = None
    elif r < 0.75 and neigh[i]:
        o = info[random.choice(neigh[i])]
        nx, ny, nrot = o["x"] + random.gauss(0, 2.0), o["y"] + random.gauss(0, 2.0), d["rot"]
        swap = None
    elif r < 0.9:
        nx, ny, nrot = d["x"], d["y"], (d["rot"] + random.choice((1, 3))) % 4
        swap = None
    else:
        cand = same_fp[fps[d["ref"]].GetFPIDAsString()]
        if len(cand) < 2:
            continue
        j = random.choice(cand)
        if j == i:
            continue
        swap = j
        nx, ny, nrot = info[j]["x"], info[j]["y"], d["rot"]
    nx, ny = round(nx * 4) / 4, round(ny * 4) / 4
    if swap is None:
        nb = part_box(i, nx, ny, nrot)
        if not legal(i, nb):
            continue
        before = local_cost([i])
        grid_del(i)
        d["x"], d["y"], d["rot"] = nx, ny, nrot
        after = local_cost([i])
        delta = after - before
        if delta <= 0 or random.random() < math.exp(-delta / T):
            grid_add(i)
            rail_sync(i)
            accepted += 1
        else:
            d["x"], d["y"], d["rot"] = old
            grid_add(i)
    else:
        e = info[swap]
        oldj = (e["x"], e["y"], e["rot"])
        before = local_cost([i, swap])
        grid_del(i)
        grid_del(swap)
        d["x"], d["y"], e["x"], e["y"] = e["x"], e["y"], d["x"], d["y"]
        if legal(i, part_box(i)) and legal(swap, part_box(swap)) and boxes_apart(part_box(i), part_box(swap)):
            after = local_cost([i, swap])
            delta = after - before
            ok = delta <= 0 or random.random() < math.exp(-delta / T)
        else:
            ok = False
        if ok:
            grid_add(i)
            grid_add(swap)
            rail_sync(i)
            rail_sync(swap)
            accepted += 1
        else:
            d["x"], d["y"], d["rot"] = old
            e["x"], e["y"], e["rot"] = oldj
            grid_add(i)
            grid_add(swap)

# ---------------------------------------------------------------- polish: exhaustive local search, parts with the worst bypass distance first
POLISH_R = float(os.environ.get("POLISH_R", "3.0"))
POLISH_SWEEPS = int(os.environ.get("POLISH_SWEEPS", "3"))


def polish_part(i):
    d = info[i]
    old = (d["x"], d["y"], d["rot"])
    grid_del(i)
    best_c, best = local_cost([i]), old
    centres = [(d["x"], d["y"])]
    if i in partner:
        for kind, j, r in partner[i]:
            if kind == "ic":
                centres += rail_pads(j, r)[:4]
    n = int(POLISH_R / 0.25)
    seen = set()
    for cx, cy in centres:
        for ix in range(-n, n + 1):
            for iy in range(-n, n + 1):
                nx, ny = round((cx + ix * 0.25) * 4) / 4, round((cy + iy * 0.25) * 4) / 4
                for rot in range(4):
                    if (nx, ny, rot) in seen:
                        continue
                    seen.add((nx, ny, rot))
                    if not legal(i, part_box(i, nx, ny, rot)):
                        continue
                    d["x"], d["y"], d["rot"] = nx, ny, rot
                    c = local_cost([i])
                    if c < best_c - 1e-9:
                        best_c, best = c, (nx, ny, rot)
    d["x"], d["y"], d["rot"] = best
    grid_add(i)
    rail_sync(i)
    return best != old


polished = 0
for _sweep in range(POLISH_SWEEPS):
    update_centres()
    order = sorted(range(N), key=lambda i: -(dec_cost(i) if i in partner else 0))
    moved_now = sum(1 for i in order if polish_part(i))
    polished += moved_now
    if moved_now == 0:
        break
print(f"polish: {polished} part moves in {_sweep + 1} sweeps")
post = 0
for _pass in range(6):                               # a part the annealing left in violation (it never found a better legal place) gets a last legalising pass
    stuck.clear()
    m = legalize()
    post += m
    if m == 0:
        break
if post:
    print(f"{post} parts moved to a legal place after the annealing")
total1 = sum(net_cost(n) for n in sig_nets)
dec1 = sum(dec_cost(i) for i in partner) / max(1, len(partner))
mix1, near1 = rail_metrics()
print(f"rail clustering (back rail pads): foreign pads within {R_REP} mm per pad {mix0:.2f} -> {mix1:.2f}; distance to the nearest same-rail pad {near0:.2f} -> {near1:.2f} mm")
print(f"after {ITER} moves ({accepted} accepted): HPWL {total1:.0f} mm ({100 * (total1 - total0) / total0:+.0f} %); mean bypass distance {dec1:.2f} mm")

far5 = sum(1 for i in partner if dec_cost(i) > 5.0)
print(f"bypass parts farther than 5 mm from their IC: {far5} of {len(partner)}")
worst = sorted(((dec_cost(i), info[i]["ref"], "/".join(info[c[1]]["ref"] if c[0] == "ic" else "front" for c in partner[i][:3])) for i in partner), reverse=True)[:10]
print("worst bypass distances:", ", ".join(f"{r}->{p} {dd:.1f}" for dd, r, p in worst))
crowded = sum(1 for i in range(N) if crowd(i) > 0)
print(f"spacing: {crowded} of {N} parts have a neighbour nearer than the soft spacing (SPREAD {SPREAD}, soft {SOFT} mm, IC {SOFT_IC} mm); total missing space {sum(crowd(i) for i in range(N)) / 2:.0f} mm")
# ---------------------------------------------------------------- audit: every pair keeps GAP (the placer's own boxes)
bad_pairs = []
for i in range(N):
    for j in range(i + 1, N):
        if not boxes_apart(part_box(i), part_box(j)):
            bad_pairs.append((info[i]["ref"], info[j]["ref"]))
print(f"audit: {len(bad_pairs)} part pairs closer than {GAP} mm by the placer's own boxes" + (f": {bad_pairs[:8]}" if bad_pairs else ""))
# ---------------------------------------------------------------- write back
for d in info:
    f = fps[d["ref"]]
    f.SetOrientationDegrees((d["a0"] + 90 * d["rot"]) % 360)
    f.SetPosition(V(d["x"], d["y"]))
pcbnew.SaveBoard(str(BOARD_FILE), board)
print("back placement saved")
