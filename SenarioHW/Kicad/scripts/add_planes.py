#!/usr/bin/env python3
"""Inner planes of the 6-layer board (stack after the PCB design guide's recommended 6-layer: Sig / GND / Sig / PWR / GND / Sig):

  F.Cu   signal
  In1.Cu solid GND plane
  In2.Cu signal (routable: the audio / CV nets and whatever else the outer layers cannot take; it sits next to the In1 GND plane)
  In3.Cu solid +3V3 plane (every +3V3 pad gets a stub and a via, like the GND pads)
  In4.Cu solid GND plane
  B.Cu   signal
  The other rails (+12V, -12V, +5V, +5V_LED, +3V3A, -10V_REF ...) are the "Power" net class (tracks), the outer layers get their GND pours AFTER routing (finish_routed.py), with stitching vias.
  The stackup block (thicknesses, prepreg) is NOT written here: take the JLCPCB 6-layer stackup you order (jlcpcb.com/impedance) and enter it in KiCad's board setup if you need impedance.

Run with KiCad's Python from SenarioHW/Kicad:  add_planes.py [board.kicad_pcb]   (build.sh does it after place_back.py)"""
import sys
from pathlib import Path
import pcbnew

KDIR = Path(__file__).resolve().parent.parent
BOARD_FILE = Path(sys.argv[1]) if len(sys.argv) > 1 else KDIR / "Senario.kicad_pcb"
INSET = 0.5                                   # mm from the board edge
mm = pcbnew.FromMM
b = pcbnew.LoadBoard(str(BOARD_FILE))
assert b.GetCopperLayerCount() == 6, "the board is not 6 layers"
for z in [zz for zz in b.Zones()]:
    b.Remove(z)
bb = b.GetBoardEdgesBoundingBox()
x0, y0, x1, y1 = bb.GetLeft() + mm(INSET), bb.GetTop() + mm(INSET), bb.GetRight() - mm(INSET), bb.GetBottom() - mm(INSET)
for layer, net in ((pcbnew.In1_Cu, "GND"), (pcbnew.In3_Cu, "+3V3"), (pcbnew.In4_Cu, "GND")):
    z = pcbnew.ZONE(b)
    z.SetLayer(layer)
    z.SetNet(b.FindNet(net))
    z.SetIsRuleArea(False)
    z.SetLocalClearance(mm(0.25))
    z.SetMinThickness(mm(0.2))
    z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
    z.SetThermalReliefGap(mm(0.3))
    z.SetThermalReliefSpokeWidth(mm(0.3))
    z.SetAssignedPriority(1)
    outline = z.Outline()
    outline.NewOutline()
    for (x, y) in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        outline.Append(pcbnew.VECTOR2I(x, y))
    b.Add(z)
# edge keep-out for tracks and vias on the outer layers (the autorouter has its own, smaller, copper-to-edge clearance: this strip keeps tracks 0.32 mm off the board edge)
KO = 0.32
rects = ((bb.GetLeft(), bb.GetTop(), bb.GetRight(), bb.GetTop() + mm(KO)), (bb.GetLeft(), bb.GetBottom() - mm(KO), bb.GetRight(), bb.GetBottom()),
         (bb.GetLeft(), bb.GetTop(), bb.GetLeft() + mm(KO), bb.GetBottom()), (bb.GetRight() - mm(KO), bb.GetTop(), bb.GetRight(), bb.GetBottom()))
for (rx0, ry0, rx1, ry1) in rects:
    k = pcbnew.ZONE(b)
    k.SetIsRuleArea(True)
    ls = pcbnew.LSET()
    ls.AddLayer(pcbnew.F_Cu)
    ls.AddLayer(pcbnew.In2_Cu)
    ls.AddLayer(pcbnew.B_Cu)
    k.SetLayerSet(ls)
    k.SetDoNotAllowTracks(True)
    k.SetDoNotAllowVias(True)
    k.SetDoNotAllowPads(False)
    k.SetDoNotAllowZoneFills(False)
    k.SetDoNotAllowFootprints(False)
    ko = k.Outline()
    ko.NewOutline()
    for (x, y) in ((rx0, ry0), (rx1, ry0), (rx1, ry1), (rx0, ry1)):
        ko.Append(pcbnew.VECTOR2I(x, y))
    b.Add(k)
pcbnew.ZONE_FILLER(b).Fill(b.Zones())
pcbnew.SaveBoard(str(BOARD_FILE), b)
print("planes saved: In1.Cu GND, In3.Cu +3V3, In4.Cu GND (In2.Cu signal)")
