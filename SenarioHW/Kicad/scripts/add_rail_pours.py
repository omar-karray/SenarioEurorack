#!/usr/bin/env python3
"""Rail pours on the routed copy (step 2 of the routing plan).

Reads a routed board (the output of finish_routed.py), and for every rail net adds on F.Cu and B.Cu a zone = convex hull of the rail's pads (inflated by MARGIN),
with a higher priority for the rail with fewer pads (the big +3V3 sits under the small rails, GND sits under everything). Then a via grid (RAIL_VIA pitch) inside
each zone ties the F.Cu and B.Cu zones together so a fragment cut off by a track still reaches the rest. Refills and saves.

Run with KiCad's Python from SenarioHW/Kicad:  add_rail_pours.py routing/Senario_run5_routed.kicad_pcb [out.kicad_pcb]"""
import math
import sys
from collections import defaultdict
from pathlib import Path
import pcbnew

src = Path(sys.argv[1])
out = Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_name(src.stem + "_pours.kicad_pcb")
mm, tomm = pcbnew.FromMM, pcbnew.ToMM
RAILS = ["+3V3", "+3V3A", "+12V", "-12V", "+5V", "+5V_LED", "+5V_USB", "-10V_REF", "DSY_VIN", "+5V_LDO", "-12V_IN", "+12V_IN", "-12V_FB", "+12V_FB"]
MARGIN = 1.6          # mm around the pads
RAIL_VIA = 3.0        # mm pitch of the rail via grid
VIA_D, VIA_DRILL = 0.6, 0.3
CLEAR = 0.2
EDGE = 0.8

b = pcbnew.LoadBoard(str(src))
bb = b.GetBoardEdgesBoundingBox()
BX0, BY0, BX1, BY1 = tomm(bb.GetLeft()), tomm(bb.GetTop()), tomm(bb.GetRight()), tomm(bb.GetBottom())

# obstacles for a rail via: every pad / track / via of any net, boxed and inflated (net handled per rail)
CELL = 4.0
boxes = defaultdict(list)           # cell -> [(l, t, r, b, netname)]


def add_box(l, t, r, bt, net):
    for cx in range(int(l // CELL), int(r // CELL) + 1):
        for cy in range(int(t // CELL), int(bt // CELL) + 1):
            boxes[(cx, cy)].append((l, t, r, bt, net))


def add_item(it, infl, net):
    q = it.GetBoundingBox()
    add_box(tomm(q.GetLeft()) - infl, tomm(q.GetTop()) - infl, tomm(q.GetRight()) + infl, tomm(q.GetBottom()) + infl, net)


for p in b.GetPads():
    add_item(p, CLEAR + (0.35 if p.HasHole() else 0.0), p.GetNetname())
for t in b.GetTracks():
    add_item(t, CLEAR, t.GetNetname())
for f in b.GetFootprints():
    for p in f.Pads():
        if p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
            add_item(p, CLEAR + 0.3, "")


def free(x, y, r, net):
    if x - r < BX0 + EDGE or y - r < BY0 + EDGE or x + r > BX1 - EDGE or y + r > BY1 - EDGE:
        return False
    for o in boxes.get((int(x // CELL), int(y // CELL)), ()):
        if o[4] == net:
            continue
        if x + r > o[0] and x - r < o[2] and y + r > o[1] and y - r < o[3]:
            return False
    return True


def hull(pts):
    pts = sorted(set(pts))
    if len(pts) < 3:
        return pts

    def cross(o, a, c):
        return (a[0] - o[0]) * (c[1] - o[1]) - (a[1] - o[1]) * (c[0] - o[0])
    lo, up = [], []
    for p in pts:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    for p in reversed(pts):
        while len(up) >= 2 and cross(up[-2], up[-1], p) <= 0:
            up.pop()
        up.append(p)
    return lo[:-1] + up[:-1]


rails = []
for n in RAILS:
    net = b.FindNet(n)
    if net is None:
        continue
    pts = [(tomm(p.GetPosition().x), tomm(p.GetPosition().y)) for p in b.GetPads() if p.GetNetname() == n]
    if len(pts) < 2:
        continue
    rails.append((n, net, pts))
rails.sort(key=lambda r: len(r[2]))            # fewest pads first = highest priority

for rank, (n, net, pts) in enumerate(rails):
    circ = []
    for (x, y) in pts:
        for k in range(12):
            a = 2 * math.pi * k / 12
            circ.append((min(max(x + MARGIN * math.cos(a), BX0 + EDGE), BX1 - EDGE), min(max(y + MARGIN * math.sin(a), BY0 + EDGE), BY1 - EDGE)))
    h = hull(circ)
    prio = len(rails) - rank                    # GND has 0, the rails 1..N, smallest rail highest
    for layer in (pcbnew.F_Cu, pcbnew.B_Cu):
        z = pcbnew.ZONE(b)
        z.SetLayer(layer)
        z.SetNet(net)
        z.SetLocalClearance(mm(0.25))
        z.SetMinThickness(mm(0.2))
        z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
        z.SetThermalReliefGap(mm(0.3))
        z.SetThermalReliefSpokeWidth(mm(0.3))
        z.SetAssignedPriority(len(rails) - rank)
        z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
        o = z.Outline()
        o.NewOutline()
        for (x, y) in h:
            o.Append(pcbnew.VECTOR2I(mm(x), mm(y)))
        b.Add(z)
    # via grid inside the hull (point-in-polygon), net = the rail
    xs, ys = [p[0] for p in h], [p[1] for p in h]

    def inside(x, y):
        c = False
        for i in range(len(h)):
            x1, y1 = h[i]
            x2, y2 = h[(i + 1) % len(h)]
            if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                c = not c
        return c
    nv = 0
    yy = min(ys) + RAIL_VIA / 2
    row = 0
    while yy < max(ys):
        xx = min(xs) + RAIL_VIA / 2 + (RAIL_VIA / 2 if row % 2 else 0)
        while xx < max(xs):
            if inside(xx, yy) and free(xx, yy, VIA_D / 2 + CLEAR, n):
                v = pcbnew.PCB_VIA(b)
                v.SetPosition(pcbnew.VECTOR2I(mm(xx), mm(yy)))
                v.SetViaType(pcbnew.VIATYPE_THROUGH)
                v.SetWidth(mm(VIA_D))
                v.SetDrill(mm(VIA_DRILL))
                v.SetNet(net)
                v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
                b.Add(v)
                add_box(xx - VIA_D / 2, yy - VIA_D / 2, xx + VIA_D / 2, yy + VIA_D / 2, n)
                nv += 1
            xx += RAIL_VIA
        yy += RAIL_VIA
        row += 1
    print(f"{n:9s} pads {len(pts):3d} hull {len(h):2d} priority {prio:2d} vias {nv}")

pcbnew.ZONE_FILLER(b).Fill(b.Zones())
pcbnew.SaveBoard(str(out), b)
print("saved", out)
