"""Run with the KiCad 9 Python interpreter. Verify outer pad and trace geometry plus filled planes."""

from pathlib import Path
import csv, json, pcbnew as k

if not __debug__:
    raise SystemExit("Enable assertions")
r = Path(__file__).resolve().parent
b = k.LoadBoard(str(r / "ISO06/ISO06.kicad_pcb"))
assert b.GetCopperLayerCount() == 4


def mm(x):
    return round(x / 1e6, 5)


bounds = {}
count = 0


def check(n, l, x1, x2):
    side = "H" if x1 + x2 < 280 else "C"
    assert n.startswith(side + "_") or n.startswith("unconnected-"), (n, l, x1, x2)
    assert x2 <= 135.95 if side == "H" else x1 >= 144.05, (n, x1, x2)
    L = bounds.setdefault(b.GetLayerName(l), [0, 300])
    if side == "H":
        L[0] = max(L[0], x2)
    else:
        L[1] = min(L[1], x1)


layers = [k.F_Cu, k.In1_Cu, k.In2_Cu, k.B_Cu]
found = {}
for f in b.GetFootprints():
    for pad in f.Pads():
        x, y = pad.GetPosition()
        n = pad.GetNetname()
        found[f.GetReference() + "." + pad.GetNumber()] = (
            n if not n.startswith("unconnected-") else "NC",
            mm(x) - 50,
            mm(y) - 55,
        )
        box = pad.GetBoundingBox()
        for l in layers:
            if pad.IsOnLayer(l):
                check(n, l, mm(box.GetLeft()), mm(box.GetRight()))
expected = {}
with (r / "ISO06/Pads.csv").open(encoding="utf-8-sig") as file:
    for row in list(csv.reader(file, delimiter=";"))[1:]:
        ref, n, x, y = row
        expected[ref] = n
        a, u, v = found[ref]
        assert a == n and abs(float(x) - u) < 0.001 and abs(float(y) - v) < 0.001, (
            ref,
            n,
            x,
            y,
            a,
            u,
            v,
        )
assert set(found) == set(expected)
for p in b.GetTracks():
    is_via = isinstance(p, k.PCB_VIA)
    a, bx = p.GetStart().x, p.GetEnd().x
    for l in layers if is_via else [p.GetLayer()]:
        check(
            p.GetNetname(),
            l,
            mm(min(a, bx) - (p.GetWidth(l) if is_via else p.GetWidth()) / 2),
            mm(max(a, bx) + (p.GetWidth(l) if is_via else p.GetWidth()) / 2),
        )
assert len(b.Zones()) == 8 and sum(z.GetIsRuleArea() for z in b.Zones()) == 4
for z in b.Zones():
    if z.GetIsRuleArea():
        continue
    l = z.GetLayer()
    pp = z.GetFilledPolysList(l)
    assert pp.FullPointCount() > 0
    bb = pp.BBox()
    check(z.GetNetname(), l, mm(bb.GetLeft()), mm(bb.GetRight()))
assert not [x for x in b.GetDrawings() if x.GetLayer() in layers]
for v in bounds.values():
    assert v[1] - v[0] >= 8.0999
data = {
    "pads": len(found),
    "segments_and_vias": len(b.GetTracks()),
    "x_without_copper_mm": {l: [*v, round(v[1] - v[0], 4)] for l, v in bounds.items()},
}
print(data)
(r / "checks/clearance.json").write_text(
    json.dumps(data, indent=2) + "\n", encoding="utf-8"
)
