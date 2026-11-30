#!/usr/bin/env python3
"""Last step after the routing stages: GND stitching vias and the outer GND pours of the 6-layer board.

  finish_board.py routed.kicad_pcb [out.kicad_pcb]      (default: routed_finished.kicad_pcb next to the input; the input is never changed)

  1. a grid of GND stitching vias (STITCH mm pitch) on every free via site (stubplan.py's layer-aware model: clear of pads, drills, tracks and the other vias), so the GND pours of F.Cu, In2.Cu
     and B.Cu and the two GND planes In1.Cu / In4.Cu become one ground
  2. GND pours on F.Cu, In2.Cu and B.Cu (lowest priority, inset from the edge, islands removed) wherever the routing left room
  3. the zones are refilled and the board saved
The +3V3 plane (In3.Cu) and the GND planes are made by add_planes.py (build.sh); this script adds only what needs the routing to be finished.
Run with KiCad's Python from SenarioHW/Kicad."""
import sys
from pathlib import Path

import pcbnew

sys.path.insert(0, str(Path(__file__).parent))
import stubplan as SP

STITCH = 2.5                    # mm pitch of the stitching grid
INSET = 0.5                     # mm: pours stay this far from the board edge
mm, tomm = pcbnew.FromMM, pcbnew.ToMM

src = Path(sys.argv[1])
dst = Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_name(src.stem + "_finished.kicad_pcb")
b = pcbnew.LoadBoard(str(src))
gnd = b.FindNet("GND")
bb = b.GetBoardEdgesBoundingBox()
bounds = (tomm(bb.GetLeft()), tomm(bb.GetTop()), tomm(bb.GetRight()), tomm(bb.GetBottom()))
fps = {f.GetReference(): f for f in b.GetFootprints()}
static = SP.static_grid(fps, tracks=list(b.GetTracks()))
dyn = SP.Grid()
site = SP.Site(bounds, static, dyn, SP.VIA_D)

n = 0
row = 0
y = bounds[1] + SP.EDGE + 1.0
while y < bounds[3] - SP.EDGE:
    x = bounds[0] + SP.EDGE + 1.0 + (STITCH / 2 if row % 2 else 0)
    while x < bounds[2] - SP.EDGE:
        if site.via_free(x, y, "GND"):
            v = pcbnew.PCB_VIA(b)
            v.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
            v.SetViaType(pcbnew.VIATYPE_THROUGH)
            v.SetWidth(mm(SP.VIA_D))
            v.SetDrill(mm(SP.VIA_DRILL))
            v.SetNet(gnd)
            v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
            b.Add(v)
            dyn.add(x - SP.VIA_D / 2 - SP.CLEAR, y - SP.VIA_D / 2 - SP.CLEAR, x + SP.VIA_D / 2 + SP.CLEAR, y + SP.VIA_D / 2 + SP.CLEAR, ("blk", "GND"), None)
            n += 1
        x += STITCH
    y += STITCH
    row += 1
print("stitching vias:", n)

x0, y0, x1, y1 = bb.GetLeft() + mm(INSET), bb.GetTop() + mm(INSET), bb.GetRight() - mm(INSET), bb.GetBottom() - mm(INSET)
for layer in (pcbnew.F_Cu, pcbnew.In2_Cu, pcbnew.B_Cu):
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
pcbnew.SaveBoard(str(dst), b)
print("saved", dst, "| zones", len(list(b.Zones())), "| track items", len(list(b.GetTracks())))
