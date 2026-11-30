"""Plane-stub planning (shared by route_stage.py prep and fix_stub_room.py).

A plane stub joins an SMD pad of a plane net (GND on In1 / In4, +3V3 on In3) to its plane: a short track from the pad to either
  - a new via (0.3 mm hole) placed in free space, or
  - an ANCHOR: a same-net through-hole pad (its barrel already reaches the plane) or a same-net via that is already there (no new via).
The obstacle model is layer aware: a track on F.Cu is stopped only by copper on F.Cu and by what goes through the board (drills, vias, through-hole pads); a via is stopped by everything.

Obstacle boxes carry a tag:  None = blocks everything (NPTH);  "NET" = copper of that net: blocks every other net;  ("blk", "NET") = a drill or a via of that net: blocks every via and every track of another net,
but a track of the same net may touch it.  And a layer: "F" / "B" / None (both)."""
import math
import os
from collections import defaultdict

import pcbnew

mm, tomm = pcbnew.FromMM, pcbnew.ToMM
CLEAR = 0.2
EDGE = 1.0
VIA_D = float(os.environ.get("PLANE_VIA_D", "0.6"))                   # pad of the plane stub vias; the hole is VIA_DRILL (JLC's no-surcharge via is 0.45 pad / 0.3 hole)
VIA_DRILL = 0.3
CELL = 4.0
HOLE_RING = 0.45                                       # hole to hole: a via drill keeps this far from any other drill edge
STUB_DISTS = (0.9, 1.2, 1.5, 1.9, 2.3, 2.8, 3.4, 4.0)
BENT_DISTS = (2.0, 2.8, 3.6, 4.5, 5.5, 6.5)
ANCHOR_R = 6.0
TRACK_W = 0.25


def bx(it):
    q = it.GetBoundingBox()
    return (tomm(q.GetLeft()), tomm(q.GetTop()), tomm(q.GetRight()), tomm(q.GetBottom()))


class Grid:
    def __init__(self):
        self.c = defaultdict(list)

    def add(self, l, t, r, bt, tag, layer=None):
        o = (l, t, r, bt, tag, layer)
        for cx in range(int(l // CELL), int(r // CELL) + 1):
            for cy in range(int(t // CELL), int(bt // CELL) + 1):
                self.c[(cx, cy)].append(o)

    def hit(self, l, t, r, bt, net, via, layer):
        for cx in range(int(l // CELL), int(r // CELL) + 1):
            for cy in range(int(t // CELL), int(bt // CELL) + 1):
                for o in self.c.get((cx, cy), ()):
                    if not (r > o[0] and l < o[2] and bt > o[1] and t < o[3]):
                        continue
                    tag, ol = o[4], o[5]
                    if not via and ol is not None and ol != layer:
                        continue                       # a track does not see copper of the other layer
                    if tag is None:
                        return True
                    if isinstance(tag, tuple):
                        if via or tag[1] != net:
                            return True
                    elif tag != net:
                        return True
        return False


def layer_of(f):
    return "B" if f.GetLayer() == pcbnew.B_Cu else "F"


def pad_entries(f):
    """obstacle entries (l, t, r, b, tag, layer) of one footprint's pads"""
    out = []
    lay = layer_of(f)
    for p in f.Pads():
        q = bx(p)
        n = p.GetNetname()
        if p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
            out.append((q[0] - CLEAR - 0.35, q[1] - CLEAR - 0.35, q[2] + CLEAR + 0.35, q[3] + CLEAR + 0.35, None, None))
        elif p.HasHole():
            out.append((q[0] - CLEAR, q[1] - CLEAR, q[2] + CLEAR, q[3] + CLEAR, n, None))
            cx, cy = tomm(p.GetPosition().x), tomm(p.GetPosition().y)
            dr = max(tomm(p.GetDrillSize().x), tomm(p.GetDrillSize().y)) / 2 + HOLE_RING
            out.append((cx - dr, cy - dr, cx + dr, cy + dr, ("blk", n), None))
        else:
            out.append((q[0] - CLEAR, q[1] - CLEAR, q[2] + CLEAR, q[3] + CLEAR, n, lay))
    return out


def track_entries(t):
    q = bx(t)
    lay = "B" if t.GetLayer() == pcbnew.B_Cu else "F"
    if t.GetClass() == "PCB_VIA":
        return [(q[0] - CLEAR, q[1] - CLEAR, q[2] + CLEAR, q[3] + CLEAR, ("blk", t.GetNetname()), None)]
    return [(q[0] - CLEAR, q[1] - CLEAR, q[2] + CLEAR, q[3] + CLEAR, t.GetNetname(), lay)]


def static_grid(fps, skip=None, tracks=()):
    g = Grid()
    for ref, f in fps.items():
        if ref != skip:
            for e in pad_entries(f):
                g.add(*e)
    for t in tracks:
        for e in track_entries(t):
            g.add(*e)
    return g


class Site:
    def __init__(self, bounds, static, dyn, via_d):
        self.bx0, self.by0, self.bx1, self.by1 = bounds
        self.s, self.d, self.via_d = static, dyn, via_d

    def inside(self, x, y, r):
        return not (x - r < self.bx0 + EDGE or y - r < self.by0 + EDGE or x + r > self.bx1 - EDGE or y + r > self.by1 - EDGE)

    def via_free(self, x, y, net):
        r = self.via_d / 2 + CLEAR
        return self.inside(x, y, r) and not (self.s.hit(x - r, y - r, x + r, y + r, net, True, None) or self.d.hit(x - r, y - r, x + r, y + r, net, True, None))

    def trk_free(self, x, y, net, layer):
        r = TRACK_W / 2
        return self.inside(x, y, r) and not (self.s.hit(x - r, y - r, x + r, y + r, net, False, layer) or self.d.hit(x - r, y - r, x + r, y + r, net, False, layer))

    def seg_free(self, x0, y0, x1, y1, net, layer):
        n = max(1, int(math.hypot(x1 - x0, y1 - y0) / 0.1))
        return all(self.trk_free(x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n, net, layer) for k in range(1, n + 1))


def find_stub(site, px, py, layer, net, anchors, bent=False):
    """-> {"path": [(x, y), ...] points after the pad, "via": (x, y) or None} or None.
    Order: straight stub to a new via; straight track to an anchor; (bent) the same with one bend."""
    ang0 = 0 if layer == "F" else 0.2
    exact = [2 * math.pi * k / 8 for k in range(8)]                      # along the axes and the diagonals first: a one-row corridor is only found by an exact direction
    angles = exact + [2 * math.pi * k / 32 + ang0 for k in range(32)]
    for dist in STUB_DISTS:
        for a in angles:
            x, y = px + dist * math.cos(a), py + dist * math.sin(a)
            if site.via_free(x, y, net) and site.seg_free(px, py, x, y, net, layer):
                return {"path": [(x, y)], "via": (x, y)}
    near = sorted((math.hypot(ax - px, ay - py), ax, ay) for ax, ay in anchors if math.hypot(ax - px, ay - py) <= ANCHOR_R)
    for _, ax, ay in near:
        if site.seg_free(px, py, ax, ay, net, layer):
            return {"path": [(ax, ay)], "via": None}
    if bent:
        way = []
        for r in (0.5, 0.8, 1.2, 1.7):
            for a in exact + [2 * math.pi * m / 24 + ang0 for m in range(24)]:
                wx, wy = px + r * math.cos(a), py + r * math.sin(a)
                if site.seg_free(px, py, wx, wy, net, layer):
                    way.append((wx, wy))
        for _, ax, ay in near:
            for wx, wy in way:
                if site.seg_free(wx, wy, ax, ay, net, layer):
                    return {"path": [(wx, wy), (ax, ay)], "via": None}
        for dist in BENT_DISTS:
            for a in exact + [2 * math.pi * k / 48 + ang0 for k in range(48)]:
                x, y = px + dist * math.cos(a), py + dist * math.sin(a)
                if not site.via_free(x, y, net):
                    continue
                for wx, wy in way:
                    if site.seg_free(wx, wy, x, y, net, layer):
                        return {"path": [(wx, wy), (x, y)], "via": (x, y)}
    return None


def stub_entries(px, py, hit, via_d, layer, net):
    """obstacle entries a planned stub leaves behind"""
    out = []
    pts = [(px, py)] + hit["path"]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        out.append((min(x0, x1) - TRACK_W / 2 - CLEAR, min(y0, y1) - TRACK_W / 2 - CLEAR, max(x0, x1) + TRACK_W / 2 + CLEAR, max(y0, y1) + TRACK_W / 2 + CLEAR, net, layer))
    if hit["via"]:
        x, y = hit["via"]
        out.append((x - via_d / 2 - CLEAR, y - via_d / 2 - CLEAR, x + via_d / 2 + CLEAR, y + via_d / 2 + CLEAR, ("blk", net), None))
    return out


def anchors_for(fps, net, extra=()):
    """same-net through-hole pad centres (their barrel reaches the plane) and the vias already planned"""
    out = []
    for f in fps.values():
        for p in f.Pads():
            if p.GetNetname() == net and p.HasHole():
                out.append((tomm(p.GetPosition().x), tomm(p.GetPosition().y)))
    out.extend(extra)
    return out
