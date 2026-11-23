#!/usr/bin/env python3
"""Staged routing: power first, then audio / CV, then the other signals (each stage is one Freerouting job on the board the stage before left).

  route_stage.py prep  in.kicad_pcb out.kicad_pcb              GND stubs: every SMD GND pad gets a short stub and a via to the two GND planes (fixed from now on)
  route_stage.py dsn   board.kicad_pcb out.dsn STAGE           lock every track / via of the board (Freerouting must not rip them up), export the DSN, keep only the nets of STAGE
  route_stage.py ses   board.kicad_pcb in.ses out.kicad_pcb    import the stage's session into the board that exported the DSN
  route_stage.py nets  STAGE                                   print the nets of the stage

STAGE = power (rails + GND) | audio (+ the audio / CV nets) | signals (everything). The nets of a stage that is not asked for yet are removed from the DSN (their pads stay as obstacles).
Run with KiCad's Python from SenarioHW/Kicad."""
import math
import re
import sys
from collections import defaultdict

import pcbnew

mm, tomm = pcbnew.FromMM, pcbnew.ToMM
RAILS = ["+3V3", "+3V3A", "+12V", "+12V_FB", "+12V_IN", "+5V", "+5V_LED", "+5V_USB", "-10V_REF", "-12V", "-12V_FB", "-12V_IN", "DSY_VIN", "+5V_LDO"]
AUDIO = re.compile(r"^(AIN|AOUT|CVIN|CVO|CVOUT|SIN_|SOL_|SOR_|SEED_IN|SEED_OUT|EXT_IN|EXT_OUT|E[01]_|X[01]_|VCOM|CV_IN_|CV_OUT_)")
import os
VIA_D, VIA_DRILL, CLEAR, EDGE = float(os.environ.get("PLANE_VIA_D", "0.6")), 0.3, 0.2, 1.0       # PLANE_VIA_D: pad of the plane stub vias (0.3 hole; JLC's no-surcharge via is 0.45 pad / 0.3 hole)


def stage_nets(board_nets, stage):
    """nets that stay routable in this stage"""
    out = {"GND"} | set(RAILS)
    if stage in ("audio", "signals"):
        out |= {n for n in board_nets if AUDIO.match(n)}
    if stage == "signals":
        out |= set(board_nets)
    return out & set(board_nets) if stage != "signals" else set(board_nets)


def net_names(b):
    return sorted({p.GetNetname() for p in b.GetPads() if p.GetNetname()})


STUB_DISTS = (0.9, 1.2, 1.5, 1.9, 2.3, 2.8, 3.4, 4.0)


def find_stub(px, py, layer, net, free, seg_free):
    """first free via site for a plane stub from the pad at (px, py): rings of 32 directions at STUB_DISTS; free(x, y, r, net) and seg_free(x0, y0, x1, y1, r, net) say whether a disc / the stub is clear"""
    ang0 = 0 if layer == pcbnew.F_Cu else 0.2
    for dist in STUB_DISTS:
        for k in range(32):
            a = 2 * math.pi * k / 32 + ang0
            x, y = px + dist * math.cos(a), py + dist * math.sin(a)
            if free(x, y, VIA_D / 2 + CLEAR, net) and seg_free(px, py, x, y, 0.125, net):
                return x, y
    return None


PLANE_NETS = ("GND", "+3V3")          # nets that have a plane: In1 / In4 GND, In3 +3V3; every SMD pad of them gets a stub and a via


def prep(src, dst):
    b = pcbnew.LoadBoard(src)
    nets = {n: b.FindNet(n) for n in PLANE_NETS}
    bb = b.GetBoardEdgesBoundingBox()
    BX0, BY0, BX1, BY1 = tomm(bb.GetLeft()), tomm(bb.GetTop()), tomm(bb.GetRight()), tomm(bb.GetBottom())
    boxes = defaultdict(list)                       # cell -> [(l, t, r, b, net or None)]; net None = an obstacle for every net (drills, vias, stubs)
    CELL = 4.0

    def add_box(l, t, r, bt, net):
        for cx in range(int(l // CELL), int(r // CELL) + 1):
            for cy in range(int(t // CELL), int(bt // CELL) + 1):
                boxes[(cx, cy)].append((l, t, r, bt, net))

    def add_item(it, infl, net):
        q = it.GetBoundingBox()
        add_box(tomm(q.GetLeft()) - infl, tomm(q.GetTop()) - infl, tomm(q.GetRight()) + infl, tomm(q.GetBottom()) + infl, net)

    # copper already on the board (routed stages): obstacles for the stubs; a plane pad that a track of its own net already touches needs no stub
    own = defaultdict(list)
    for t in b.GetTracks():
        q = t.GetBoundingBox()
        bx = (tomm(q.GetLeft()), tomm(q.GetTop()), tomm(q.GetRight()), tomm(q.GetBottom()))
        if t.GetClass() == "PCB_VIA":
            add_box(bx[0] - CLEAR, bx[1] - CLEAR, bx[2] + CLEAR, bx[3] + CLEAR, None)
        else:
            add_box(bx[0] - CLEAR, bx[1] - CLEAR, bx[2] + CLEAR, bx[3] + CLEAR, t.GetNetname())
        own[t.GetNetname()].append(bx)
    plane_pads = []
    for p in b.GetPads():
        n = p.GetNetname()
        if p.HasHole() or p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
            add_item(p, CLEAR + 0.35, None)               # a drill: no via near it, whatever the net
        else:
            add_item(p, CLEAR, n)
        if n in nets and not p.HasHole():
            q = p.GetBoundingBox()
            pb = (tomm(q.GetLeft()), tomm(q.GetTop()), tomm(q.GetRight()), tomm(q.GetBottom()))
            if any(g[2] > pb[0] - 0.01 and g[0] < pb[2] + 0.01 and g[3] > pb[1] - 0.01 and g[1] < pb[3] + 0.01 for g in own.get(n, ())):
                continue
            plane_pads.append(p)
    for f in b.GetFootprints():
        for p in f.Pads():
            if p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
                add_item(p, CLEAR + 0.3, None)

    def free(x, y, r, net):
        if x - r < BX0 + EDGE or y - r < BY0 + EDGE or x + r > BX1 - EDGE or y + r > BY1 - EDGE:
            return False
        for cx in range(int((x - r) // CELL), int((x + r) // CELL) + 1):      # every cell the square touches
            for cy in range(int((y - r) // CELL), int((y + r) // CELL) + 1):
                for o in boxes.get((cx, cy), ()):
                    if o[4] == net:
                        continue
                    if x + r > o[0] and x - r < o[2] and y + r > o[1] and y - r < o[3]:
                        return False
        return True

    def seg_free(x0, y0, x1, y1, r, net):
        n = max(1, int(math.hypot(x1 - x0, y1 - y0) / 0.1))
        return all(free(x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n, r, net) for k in range(1, n + 1))

    stubbed, unplaced = defaultdict(int), []
    for p in sorted(plane_pads, key=lambda q: (q.GetNetname() != "+3V3", q.GetParentFootprint().GetReference())):
        net = p.GetNetname()
        px, py = tomm(p.GetPosition().x), tomm(p.GetPosition().y)
        layer = pcbnew.B_Cu if p.GetParentFootprint().GetLayer() == pcbnew.B_Cu else pcbnew.F_Cu     # pad.GetLayer() says F.Cu for the pads of a bottom-side part
        hit = find_stub(px, py, layer, net, free, seg_free)
        done = hit is not None
        if done:
            x, y = hit
            tr = pcbnew.PCB_TRACK(b)
            tr.SetStart(pcbnew.VECTOR2I(mm(px), mm(py)))
            tr.SetEnd(pcbnew.VECTOR2I(mm(x), mm(y)))
            tr.SetWidth(mm(0.25))
            tr.SetLayer(layer)
            tr.SetNet(nets[net])
            b.Add(tr)
            v = pcbnew.PCB_VIA(b)
            v.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
            v.SetViaType(pcbnew.VIATYPE_THROUGH)
            v.SetWidth(mm(VIA_D))
            v.SetDrill(mm(VIA_DRILL))
            v.SetNet(nets[net])
            v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
            b.Add(v)
            add_box(x - VIA_D / 2 - CLEAR, y - VIA_D / 2 - CLEAR, x + VIA_D / 2 + CLEAR, y + VIA_D / 2 + CLEAR, None)     # a via blocks every net, its own too (hole to hole)
            add_box(min(px, x) - 0.125 - CLEAR, min(py, y) - 0.125 - CLEAR, max(px, x) + 0.125 + CLEAR, max(py, y) + 0.125 + CLEAR, net)
            stubbed[net] += 1
        if not done:
            unplaced.append(net + " " + p.GetParentFootprint().GetReference() + ":" + p.GetNumber())
    print(f"SMD plane pads with a stub and a via: {dict(stubbed)}; no room for: {len(unplaced)} {unplaced[:30]}")
    pcbnew.SaveBoard(dst, b)
    print("saved", dst)


def filter_dsn(text, drop):
    src = text.split("\n")
    out, i, removed = [], 0, 0
    while i < len(src):
        line = src[i]
        m = re.match(r'^    \(net (\S+)\s*$', line)
        if m and m.group(1).strip('"') in drop:
            removed += 1
            i += 1
            while not re.match(r'^    \)\s*$', src[i]):
                i += 1
            i += 1
            continue
        if line.startswith("    (class "):
            head = [line]
            j = i + 1
            while "(circuit" not in src[j]:
                head.append(src[j])
                j += 1
            toks = " ".join(h.strip() for h in head)[len("(class "):].split()
            out.append("    (class " + toks[0] + (" " + " ".join(t for t in toks[1:] if t.strip('"') not in drop) if len(toks) > 1 else ""))
            i = j
            continue
        out.append(line)
        i += 1
    return "\n".join(out), removed


def dsn(src, dst, stage):
    b = pcbnew.LoadBoard(src)
    for t in b.GetTracks():
        t.SetLocked(True)
    names = net_names(b)
    keep = stage_nets(names, stage)
    tmp = dst + ".full"
    ok = pcbnew.ExportSpecctraDSN(b, tmp)
    text = open(tmp).read()
    drop = {n for n in names if n not in keep}
    text, removed = filter_dsn(text, drop)
    open(dst, "w").write(text)
    fixed = len(re.findall(r"\(type fix\)", text))
    print(f"export {ok}: stage {stage}: {len(keep)} nets routable, {removed} removed; fixed wires {fixed}; saved {dst}")


def _key(t):
    if t.GetClass() == "PCB_VIA":
        return ("via", t.GetPosition().x, t.GetPosition().y, t.GetNetname())
    return ("trk", t.GetLayer(), min((t.GetStart().x, t.GetStart().y), (t.GetEnd().x, t.GetEnd().y)), max((t.GetStart().x, t.GetStart().y), (t.GetEnd().x, t.GetEnd().y)), t.GetNetname())


def ses(src, ses_file, dst):
    """ImportSpecctraSES wipes the tracks and vias of the board and Freerouting writes only the wires it routed (the fixed ones of the earlier stages are not in the session):
    keep a copy of the board's copper before the import and put back what the import did not bring."""
    b = pcbnew.LoadBoard(src)
    old = [(_key(t), t.Duplicate()) for t in b.GetTracks()]
    print("import ses:", pcbnew.ImportSpecctraSES(b, ses_file), "board copper before:", len(old), "after the import:", len(list(b.GetTracks())))
    have = {_key(t) for t in b.GetTracks()}
    back = 0
    for k, t in old:
        if k not in have:
            b.Add(t)
            back += 1
    print(f"put back {back} fixed tracks / vias of the earlier stages; board copper now {len(list(b.GetTracks()))}")
    pcbnew.SaveBoard(dst, b)
    print("saved", dst)


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "prep":
        prep(sys.argv[2], sys.argv[3])
    elif mode == "dsn":
        dsn(sys.argv[2], sys.argv[3], sys.argv[4])
    elif mode == "ses":
        ses(sys.argv[2], sys.argv[3], sys.argv[4])
    elif mode == "nets":
        print("see stage_nets()")
