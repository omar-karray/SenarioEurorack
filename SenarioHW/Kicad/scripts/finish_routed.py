#!/usr/bin/env python3
"""After Freerouting: import the session (.ses) into a COPY of the board, add the outer GND pours (F.Cu and B.Cu, lowest priority, inset from the edge), refill every zone and save routing/Senario_routed.kicad_pcb.
The unrouted Senario.kicad_pcb (generated placement) is never touched.

Run with KiCad's Python from SenarioHW/Kicad:  finish_routed.py routing/Senario.ses [out.kicad_pcb]"""
import sys
from pathlib import Path
import pcbnew

KDIR = Path(__file__).resolve().parent.parent
ses = Path(sys.argv[1])
out = Path(sys.argv[2]) if len(sys.argv) > 2 else KDIR / "routing" / "Senario_routed.kicad_pcb"
mm = pcbnew.FromMM
b = pcbnew.LoadBoard(str(KDIR / "Senario.kicad_pcb"))
print("import ses:", pcbnew.ImportSpecctraSES(b, str(ses)))
bb = b.GetBoardEdgesBoundingBox()
x0, y0, x1, y1 = bb.GetLeft() + mm(0.5), bb.GetTop() + mm(0.5), bb.GetRight() - mm(0.5), bb.GetBottom() - mm(0.5)
for layer in (pcbnew.F_Cu, pcbnew.B_Cu):
    z = pcbnew.ZONE(b)
    z.SetLayer(layer)
    z.SetNet(b.FindNet("GND"))
    z.SetLocalClearance(mm(0.25))
    z.SetMinThickness(mm(0.2))
    z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
    z.SetThermalReliefGap(mm(0.3))
    z.SetThermalReliefSpokeWidth(mm(0.3))
    z.SetAssignedPriority(0)
    z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_AREA)
    z.SetMinIslandArea(mm(1.0) * mm(1.0) * 4)
    o = z.Outline()
    o.NewOutline()
    for (x, y) in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        o.Append(pcbnew.VECTOR2I(x, y))
    b.Add(z)
pcbnew.ZONE_FILLER(b).Fill(b.Zones())
pcbnew.SaveBoard(str(out), b)
print("saved", out, "zones", len(list(b.Zones())), "tracks", len([t for t in b.GetTracks()]))
