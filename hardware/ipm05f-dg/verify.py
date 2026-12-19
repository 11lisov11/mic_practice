"""Recheck MIC IPM05F-DG R05 in a scratch directory. No hardware and no release outputs."""

from pathlib import Path
import math, re, json, csv, shutil, subprocess, os, tempfile, collections
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict

if not __debug__:
    raise RuntimeError("Run without -O: assertions are part of the test")
out = Path(__file__).resolve().parent
tmp = tempfile.TemporaryDirectory(prefix="mic-r05-check-")
d = Path(tmp.name)
b = d / "KiCad_R05"
shutil.copytree(out / b.name, b)
a = d / "reports"
a.mkdir()
e = out / "Standard_JSON"
fn = "IPM05F-DG"
pcb = b / (fn + ".kicad_pcb")
sch = b / (fn + ".kicad_sch")


def read(f):
    return f.read_text(encoding="utf-8-sig")


def rows(f, items):
    with f.open("w", encoding="utf-8-sig", newline="") as h:
        csv.writer(h, delimiter=";").writerows(items)


nc = "unconnected-(U1-NC-Pad1)"
cli = os.environ.get("KICAD_CLI", "kicad-cli")


def run(*args):
    subprocess.run([cli, *map(str, args)], cwd=b, check=True)


run("version")
run("pcb", "drc", "--schematic-parity", "--format", "json", "-o", a / "DRC.json", pcb)
run("sch", "erc", "--format", "json", "-o", a / "ERC.json", sch)
for n in ["DRC", "ERC"]:
    r = json.loads(read(a / (n + ".json")))
    for i, t in r.items():
        if i == "sheets":
            t = [x for w in t for x in w["violations"]]
        if type(t) == list and t and isinstance(t[0], dict):
            print(i, len(t), Counter((v.get("severity"), v.get("type")) for v in t))
            print(str(t[:1])[:260])
test = d / "r5dry"
test.mkdir(exist_ok=True)
run("pcb", "export", "drill", "--excellon-units", "mm", "-o", str(test) + "/", pcb)
run("pcb", "export", "ipcd356", "-o", test / "test.ipc", pcb)
run("sch", "export", "netlist", "--format", "kicadxml", "-o", test / "net.xml", sch)
run("sch", "export", "svg", "-o", str(test) + "/", sch)

run(
    "pcb",
    "export",
    "gerbers",
    "-l",
    "F.Cu,B.Cu,F.Mask,B.Mask,F.Paste,F.Silkscreen,Edge.Cuts",
    "-o",
    str(test) + "/",
    pcb,
)

assert not any(
    json.loads(read(a / "DRC.json"))[k]
    for k in ("violations", "unconnected_items", "schematic_parity")
)
assert all(
    not sheet["violations"] for sheet in json.loads(read(a / "ERC.json"))["sheets"]
)
xml = ET.parse(test / "net.xml")
c36 = xml.find(".//comp[@ref='C36']")
assert c36.findtext("value") == "DNP" and c36.find("property[@name='dnp']") is not None
assert "TO.C,C36*" not in read(next(test.glob("*.gtp")))
assert "TO.C,C35*" in read(next(test.glob("*.gtp")))
import networkx as nx

z = d / "r5dry"


def ger(ext):
    t = read(next(z.glob("*." + ext)))
    assert t.strip().endswith("M02*")
    return t


def flashes(ext):
    return Counter(re.findall("X([0-9]+)Y-([0-9]+)D03", ger(ext)))


for cu, ma in [("gtl", "gts"), ("gbl", "gbs")]:
    t = ger(cu)
    p = flashes(cu)
    m = flashes(ma)
    assert p[("119522000", "67721000")] == m[("119522000", "67721000")] == 1
    assert t.count("TO.P,U1,") == 26 and t.count("TO.P,U2,") == (
        14 if cu == "gtl" else 0
    )
    assert m <= p and sum((p - m).values()) == 106
    print(cu, len(p), ma, len(m))
g = nx.Graph()
for t in ger("gm1").splitlines():
    if not t.startswith("X"):
        continue
    xy = tuple(map(int, re.match(r"X(\d+)Y-(\d+)", t).groups()))
    if t.endswith("D02*"):
        last = xy
    if t.endswith("D01*"):
        g.add_edge(last, xy)
        last = xy
assert len(g) == 16 and nx.is_connected(g) and all(j == 2 for i, j in g.degree)
print("Edge.Cuts: one closed loop, 16 edges")
assert ger("gto").count("D01*") > 100
print("F.SilkS present")


# Reconstruct the one-sheet Standard netlist. Compare physical pad IDs and geometry in both formats.
def parse(f):
    cur = []
    stack = []
    for x in re.findall(r'"(?:\\.|[^"\\])*"|[()]|[^\s()"]+', f):
        if x == "(":
            stack.append(cur)
            cur = []
            stack[-1].append(cur)
        elif x == ")":
            cur = stack.pop()
        else:
            cur.append(json.loads(x) if x.startswith('"') else x)
    assert not stack and len(cur) == 1
    return cur[0]


def allx(a, k):
    return [v for v in a if type(v) == list and v[0] == k]


def one(a, k, default=[]):
    return next(iter(allx(a, k)), default)


def val(a, k, default=""):
    return one(a, k, [k, default])[1]


def at(a):
    return one(a, "at")[1:]


brd = parse(read(pcb))
pins = {}
refs = {}
coords = {}
ns = {}


def lookup(a):
    if a not in ns:
        ns[a] = a
    if ns[a] != a:
        ns[a] = lookup(ns[a])
    return ns[a]


def join(x, y):
    ns[lookup(y)] = lookup(x)


sh = json.loads((e / "01_MIC_Schematic.json").read_text(encoding="utf-8"))[
    "schematics"
][0]["dataStr"]["shape"]
wires = []


def cv(x):
    return round(float(x) * 1000)


for t in sh:
    fs = t.split("~")
    if t.startswith("LIB~"):
        vs = t.split("#@$")
        rf = next(tok.split("~")[12] for tok in vs if tok.startswith("T~P~"))
        refs[rf] = fs[3].split(chr(96))[1]
        for i in vs:
            if not i.startswith("P~"):
                continue
            z = i.split("~")
            pt = cv(z[4]), cv(z[5])
            pins[rf, z[3]] = pt
            lookup(pt)
    if t.startswith("W~"):
        x, y, h, k = map(cv, fs[1].split())
        wires.append((x, y, h, k))
        join((x, y), (h, k))
    if t.startswith("J~"):
        lookup((cv(fs[1]), cv(fs[2])))
    if t.startswith("N~"):
        join((cv(fs[1]), cv(fs[2])), fs[5])
for xy in list(ns):
    if type(xy) != tuple:
        continue
    x, y = xy
    for l, m, h, k in wires:
        if (
            (x - l) * (k - m) == (h - l) * (y - m)
            and (x - l) * (x - h) <= 0
            and (y - m) * (y - k) <= 0
        ):
            join(xy, (l, m))
groups = collections.defaultdict(set)
for pnt, xy in pins.items():
    groups[lookup(xy)].add(pnt)


def norm(a):
    return {frozenset(b) for b in a if b}


expected = norm(
    [
        [(nd.get("ref"), nd.get("pin")) for nd in n.findall("node")]
        for n in xml.findall(".//nets/net")
    ]
)
actual = norm(groups.values())
assert len(expected) == 139
pcb2 = json.loads((e / "02_MIC_PCB.json").read_text(encoding="utf-8"))["shape"]
sid = {
    v.split("~")[6]: next(
        u.split("~")[12] for u in v.split("#@$") if u.startswith("T~P~")
    )
    for v in sh
    if v.startswith("LIB~")
}
pa = {}
status = {}
for tok in pcb2:
    if not tok.startswith("LIB~"):
        continue
    parts = tok.split("#@$")
    rf = next(u.split("~")[10] for u in parts if u.startswith("TEXT~P~"))
    assert sid[parts[0].split("~")[6]] == rf
    assert parts[0].split("~")[3].split(chr(96))[1] == refs[rf]
    for v in parts:
        if v.startswith("PAD~"):
            vv = v.split("~")
            pa[rf, vv[8]] = (
                vv[7],
                100 + (float(vv[2]) - 4000) * 0.254,
                35 + (float(vv[3]) - 3000) * 0.254,
            )
    status[rf] = 1
assert set(status) == set(refs)
assert len(pa) == 385
for o in allx(brd, "footprint"):
    rf = one(o, "property")[2]
    for pd in allx(o, "pad"):
        n, x, y = pa[rf, pd[1]]
        assert (
            n == one(pd, "net")[2].lstrip("/")
            and math.dist((x, y), [float(at(o)[k]) + float(at(pd)[k]) for k in (0, 1)])
            < 0.00001
        )
print("STD verified", len(status), len(pa))

assert len(pins) == len(pa) == 385 and actual == expected and len(actual) == 139
assert set(pa) == set(pins)
assert (
    norm([{p for p, v in pa.items() if v[0] == n} for n in {v[0] for v in pa.values()}])
    == expected
)
# Compare every routed segment, via and copper polygon between the two CAD files
nk = {v[1]: v[2].lstrip("/") for v in allx(brd, "net")}
tracks = Counter()
vias = Counter()
polys = Counter()


def pt(x, y):
    return round(float(x), 6), round(float(y), 6)


def fromeda(x, y):
    return pt(100 + (float(x) - 4000) * 0.254, 35 + (float(y) - 3000) * 0.254)


def side(w):
    return "1" if val(w, "layer") == "F.Cu" else "2"


def n(t):
    return nk[val(t, "net")]


for q in allx(brd, "segment"):
    tracks[
        (
            n(q),
            side(q),
            round(float(val(q, "width")), 6),
            *pt(*one(q, "start")[1:]),
            *pt(*one(q, "end")[1:]),
        )
    ] += 1
for q in allx(brd, "via"):
    vias[
        (
            n(q),
            *pt(*at(q)),
            round(float(val(q, "size")), 6),
            round(float(val(q, "drill")), 6),
        )
    ] += 1
for q in allx(brd, "gr_poly"):
    polys[n(q), side(q), tuple(pt(*t[1:]) for t in allx(one(q, "pts"), "xy"))] += 1
print(
    "tracks / via / poly", sum(tracks.values()), sum(vias.values()), sum(polys.values())
)
for line in pcb2:
    v = line.split("~")
    if v[0] == "TRACK" and v[2] in ["1", "2"]:
        z = v[4].split()
        tracks[
            v[3],
            v[2],
            round(0.254 * float(v[1]), 6),
            *fromeda(*z[:2]),
            *fromeda(*z[2:]),
        ] -= 1
    if v[0] == "VIA":
        vias[
            (
                v[4],
                *fromeda(*v[1:3]),
                round(0.254 * float(v[3]), 6),
                round(float(v[5]) * 0.508, 6),
            )
        ] -= 1
    if v[0] == "SOLIDREGION":
        z = re.findall(r"[0-9.]+", v[3])
        polys[v[2], v[1], tuple(fromeda(x, y) for x, y in zip(z[::2], z[1::2]))] -= 1
for q in [tracks, vias, polys]:
    mismatch = [v for v in q if q[v]]
    print("Mismatch", len(mismatch), str(mismatch[:1])[:130])
    assert not mismatch
print(
    "Every schematic group, PCB pad XY and net, track, via and copper polygon matched"
)


# Geometric and export verification
from shapely import STRtree
from shapely.geometry import LineString, Polygon, box, Point
from shapely.ops import nearest_points
from shapely.affinity import rotate

raw = json.loads(read(e / "02_MIC_PCB.json"))
c = []
ids = []
drills = []
pads = {}
netmap = {}
records = defaultdict(list)


def add(g, n, l, k):
    assert g.is_valid and g.area > 0, k
    for layer in ["1", "2"] if l == "11" else [l]:
        if layer not in ["1", "2"]:
            continue
        c.append(g)
        ids.append((n, layer, k))


def co(x, y):
    return (float(x) - 4000) * 0.254, (float(y) - 3000) * 0.254


for token in raw["shape"]:
    ref = None
    if token.startswith("LIB~"):
        ref = token.split("#@$")[1].split("~")[10]
    for item in token.split("#@$"):
        v = item.split("~")
        t = v[0]
        if t == "PAD":
            x, y = co(v[2], v[3])
            w, h = float(v[4]) * 0.254, float(v[5]) * 0.254
            di = float(v[9]) * 0.508
            p = ref + "." + v[8]
            assert p not in pads
            pads[p] = (x, y, w, h, di)
            netmap[p] = v[7]
            if v[1] == "RECT":
                g = box(x - w / 2, y - h / 2, x + w / 2, y + h / 2)
            else:
                dx, dy = max(0, (w - h) / 2), max(0, (h - w) / 2)
                g = LineString([(x - dx, y - dy), (x + dx, y + dy)]).buffer(
                    min(w, h) / 2, quad_segs=32
                )
            if di:
                drills.append((x, y, di, (min(w, h) - di) / 2, p))
            add(rotate(g, float(v[11]), origin=(x, y)), v[7], v[6], p)
        if t == "TRACK" and v[2] in ["1", "2"]:
            u = v[4].split()
            g = LineString([co(x, y) for x, y in zip(u[::2], u[1::2])]).buffer(
                float(v[1]) * 0.127, quad_segs=24
            )
            add(g, v[3], v[2], v[5])
        if t == "VIA":
            x, y = co(v[1], v[2])
            di = float(v[5]) * 0.508
            w = float(v[3]) * 0.254
            drills.append((x, y, di, (w - di) / 2, v[6]))
            add(Point(x, y).buffer(w / 2, quad_segs=32), v[4], "11", v[6])
        if t == "SOLIDREGION":
            u = re.findall(r"[0-9.]+", v[3])
            g = Polygon([co(x, y) for x, y in zip(u[::2], u[1::2])])
            add(g, v[2], v[1], v[5])
assert len(pads) == 385
for ref, net in [
    (
        "U1",
        [
            nc,
            "BOOT_U",
            "BOOT_V",
            "BOOT_W",
            "PWM-A-H",
            "PWM-B-H",
            "PWM-C-H",
            "+15",
            "GND",
            "PWMAL",
            "PWMBL",
            "PWMCL",
            "+15",
            "EM_STOP",
            "CIN",
            "GND",
            "TSO",
            "W_SHUNT",
            "V_SHUNT",
            "U_SHUNT",
            "WC",
            "VB",
            "UA",
            "VBUS",
            "NTC",
            "3V3",
        ],
    ),
    (
        "U2",
        [
            "Net-(R13-Pad1)",
            "Net-(U2A-−)",
            "Net-(U2A-+)",
            "AVDD_3V3",
            "Net-(U2B-+)",
            "Net-(U2B-−)",
            "Net-(R22-Pad1)",
            "Net-(R33-Pad1)",
            "Net-(U2C-−)",
            "Net-(U2C-+)",
            "AGND1",
            "Net-(U2D-+)",
            "VBIAS",
            "VBIAS",
        ],
    ),
]:
    assert [netmap[ref + "." + str(i + 1)] for i in range(len(net))] == net
assert list(netmap.values()).count(nc) == 1 and sum(n == nc for n, l, k in ids) == 2
for i in range(1, 27):
    x, y, *_ = pads["U1." + str(i)]
    dx = (
        3.556 * min(i - 1, 4) + max(0, i - 5) * 1.778
        if i <= 17
        else [35.56, 33.02, 30.48, 25.4, 20.32, 15.24, 10.16, 2.54, 0][i - 18]
    )
    assert (
        abs(x - 19.522 - dx) < 0.002
        and abs(y - (32.721 if i <= 17 else 61.721)) < 0.002
    ), (i, x, y)
print(
    "pads",
    len(pads),
    "drills",
    len(drills),
    "holes",
    Counter(round(q[2], 3) for q in drills),
    "min ring",
    min((q[3], q[4]) for q in drills),
)
rows(
    a / "Pads.csv",
    [["Ref", "Net", "X", "Y", "Size X", "Size Y", "Drill"]]
    + [[n, netmap[n], *[round(u, 4) for u in z]] for n, z in sorted(pads.items())],
)
hvn = set("VBUS UA VB WC BOOT_U BOOT_V BOOT_W SW_RET VDD_U3 FB".split()) | {
    "Net-(D1-+)",
    "Net-(D1-Pad2)",
    "Net-(D1-Pad3)",
    "Net-(C1-Pad1)",
    "Net-(J1-L)",
    "Net-(J1-N)",
    "Net-(C18-Pad2)",
    "Net-(C21-Pad2)",
    "Net-(U3-COMP)",
    "Net-(R31-Pad1)",
}
tree = STRtree(c)
lowest = {}
for i, g in enumerate(c):
    n, l, k = ids[i]
    for j in tree.query(
        g, predicate="dwithin", distance=3 if n in hvn or n == nc else 0.25
    ):
        N, L, K = ids[j]
        if n == N or l != L:
            continue
        key = tuple(sorted([n, N])) + (l,)
        dist = g.distance(c[j])
        if key not in lowest or dist < lowest[key][0]:
            lowest[key] = (dist, i, j)
result = []
for distance, i, j in sorted(lowest.values()):
    n, l, k = ids[i]
    N, L, K = ids[j]
    u, v = nearest_points(c[i], c[j])
    result.append(
        [
            "F" if l == "1" else "B",
            n,
            N,
            round(distance, 4),
            k,
            K,
            round(u.x, 3),
            round(u.y, 3),
            round(v.x, 3),
            round(v.y, 3),
        ]
    )
header = [
    "Side",
    "Net 1",
    "Net 2",
    "Gap mm",
    "Object 1",
    "Object 2",
    "X1",
    "Y1",
    "X2",
    "Y2",
]
hv = [v for v in result if {v[1], v[2]} & hvn]
rows(a / "Distances.csv", [header] + result)
rows(a / "HV_screen.csv", [header] + hv)
print("min", result[:1])
print("U1.1", [v for v in result if nc in v][:2])
print("HV", len(hv), hv[:4])
print("VBUS/GND", [v for v in hv if "GND" in v and "VBUS" in v])
print(
    "bootstrap", [v for v in hv if ("GND" in v or "3V3" in v) and "BOOT" in str(v)][:3]
)

holes = Counter()
f = d / "r5dry" / f"{fn}.drl"
diam = {}
for t in read(f).splitlines():
    if t.startswith("T") and "C" in t:
        tool, wd = t.split("C")
        diam[tool] = float(wd)
    elif t.startswith("T"):
        chosen = diam[t]
    elif t.startswith("X"):
        x, y = map(float, t[1:].split("Y"))
        holes[x, -y, chosen] += 1
expected = Counter(
    (round(x + 100, 3), round(y + 35, 3), round(dia, 3)) for x, y, dia, ann, k in drills
)
assert holes == expected, (list((holes - expected))[:4], list((expected - holes))[:4])
assert len(holes) == 243 and holes[(119.522, 67.721, 0.9)] == 1
print("Excellon readback OK", sum(holes.values()))
log = read(d / "r5dry/test.ipc").splitlines()
ipc = Counter(
    (v[20:26].strip(), v[27:31].strip())
    for v in log
    if v[:3] in ["317", "327", "367"] and v[20:26].strip() != "VIA"
)
print(len(ipc), list(ipc)[:3])
assert ipc == Counter(tuple(k.split(".")) for k in pads)
rows(
    a / "Drill_readback.csv",
    [["Tool mm", "Count"]] + sorted(Counter(x[2] for x in holes).items()),
)
print("IPC 356 terminals verified", len(ipc))


def gap(x, y):
    return min(row[3] for row in result if {row[1], row[2]} == {x, y})


# Nominal routing regressions only, not insulation limits.
assert gap("SW_RET", "GND") >= 1.447
assert gap("SW_RET", "+15") >= 1.168
assert gap("VBUS", "GND") >= 1.761
assert {netmap[s] for s in ("D1.4", "CN7.20", "CN7.22")} == {"GND"}, (
    "Review hot ground documentation"
)
assert netmap["CN10.14"] == "BRK_PA11" and netmap["CN10.16"] == "BRK_PB12"
assert netmap["CN10.13"].startswith("unconnected-")
assert all(netmap[x] == "VBIAS" for x in ("C36.1", "U2.13", "U2.14"))
assert len(vias) == 106
assert len(polys) == 409
assert len(tracks) == 6253
assert all(netmap["U1." + str(i)] == n for i, n in [(14, "EM_STOP"), (15, "CIN")])
print("R05 digital checks passed. Not a qualification for production or mains.")
tmp.cleanup()
