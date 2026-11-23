#!/usr/bin/env python3
"""Back-side (bottom) placement pass: simulated annealing on the SMD parts of the back, run after gen_pcb.py (build.sh does it).

gen_pcb.py puts every back part next to what it connects to with a greedy ring search (legal, but only locally good). This pass starts from that legal placement and moves / turns the parts to
shorten the wiring, keeping the blocks together only loosely:

  cost = sum over signal nets of the half-perimeter wire length of the pads (rails and GND are planes / pours: not counted)
       + DECOUPLE * distance from each bypass / rail-only part to the nearest rail pad of the IC of its block it serves
       + COHESION * distance of each part to the centre of its block (to the bus header for the power block): weak, so a part may leave its block for a better place.
       + RAIL_ATT * distance of each rail pad to the nearest pad of its own rail + RAIL_REP * closeness of pads of other rails (rail clustering: each rail gets a region for a pour / plane; env RAIL_ATT, RAIL_REP, 0 = off)
  moves: small shifts, jumps next to a connected part, quarter turns, swaps of two parts with the same footprint. A move is legal only if the part's courtyard keeps clear of the other back parts,
  of every through-hole pad / hole of the front parts (inflated 0.5 mm), of the Seed module and its sockets, of the bus header, and stays 0.8 mm inside the board.

Fixed: U_SEED1, the five Seed sockets, J_PWR1 and every back part with a through-hole pad. Deterministic (seed 1).
Run with KiCad's Python from SenarioHW/Kicad:  place_back.py [board.kicad_pcb] [iterations]
"""
import math
import random
import sys
from collections import defaultdict
from pathlib import Path

import pcbnew

sys.path.insert(0, str(Path(__file__).parent))
import design as D

KDIR = Path(__file__).resolve().parent.parent
BOARD_FILE = Path(sys.argv[1]) if len(sys.argv) > 1 else KDIR / "Senario.kicad_pcb"
ITER = int(sys.argv[2]) if len(sys.argv) > 2 else 260000
W, H = D.BOARD["w"], D.BOARD["h"]
EDGE = 0.8                      # keep-out from the board edge
GAP = 0.6                       # extra gap between courtyards: routing room (the courtyards already carry their own margin)
THT_INFL = 0.5                  # a body may not sit within this of a through-hole pad of the front parts
DECOUPLE = 5.0                  # weight (per mm) of the bypass parts to their IC
COHESION = 0.12                 # weight (per mm) of the soft block pull
RAIL_PREFIX = ("+", "-", "DSY", "VCOM", "GND")
mm = pcbnew.FromMM
tomm = pcbnew.ToMM
V = lambda x, y: pcbnew.VECTOR2I(mm(x), mm(y))

random.seed(1)
board = pcbnew.LoadBoard(str(BOARD_FILE))
block_of = {p["ref"]: p["block"] for p in D.PARTS}

FIXED_REFS = {"U_SEED1", "J_PWR1", "J_SEED_A", "J_SEED_B", "J_SEED_C", "J_SEED_D", "J_SEED_E"}


def is_rail(n):
    return n.startswith(RAIL_PREFIX) or n in ("VCOM_SEED", "VCOM_EXT")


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


for i, d in enumerate(info):
    if d["ref"].startswith("U"):
        continue
    nets = {n for n, dx, dy in d["rots"][0][0] if n}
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
    for c in cells(b):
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


def local_cost(ids):
    """HPWL of the nets of these parts + their bypass / cohesion terms."""
    ns = set()
    for i in ids:
        ns.update(part_nets[i])
    c = sum(net_cost(n) for n in ns)
    for i in ids:
        if i in partner:
            c += DECOUPLE * dec_cost(i)
        c += COHESION * coh_cost(i)
        c += rail_cost(i)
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

update_centres()
mix0, near0 = rail_metrics()
total0 = sum(net_cost(n) for n in sig_nets)
dec0 = sum(dec_cost(i) for i in partner) / max(1, len(partner))
print(f"back parts moved by the optimizer: {N}; signal nets {len(sig_nets)}; HPWL {total0:.0f} mm; mean bypass distance {dec0:.2f} mm ({len(partner)} bypass parts)")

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
        if legal(i, part_box(i)) and legal(swap, part_box(swap)):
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

total1 = sum(net_cost(n) for n in sig_nets)
dec1 = sum(dec_cost(i) for i in partner) / max(1, len(partner))
mix1, near1 = rail_metrics()
print(f"rail clustering (back rail pads): foreign pads within {R_REP} mm per pad {mix0:.2f} -> {mix1:.2f}; distance to the nearest same-rail pad {near0:.2f} -> {near1:.2f} mm")
print(f"after {ITER} moves ({accepted} accepted): HPWL {total1:.0f} mm ({100 * (total1 - total0) / total0:+.0f} %); mean bypass distance {dec1:.2f} mm")

worst = sorted(((dec_cost(i), info[i]["ref"], "/".join(info[c[1]]["ref"] if c[0] == "ic" else "front" for c in partner[i][:3])) for i in partner), reverse=True)[:10]
print("worst bypass distances:", ", ".join(f"{r}->{p} {dd:.1f}" for dd, r, p in worst))
# ---------------------------------------------------------------- write back
for d in info:
    f = fps[d["ref"]]
    f.SetOrientationDegrees((d["a0"] + 90 * d["rot"]) % 360)
    f.SetPosition(V(d["x"], d["y"]))
pcbnew.SaveBoard(str(BOARD_FILE), board)
print("back placement saved")
