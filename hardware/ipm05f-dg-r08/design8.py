"""Generate a fresh offline R08 review from R07. Requires sibling ipm05f-dg-r07."""

from pathlib import Path
import csv, re, shutil, uuid

root = Path(__file__).resolve().parent
src = root.parent / "ipm05f-dg-r07"
prev = src / "KiCad_R07"
cad = root / "KiCad_R08"
stem = "IPM05F-DG"
if not __debug__ or cad.exists():
    raise SystemExit("Use a fresh destination with assertions enabled")


def get(p):
    return p.read_text(encoding="utf-8-sig")


def put(p, s):
    p.write_text(s.rstrip() + "\n", encoding="utf-8", newline="\n")


def id8(s):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "mic/r08/" + str(s)))


# Coordinates in mm relative to the unchanged R07 top edge and controller datum.
# X,Y, pitch, first pad displacement, maximum envelope, pad & hole, net numbers.
parts = {
    "C1": (
        "CP-11-13X5_C1",
        "X2_KYET_P10_C1",
        "330n X2",
        "330n X2 310V",
        "PX334K2C1004",
        61.32,
        102.9,
        0,
        5,
        8.5,
        13.5,
        2.4,
        1.25,
        1,
        2,
    ),
    "RV1": (
        "ZNR-07D_RV1",
        "MOV_YINT_P5_RV1",
        "7D431",
        "7D431K",
        "YINT 7D431K",
        68.7,
        90.75,
        2.5,
        0,
        9,
        5.7,
        2.45,
        1.8,
        2,
        1,
    ),
    "F1": (
        "F-TSP-5-8.5_4_F1",
        "FUSE_HOLLY_P508_F1",
        "T3.15A 250V",
        "T3.15A 300V",
        "5ET-032H1",
        67.84,
        113.6,
        2.54,
        0,
        8.5,
        4,
        2,
        1,
        120,
        1,
    ),
}
names = {1: "/L_FUSED", 2: "/AC_N", 120: "Net-(J1-L)"}
ignore = {p[0] for p in parts.values()}
shutil.copytree(
    prev,
    cad,
    ignore=lambda folder, files: [
        f
        for f in files
        if Path(f).stem in ignore or f.endswith((".kicad_prl", ".lck", ".bak"))
    ],
)
pcb = get(prev / (stem + ".kicad_pcb")).replace("R07", "R08")
sch = (
    get(prev / (stem + ".kicad_sch"))
    .replace('(rev "07")', '(rev "08")')
    .replace("РЕДАКЦИЯ  07", "РЕДАКЦИЯ  08")
)
for n, name in names.items():
    assert f'(net {n} "{name}")' in pcb


def rect(w, h, layer):
    return f'(fp_rect (start {-w / 2} {-h / 2})(end {w / 2} {h / 2})(stroke(width 0.1)(type default))(fill none)(layer "{layer}"))\n'


def wrl(ref, pat, w, h, dx, dy):
    s = "#VRML V2.0 utf8\n"

    def shape(x, y, z, c, angle, g):
        return f"Transform {{ translation {x:g} {y:g} {z:g} rotation 1 0 0 {angle} children [ Shape {{ appearance Appearance {{ material Material {{ diffuseColor {c} }} }} geometry {g} }} ] }}\n"

    if ref == "RV1":
        s += shape(0, 0, 7.5, "0.08 0.32 0.65", 0, "Cylinder { radius 4.5 height 5.7 }")
    else:
        z, col = (14.5, "0.95 0.67 0.08") if ref == "C1" else (7.2, "0.13 0.18 0.24")
        s += shape(0, 0, z / 2 + 0.1, col, 0, f"Box {{ size {w} {h} {z} }}")
    for sign in (-1, 1):
        s += shape(
            sign * dx,
            -sign * dy,
            0.4,
            "0.7 0.72 0.74",
            1.570796,
            "Cylinder { radius 0.3 height 8 }",
        )
    put(cad / "models" / (pat + ".wrl"), s)


for ref, (
    old,
    pat,
    oldv,
    v,
    mpn,
    x,
    y,
    dx,
    dy,
    w,
    h,
    land,
    hole,
    n1,
    n2,
) in parts.items():
    orig = re.search(
        r'\t\(footprint "MIC_R02:' + re.escape(old) + r'".*?\n\t\)\n', pcb, re.S
    )[0]
    assert old in sch and oldv in sch and oldv in orig
    sch = sch.replace("MIC_R02:" + old + '"', "MIC_R02:" + pat + '"').replace(
        '"' + oldv + '"', '"' + v + '"'
    )
    path = re.search(r'\(path "[^"]+"\)', orig)[0]
    base = '(layer "F.Cu")\n'
    fields = f'(property "Reference" "{ref}" (at 0 0 0)(layer "F.Fab")(effects(font(size 0.8 0.8)(thickness 0.12))))\n(property "Value" "{v}" (at 0 1.4 0)(layer "F.Fab")(hide yes)(effects(font(size 0.7 0.7)(thickness 0.1))))\n'
    geom = (
        "(attr through_hole)\n"
        + rect(w, h, "F.Fab")
        + rect(w + 0.6, h + 0.6, "F.CrtYd")
    )
    model = (
        f'(model "$'
        + "{KIPRJMOD}/models/"
        + pat
        + '.wrl" (offset(xyz 0 0 0))(scale(xyz 0.3937007874 0.3937007874 0.3937007874))(rotate(xyz 0 0 0)))'
    )
    boardpads = libpads = ""
    for num, sign, n in [(1, 1, n1), (2, -1, n2)]:
        pad = f'(pad "{num}" thru_hole circle (at {dx * sign} {dy * sign})(size {land} {land})(drill {hole})(layers "*.Cu" "*.Mask")'
        libpads += pad + ")\n"
        boardpads += pad + f'(net {n} "{names[n]}")(uuid "{id8(ref + str(num))}"))\n'
    put(
        cad / "MIC_R02.pretty" / (pat + ".kicad_mod"),
        f'(footprint "{pat}" (version 20241229)(generator "pcbnew")'
        + base
        + fields.replace('"' + ref + '"', '"REF**"')
        + geom
        + libpads
        + model
        + ")",
    )
    inst = (
        f'\t(footprint "MIC_R02:{pat}" '
        + base
        + f'(uuid "{id8(ref)}")(at {x + 100:g} {y + 35:g})\n'
        + fields
        + path
        + geom
        + boardpads
        + model
        + "\n\t)\n"
    )
    pcb = pcb.replace(orig, inst)
    wrl(ref, pat, w, h, dx, dy)


# Only original input conductors are replaced. Keep R07 X2 discharge branches.
def drop(m):
    return "" if re.search(r"\(net (1|2|120)\)", m[0]) else m[0]


pcb, n = re.subn(r"\t\(segment\n.*?\n\t\)\n", drop, pcb, flags=re.S)
assert n > 10
extra = ""


def trace(net, side, width, *points):
    global extra
    for p, q in zip(points, points[1:]):
        x, y = p
        u, v = q
        extra += f'(segment (start {x + 100:g} {y + 35:g})(end {u + 100:g} {v + 35:g})(width {width})(layer "{side}.Cu")(net {net})(uuid "{id8((net, p, q))}"))\n'


trace(120, "B", 3.048, (70.726, 106.179), (70.726, 112.01))
trace(120, "B", 2.54, (70.726, 112.01), (70.726, 113.254), (70.38, 113.6))
trace(
    1,
    "B",
    2.54,
    (65.3, 113.6),
    (65.3, 111.88),
    (61.32, 107.9),
    (52.82, 107.9),
    (51.684, 109.036),
)
trace(
    1,
    "F",
    2.54,
    (65.3, 113.6),
    (65.3, 101.45),
    (66.60, 95.4),
    (66.60, 94.0),
    (66.2, 93.60),
    (66.2, 90.75),
)
trace(2, "B", 2.54, (71.2, 90.75), (71.2, 100.625), (70.726, 101.099))
trace(
    2,
    "B",
    2.54,
    (70.726, 101.099),
    (67.527, 97.9),
    (61.32, 97.9),
    (54.82, 97.9),
    (51.684, 101.036),
)
for ref, x, y in [("RV1", 68.7, 85.95), ("C1", 61.32, 111.6), ("F1", 72, 110.9)]:
    extra += f'(gr_text "{ref}" (at {x + 100:g} {y + 35:g} 0)(layer "F.SilkS")(effects(font(size .8 .8)(thickness .14))))\n'
put(cad / (stem + ".kicad_pcb"), pcb.rstrip()[:-1] + extra + ")")
put(cad / (stem + ".kicad_sch"), sch)
with (src / "BOM_R07_review.csv").open(encoding="utf-8-sig") as f:
    rows = list(csv.reader(f, delimiter=";"))
rows[0][1] = "R08"
for row in rows[1:]:
    if row[0] in parts:
        old, pat, oldv, v, mpn, x, y, dx, dy, w, h, land, hole, n1, n2 = parts[row[0]]
        row[1] = v
        row[4] = f"{pat}, {w} × {h} mm"
        row[5] = {
            "C1": "X2, шаг 10 мм. Проверить сертификат, выводы и импульсный режим.",
            "RV1": "Проверить исполнение выводов, термозащиту и остаточное напряжение.",
            "F1": "Уточнить отключающую способность и I²t при фактическом токе КЗ.",
        }[row[0]]
        row[-1] = mpn
with (root / "BOM_R08_review.csv").open("w", encoding="utf-8-sig", newline="") as f:
    csv.writer(f, delimiter=";", lineterminator="\n").writerows(rows)
