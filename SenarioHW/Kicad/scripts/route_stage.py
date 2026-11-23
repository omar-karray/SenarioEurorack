#!/usr/bin/env python3
"""Staged routing: power first, then audio / CV, then the other signals (each stage is one Freerouting job on the board the stage before left).

  route_stage.py prep  in.kicad_pcb out.kicad_pcb              plane stubs: every SMD GND / +3V3 pad gets a short track to a via or to a same-net pad (stubplan.py); fixed from now on
  route_stage.py dsn   board.kicad_pcb out.dsn STAGE           lock every track / via of the board (Freerouting must not rip them up), export the DSN, keep only the nets of STAGE
  route_stage.py ses   board.kicad_pcb in.ses out.kicad_pcb    import the stage's session into the board that exported the DSN
  route_stage.py nets  board.kicad_pcb STAGE                   print the nets that stay routable in the stage

STAGE = power (plane nets + rails) | audio (+ the audio / CV nets) | signals (everything); netroles.py says which net is which. The nets of a stage that is not asked for yet are removed from the DSN (their pads stay as obstacles).
Run with KiCad's Python from SenarioHW/Kicad."""
import re
import sys
from collections import defaultdict
from pathlib import Path

import pcbnew

sys.path.insert(0, str(Path(__file__).parent))
import netroles as NR
import stubplan as SP

mm, tomm = pcbnew.FromMM, pcbnew.ToMM
PLANE_NETS = NR.PLANE_NETS
VIA_D, VIA_DRILL = SP.VIA_D, SP.VIA_DRILL


def net_names(b):
    return sorted({p.GetNetname() for p in b.GetPads() if p.GetNetname()})


def prep(src, dst):
    b = pcbnew.LoadBoard(src)
    nets = {n: b.FindNet(n) for n in PLANE_NETS}
    bb = b.GetBoardEdgesBoundingBox()
    bounds = (tomm(bb.GetLeft()), tomm(bb.GetTop()), tomm(bb.GetRight()), tomm(bb.GetBottom()))
    fps = {f.GetReference(): f for f in b.GetFootprints()}
    static = SP.static_grid(fps, tracks=list(b.GetTracks()))        # copper already on the board (routed stages) blocks the stubs too
    dyn = SP.Grid()
    site = SP.Site(bounds, static, dyn, VIA_D)
    own = defaultdict(list)                                           # a plane pad that a track of its own net already touches needs no stub
    for t in b.GetTracks():
        own[t.GetNetname()].append(SP.bx(t))
    todo = []
    for ref, f in fps.items():
        for p in f.Pads():
            n = p.GetNetname()
            if n in nets and not p.HasHole():
                pb = SP.bx(p)
                if any(g[2] > pb[0] - 0.01 and g[0] < pb[2] + 0.01 and g[3] > pb[1] - 0.01 and g[1] < pb[3] + 0.01 for g in own.get(n, ())):
                    continue
                todo.append((n, ref, p))
    todo.sort(key=lambda r: (r[0] != "+3V3", r[1]))
    extra = defaultdict(list)                                         # vias placed so far, per net: anchors for the next stubs
    for n in PLANE_NETS:
        for t in b.GetTracks():
            if t.GetClass() == "PCB_VIA" and t.GetNetname() == n:
                extra[n].append((tomm(t.GetPosition().x), tomm(t.GetPosition().y)))
    stubbed, unplaced, anchored = defaultdict(int), [], 0
    for n, ref, p in todo:
        px, py = tomm(p.GetPosition().x), tomm(p.GetPosition().y)
        lay = SP.layer_of(p.GetParentFootprint())
        hit = SP.find_stub(site, px, py, lay, n, SP.anchors_for(fps, n, extra[n]), bent=True)
        if hit is None:
            unplaced.append(n + " " + ref + ":" + p.GetNumber())
            continue
        pcb_layer = pcbnew.B_Cu if lay == "B" else pcbnew.F_Cu
        pts = [(px, py)] + hit["path"]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            tr = pcbnew.PCB_TRACK(b)
            tr.SetStart(pcbnew.VECTOR2I(mm(x0), mm(y0)))
            tr.SetEnd(pcbnew.VECTOR2I(mm(x1), mm(y1)))
            tr.SetWidth(mm(SP.TRACK_W))
            tr.SetLayer(pcb_layer)
            tr.SetNet(nets[n])
            b.Add(tr)
        if hit["via"]:
            x, y = hit["via"]
            v = pcbnew.PCB_VIA(b)
            v.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
            v.SetViaType(pcbnew.VIATYPE_THROUGH)
            v.SetWidth(mm(VIA_D))
            v.SetDrill(mm(VIA_DRILL))
            v.SetNet(nets[n])
            v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
            b.Add(v)
            extra[n].append((x, y))
        else:
            anchored += 1
        for e in SP.stub_entries(px, py, hit, VIA_D, lay, n):
            dyn.add(*e)
        stubbed[n] += 1
    print(f"SMD plane pads with a stub: {dict(stubbed)} ({anchored} of them end on an existing same-net pad / via, no new via); no room for: {len(unplaced)} {unplaced[:30]}")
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
    keep = NR.stage_nets(names, stage)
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
        print("\n".join(sorted(NR.stage_nets(net_names(pcbnew.LoadBoard(sys.argv[2])), sys.argv[3]))))
