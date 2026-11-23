#!/usr/bin/env python3
"""Inner planes of the 4-layer board (JLC04161H-7628, 1.6 mm: F.Cu 0.035 / prepreg 0.2104 / In1.Cu 0.0152 / core 1.065 / In2.Cu 0.0152 / prepreg 0.2104 / B.Cu 0.035):

  In1.Cu = solid GND plane, In2.Cu = solid GND plane: every signal on F.Cu AND on B.Cu has a GND reference next to it (the audio, CV, I2C, SPI, SDMMC, USB), the two planes are tied together by the GND vias.
  No power plane: +3V3 is the "Rail" net class (0.3 mm tracks) and +12V, -12V, +5V, +5V_LED, +3V3A, -10V_REF ... the "Power" net class (0.5 mm tracks) on the outer layers; local +3V3 / +5V pours are drawn after routing.
  The outer layers get their GND pours AFTER routing (finish_routed.py), with stitching vias.

Run with KiCad's Python from SenarioHW/Kicad:  add_planes.py [board.kicad_pcb]   (build.sh does it after place_back.py)"""
import sys
from pathlib import Path
import pcbnew

KDIR = Path(__file__).resolve().parent.parent
BOARD_FILE = Path(sys.argv[1]) if len(sys.argv) > 1 else KDIR / "Senario.kicad_pcb"
INSET = 0.5                                   # mm from the board edge
mm = pcbnew.FromMM
b = pcbnew.LoadBoard(str(BOARD_FILE))
assert b.GetCopperLayerCount() == 4, "the board is not 4 layers"
for z in [zz for zz in b.Zones()]:
    b.Remove(z)
bb = b.GetBoardEdgesBoundingBox()
x0, y0, x1, y1 = bb.GetLeft() + mm(INSET), bb.GetTop() + mm(INSET), bb.GetRight() - mm(INSET), bb.GetBottom() - mm(INSET)
for layer, net in ((pcbnew.In1_Cu, "GND"), (pcbnew.In2_Cu, "GND")):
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
txt = BOARD_FILE.read_text()
if "(stackup" not in txt:                      # the stackup of the JLCPCB 4-layer 1.6 mm board, 7628 prepreg
    stack = ('\t\t(stackup\n\t\t\t(layer "F.SilkS" (type "Top Silk Screen"))\n\t\t\t(layer "F.Paste" (type "Top Solder Paste"))\n'
             '\t\t\t(layer "F.Mask" (type "Top Solder Mask") (color "Green") (thickness 0.01))\n\t\t\t(layer "F.Cu" (type "copper") (thickness 0.035))\n'
             '\t\t\t(layer "dielectric 1" (type "prepreg") (thickness 0.2104) (material "7628") (epsilon_r 4.4) (loss_tangent 0.02))\n'
             '\t\t\t(layer "In1.Cu" (type "copper") (thickness 0.0152))\n'
             '\t\t\t(layer "dielectric 2" (type "core") (thickness 1.065) (material "FR4") (epsilon_r 4.6) (loss_tangent 0.02))\n'
             '\t\t\t(layer "In2.Cu" (type "copper") (thickness 0.0152))\n'
             '\t\t\t(layer "dielectric 3" (type "prepreg") (thickness 0.2104) (material "7628") (epsilon_r 4.4) (loss_tangent 0.02))\n'
             '\t\t\t(layer "B.Cu" (type "copper") (thickness 0.035))\n'
             '\t\t\t(layer "B.Mask" (type "Bottom Solder Mask") (color "Green") (thickness 0.01))\n\t\t\t(layer "B.Paste" (type "Bottom Solder Paste"))\n'
             '\t\t\t(layer "B.SilkS" (type "Bottom Silk Screen"))\n\t\t\t(copper_finish "ENIG")\n\t\t\t(dielectric_constraints no)\n\t\t)\n')
    if "\t(setup\n" in txt:
        BOARD_FILE.write_text(txt.replace("\t(setup\n", "\t(setup\n" + stack, 1))
print("planes saved: In1.Cu GND, In2.Cu GND")
