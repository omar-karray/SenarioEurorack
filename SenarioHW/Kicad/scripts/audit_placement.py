#!/usr/bin/env python3
"""Placement audit of a board: do the back SMD parts keep GAP between each other? (same boxes as place_back.py: courtyard plus pads)
  audit_placement.py board.kicad_pcb      prints "pairs closer than GAP: N" and the worst pairs; exit code 1 when N > 0.   Run with KiCad's Python."""
import sys

import pcbnew

GAP = 0.5
mm = pcbnew.ToMM
b = pcbnew.LoadBoard(sys.argv[1])
bb = b.GetBoardEdgesBoundingBox()
right = mm(bb.GetRight()) + 1.0
boxes = []
for f in b.GetFootprints():
    if f.GetLayer() != pcbnew.B_Cu or any(p.HasHole() for p in f.Pads()) or mm(f.GetPosition().x) > right or f.GetReference() == "FACEPLATE1":
        continue
    c = f.GetCourtyard(pcbnew.B_CrtYd).BBox()
    box = [mm(c.GetLeft()), mm(c.GetTop()), mm(c.GetRight()), mm(c.GetBottom())] if c.GetWidth() > 0 else [1e9, 1e9, -1e9, -1e9]
    for p in f.Pads():
        q = p.GetBoundingBox()
        box = [min(box[0], mm(q.GetLeft())), min(box[1], mm(q.GetTop())), max(box[2], mm(q.GetRight())), max(box[3], mm(q.GetBottom()))]
    boxes.append((f.GetReference(), box))
bad = []
for i in range(len(boxes)):
    for j in range(i + 1, len(boxes)):
        a, c = boxes[i][1], boxes[j][1]
        dx, dy = max(a[0] - c[2], c[0] - a[2], 0), max(a[1] - c[3], c[1] - a[3], 0)
        d = (dx * dx + dy * dy) ** 0.5 if (dx or dy) else -1
        if d < GAP - 0.005:
            bad.append((round(d, 2), boxes[i][0], boxes[j][0]))
bad.sort()
print(f"pairs closer than {GAP} mm: {len(bad)} of {len(boxes)} back parts" + (f"; worst {bad[:5]}" if bad else ""))
sys.exit(1 if bad else 0)
