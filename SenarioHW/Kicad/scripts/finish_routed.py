#!/usr/bin/env python3
"""After Freerouting: import the session (.ses) into a COPY of the board, stitch the GND, add the outer GND pours and refill. Saves routing/Senario_routed.kicad_pcb (or the given file).
The unrouted Senario.kicad_pcb (the generated placement) is never touched.

  1. every SMD GND pad without a track gets a short stub (0.25 mm) and a via (0.6 / 0.3) next to it: the via ties it to the GND planes In1.Cu and In2.Cu
  2. a grid of GND stitching vias (STITCH mm pitch) wherever the through-hole copper clearance is free on both layers: the outer pours and the two inner planes become one GND
  3. GND pours on F.Cu and B.Cu (lowest priority, inset from the edge), unconnected islands removed

Run with KiCad's Python from SenarioHW/Kicad:  finish_routed.py routing/Senario.ses [out.kicad_pcb]"""
import math
import sys
from collections import defaultdict
from pathlib import Path
import pcbnew

KDIR = Path(__file__).resolve().parent.parent
ses = Path(sys.argv[1])
out = Path(sys.argv[2]) if len(sys.argv) > 2 else KDIR / "routing" / "Senario_routed.kicad_pcb"
mm = pcbnew.FromMM
tomm = pcbnew.ToMM
STITCH = 2.5                    # mm pitch of the stitching grid
VIA_D, VIA_DRILL = 0.6, 0.3
CLEAR = 0.2                    # copper clearance used when placing a via
EDGE = 1.0
b = pcbnew.LoadBoard(str(KDIR / "Senario.kicad_pcb"))
print("import ses:", pcbnew.ImportSpecctraSES(b, str(ses)))
gnd = b.FindNet("GND")
bb = b.GetBoardEdgesBoundingBox()
BX0, BY0, BX1, BY1 = tomm(bb.GetLeft()), tomm(bb.GetTop()), tomm(bb.GetRight()), tomm(bb.GetBottom())

# ---- obstacles: boxes of every non-GND copper item on any layer, and the holes / pads of all parts
boxes = defaultdict(list)                         # cell -> [(l, t, r, b)]
CELL = 4.0


def add_box(l, t, r, bt):
    for cx in range(int(l // CELL), int(r // CELL) + 1):
        for cy in range(int(t // CELL), int(bt // CELL) + 1):
            boxes[(cx, cy)].append((l, t, r, bt))


def add_item(it, infl=0.0):
    q = it.GetBoundingBox()
    add_box(tomm(q.GetLeft()) - infl, tomm(q.GetTop()) - infl, tomm(q.GetRight()) + infl, tomm(q.GetBottom()) + infl)


gnd_pads, gnd_track_boxes = [], []
for p in b.GetPads():
    if p.GetNetname() == "GND":
        gnd_pads.append(p)
        if p.HasHole():
            add_item(p, 0.0)                      # a hole is an obstacle for a via even when it is GND (its drill)
    else:
        add_item(p, CLEAR + (0.35 if p.HasHole() or p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH else 0.0))
for t in b.GetTracks():
    if t.GetNetname() == "GND":
        q = t.GetBoundingBox()
        gnd_track_boxes.append((tomm(q.GetLeft()), tomm(q.GetTop()), tomm(q.GetRight()), tomm(q.GetBottom())))
    else:
        add_item(t, CLEAR)
for ref in [f.GetReference() for f in b.GetFootprints()]:
    pass
for f in b.GetFootprints():                       # unplated holes and the mounting holes
    for p in f.Pads():
        if p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
            add_item(p, CLEAR + 0.3)


def free(x, y, r):
    l, t, rr, bt = x - r, y - r, x + r, y + r
    if l < BX0 + EDGE or t < BY0 + EDGE or rr > BX1 - EDGE or bt > BY1 - EDGE:
        return False
    for cx in range(int(l // CELL), int(rr // CELL) + 1):                     # every cell the square touches
        for cy in range(int(t // CELL), int(bt // CELL) + 1):
            for o in boxes.get((cx, cy), ()):
                if rr > o[0] and l < o[2] and bt > o[1] and t < o[3]:
                    return False
    return True


def put_via(x, y):
    v = pcbnew.PCB_VIA(b)
    v.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
    v.SetViaType(pcbnew.VIATYPE_THROUGH)
    v.SetWidth(pcbnew.PCB_LAYER_ID(0), mm(VIA_D)) if False else v.SetWidth(mm(VIA_D))
    v.SetDrill(mm(VIA_DRILL))
    v.SetNet(gnd)
    v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
    b.Add(v)
    add_box(x - VIA_D / 2 - 0.0, y - VIA_D / 2, x + VIA_D / 2, y + VIA_D / 2)
    return v


# ---- 1. GND SMD pads without a track
stubbed = 0
unplaced = []
for p in gnd_pads:
    if p.HasHole():
        continue
    q = p.GetBoundingBox()
    pb = (tomm(q.GetLeft()), tomm(q.GetTop()), tomm(q.GetRight()), tomm(q.GetBottom()))
    if any(g[2] > pb[0] - 0.01 and g[0] < pb[2] + 0.01 and g[3] > pb[1] - 0.01 and g[1] < pb[3] + 0.01 for g in gnd_track_boxes):
        continue
    px, py = tomm(p.GetPosition().x), tomm(p.GetPosition().y)
    layer = p.GetLayer()
    done = False
    for dist in (0.9, 1.2, 1.5, 1.9):
        for k in range(16):
            a = 2 * math.pi * k / 16
            x, y = px + dist * math.cos(a), py + dist * math.sin(a)
            if free(x, y, VIA_D / 2 + CLEAR):
                tr = pcbnew.PCB_TRACK(b)
                tr.SetStart(pcbnew.VECTOR2I(mm(px), mm(py)))
                tr.SetEnd(pcbnew.VECTOR2I(mm(x), mm(y)))
                tr.SetWidth(mm(0.25))
                tr.SetLayer(layer)
                tr.SetNet(gnd)
                b.Add(tr)
                put_via(x, y)
                stubbed += 1
                done = True
                break
        if done:
            break
    if not done:
        unplaced.append(p.GetParentFootprint().GetReference() + ":" + p.GetNumber())
print(f"GND pads with a stub and a via: {stubbed}; no room for: {len(unplaced)} {unplaced[:10]}")

# ---- 2. stitching grid
n = 0
y = BY0 + EDGE + 1.0
row = 0
while y < BY1 - EDGE:
    x = BX0 + EDGE + 1.0 + (STITCH / 2 if row % 2 else 0)
    while x < BX1 - EDGE:
        if free(x, y, VIA_D / 2 + CLEAR):
            put_via(x, y)
            n += 1
        x += STITCH
    y += STITCH
    row += 1
print("stitching vias:", n)

# ---- 3. outer GND pours
x0, y0, x1, y1 = bb.GetLeft() + mm(0.5), bb.GetTop() + mm(0.5), bb.GetRight() - mm(0.5), bb.GetBottom() - mm(0.5)
for layer in (pcbnew.F_Cu, pcbnew.B_Cu):
    z = pcbnew.ZONE(b)
    z.SetLayer(layer)
    z.SetNet(gnd)
    z.SetLocalClearance(mm(0.25))
    z.SetMinThickness(mm(0.2))
    z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
    z.SetThermalReliefGap(mm(0.3))
    z.SetThermalReliefSpokeWidth(mm(0.3))
    z.SetAssignedPriority(0)
    z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
    o = z.Outline()
    o.NewOutline()
    for (x, y) in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        o.Append(pcbnew.VECTOR2I(x, y))
    b.Add(z)
pcbnew.ZONE_FILLER(b).Fill(b.Zones())
pcbnew.SaveBoard(str(out), b)
print("saved", out, "zones", len(list(b.Zones())), "track items", len([t for t in b.GetTracks()]))
