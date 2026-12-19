"""Build IPM05F-DG R07 in a fresh directory from R06 parents, without manufacturing files."""

from pathlib import Path
import csv, shutil, re, uuid

root = Path(__file__).resolve().parent
src = root.parent / "ipm05f-dg-r06"
prev = src / "KiCad_R06"
folder = root / "KiCad_R07"
lib = folder / "MIC_R02.pretty"
stem = "IPM05F-DG"


def read(f):
    return f.read_text(encoding="utf-8-sig")


def write(f, v):
    if f.suffix == ".kicad_pcb":
        v = "\n".join(line.rstrip() for line in v.splitlines())
    f.write_text(v.rstrip() + "\n", encoding="utf-8", newline="\n")


def key(x):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "mic/r07/" + str(x)))


def tuples(x):
    return " ".join("%g" % round(float(v), 5) for v in x)


def xy(x, y):
    return f"{x + 100:.5f} {y + 100:.5f}"


if (folder / (stem + ".kicad_pcb")).exists():
    raise SystemExit("Build in a clean working copy to preserve manual edits")
folder.mkdir(exist_ok=True)
lib.mkdir(exist_ok=True)
for path in prev.rglob("*"):
    if (
        path.is_file()
        and path.suffix not in (".kicad_pcb", ".kicad_sch", ".kicad_prl", ".csv")
        and not path.stem.endswith(("_R1", "_C2"))
    ):
        f = folder / path.relative_to(prev)
        f.parent.mkdir(exist_ok=True)
        shutil.copyfile(path, f)
pcb = read(prev / (stem + ".kicad_pcb")).replace(
    "MIC     /     R06", "MIC     /     R07"
)
sch = (
    read(prev / (stem + ".kicad_sch"))
    .replace('(rev "06")', '(rev "07")')
    .replace("РЕДАКЦИЯ  06", "РЕДАКЦИЯ  07")
)
SCroot = re.search(r"\(uuid ([-\w]+)\)", sch)[1]


def edit_ref(s, ref, n, v):
    pat = r'(\(property "Reference" "' + ref + r'".{0,450}?\(property "Value" ")[^"]+"'
    s, num = re.subn(pat, lambda m: m[1] + v + '"', s, flags=re.S)
    assert num == 1
    return re.sub(r'MIC_R02:[^"]+_' + ref + '"', "MIC_R02:" + n + '"', s)


parts = {
    "C2": ("EKVA_VS_35_10_C2", "680u 450V", "EKVA451VSN681MA45S"),
    "R1": ("S364_P7.5_R1", "10R S364", "B57364S0100M000"),
}
for ref, (pattern, val, mpn) in parts.items():
    sch = edit_ref(sch, ref, pattern, val)


def outline(net, at, angle=0):
    return f'(label "{net}" (at {tuples(at)} {angle}) (effects (font (size 1.2 1.2)) (justify {"right" if angle else "left"} bottom)) (uuid {key((net, at))}))\n'


sch = re.sub(
    r"^\(text .*?\(at 16.51 (378.46|386.08|393.7|401.32) 0\).*$", "", sch, flags=re.M
)
sch = re.sub(
    r"^\(text .*?\(at 213.36 (378.46|386.08|393.7|401.32) 0\).*$", "", sch, flags=re.M
)
extra = outline("L_FUSED", (80.01, 60.96)) + outline("AC_N", (80.01, 81.28))
for x, msg in [
    (16.51, "11    Разряд C2    /    две ветви по 108 кОм"),
    (213.36, "12    Разряд X2    /    две ветви по 990 кОм"),
]:
    extra += f'(text "{msg}" (at {x} 378.46 0) (effects (font (size 1.8 1.8) (bold yes)) (justify left)) (uuid {key(msg)}))\n'
template = next(l for l in sch.splitlines() if '"Reference" "R31"' in l)
chosen = {}
chains = [
    ("GND", "VBUS", 64, 6),
    ("GND", "VBUS", 70, 6),
    ("L_FUSED", "AC_N", 76, 3),
    ("L_FUSED", "AC_N", 79, 3),
]
for line, (start, end, first, count) in enumerate(chains):
    dc = line < 2
    sx = 44.45 if dc else 247.65
    sy = 388.62 + 12.7 * (line % 2)
    extra += outline(start, (sx - 5.08, sy), 180) + outline(
        end, (sx + 25.4 * (count - 1) + 5.08, sy)
    )
    for idx in range(count):
        ref = "R" + str(first + idx)
        v, pattern, mpn = (
            ("18k 1.5W", "R_2512", "CRCW251218K0FKEGHP")
            if dc
            else ("330k HV", "R_0805_HV", "TNPV0805330KBEEA")
        )
        parts[ref] = pattern, v, mpn
        name = lambda j: f"DIS{line + 1}_{j}"
        n2 = start if idx == 0 else name(idx)
        n1 = end if idx == count - 1 else name(idx + 1)
        chosen[ref] = (
            (6 + idx * 12 if dc else 54 + idx * 8),
            (74 + 11 * line if dc else 55 + 6 * (line - 2)),
            n1,
            n2,
        )
        x = sx + 25.4 * idx
        text = (
            template.replace("R31", ref)
            .replace("470k 0.1% HV", v)
            .replace("0805_" + ref, pattern)
        )
        text = (
            text.replace("45.72 236.22", tuples([x, sy]))
            .replace("45.72 229.87", tuples([x, sy - 3.4]))
            .replace("45.72 232.664", tuples([x, sy + 3.4]))
        )
        text = re.sub(
            r"\(uuid ([-\w]+)\)", lambda m: "(uuid " + key(m[1] + ref) + ")", text
        )
        extra += text + "\n"
        if idx != count - 1:
            extra += f"(wire (pts (xy {tuples([x + 5.08, sy])}) (xy {tuples([x + 20.32, sy])})) (stroke (width 0) (type default)) (uuid {key(ref + 'wire')}))\n"
            extra += outline(n1, (x + 5.08, sy))
sch = sch.replace("(embedded_fonts no))", extra + "(embedded_fonts no))")
write(folder / (stem + ".kicad_sch"), sch)
pcb = pcb.replace('"Net-(C1-Pad1)"', '"/L_FUSED"').replace('"Net-(J1-N)"', '"/AC_N"')
nets = {n: int(i) for i, n in re.findall(r'\(net (\d+) "([^"]+)"\)', pcb)}


def nn(name):
    return name if name.startswith("Net-") else "/" + name


netlines = ""
for a1, a2, b1, b2 in chosen.values():
    for n in (nn(b1), nn(b2)):
        if n not in nets:
            j = max(nets.values()) + 1
            nets[n] = j
            netlines += f'(net {j} "{n}")\n'
pcb = pcb.replace("\t(footprint ", netlines + "\t(footprint ", 1)


def pad(num, px, py, w, h, dr, n):
    layers = (
        '(layers "*.Cu" "*.Mask") (remove_unused_layers no)'
        if dr
        else '(layers "F.Cu" "F.Paste" "F.Mask")'
    )
    shape = ("thru_hole " + ("rect" if num == 1 else "circle")) if dr else "smd rect"
    hole = f"(drill {dr})" if dr else ""
    return f'(pad "{num}" {shape} (at {px} {py}) (size {w} {h}) {hole}{layers}(net {nets[nn(n)]} "{nn(n)}"))\n'


def footprint(ref, x, y, p, geom):
    pat, v, mpn = parts[ref]
    uid = next(
        re.findall(r"\(uuid ([-\w]+)\)", l)[-1]
        for l in sch.splitlines()
        if '"Reference" "' + ref + '"' in l
    )
    attr = "through_hole" if ref in ["C2", "R1"] else "smd"
    fields = f'(property "Reference" "{ref}" (at 0 0 0) (layer "F.Fab") (effects (font (size 0.7 0.7)(thickness 0.1)))) (property "Value" "{v}" (at 0 0 0)(layer "F.Fab")(hide yes)(effects(font(size 0.7 0.7)(thickness 0.1))))'
    model = (
        '(model "${KIPRJMOD}/models/'
        + pat
        + '.wrl" (offset(xyz 0 0 0))(scale(xyz 0.3937007874 0.3937007874 0.3937007874))(rotate(xyz 0 0 0)))'
    )
    local = re.sub(r'\(net \d+ "[^"]+"\)', "", p)
    write(
        lib / (pat + ".kicad_mod"),
        f'(footprint "{pat}" (version 20241229) (generator "pcbnew") (layer "F.Cu") {fields.replace(chr(34) + ref + chr(34), chr(34) + "REF**" + chr(34))} (attr {attr}) {geom}{local}{model})',
    )
    return f'(footprint "MIC_R02:{pat}" (layer "F.Cu") (uuid "{key("foot" + ref)}")(at {xy(x, y)}){fields} (path "/{SCroot}/{uid}")(attr {attr}){geom}{p}{model})\n'


def rect(w, h, layer="F.Fab"):
    return f'(fp_rect(start {-w / 2} {-h / 2})(end {w / 2} {h / 2})(stroke(width 0.12)(type default))(fill no)(layer "{layer}"))'


def circ(rad, layer):
    return f'(fp_circle(center 0 0)(end {rad} 0)(stroke(width 0.15)(type default))(fill no)(layer "{layer}"))'


newfp = footprint(
    "C2",
    14.6815,
    22.0015,
    pad(1, 3.5355, 3.5355, 4, 4, 2, "VBUS") + pad(2, -3.5355, -3.5355, 4, 4, 2, "GND"),
    circ(18, "F.Fab") + circ(18.5, "F.CrtYd"),
)
newfp += footprint(
    "R1",
    27.379,
    56,
    pad(1, -3.75, 0, 4, 4, 2, "VBUS") + pad(2, 3.75, 0, 4, 4, 2, "Net-(D1-+)"),
    rect(21, 7) + rect(22, 8, "F.CrtYd"),
)
for ref, (x, y, n1, n2) in chosen.items():
    big = int(ref[1:]) < 76
    off, w, h = (3.125, 1.25, 3.35) if big else (0.9, 1.143, 1.016)
    newfp += footprint(
        ref,
        x,
        y,
        pad(1, off, 0, w, h, 0, n1) + pad(2, -off, 0, w, h, 0, n2),
        rect(6.4, 3.2) if big else rect(2, 1.25),
    )
pcb, num = re.subn(
    r'\t\(footprint "MIC_R02:(?:E10-38_C2|NTC-10D11_R1)".*?\n\t\)\n',
    "",
    pcb,
    flags=re.S,
)
assert num == 2
# Shift J1 2.4 mm away from RV1 and move just the matching B.Cu endpoints.
for y in ("138.639", "136.099", "141.179"):
    old = "168.326 " + y + ")"
    assert pcb.count(old) == 1
    pcb = pcb.replace(old, "170.726 " + y + ")")
# L and N are five vector strokes, legacy silk independent of the footprint.
pcb, nstroke = re.subn(
    r'^\(gr_line \(start 172\.(?:1125|8875) (?:140\.4050|141\.9550|136\.8750|135\.3250).*?"F.SilkS".*?$',
    lambda m: m[0].replace("172.1125", "174.5125").replace("172.8875", "175.2875"),
    pcb,
    flags=re.M,
)
assert nstroke == 5


def edge(m):
    s = m[0]
    if "Edge.Cuts" not in s:
        return s
    if "149.417" in s or "146.417" in s:
        return ""
    return s


pcb = re.sub(r"\(gr_(?:line|arc).*?\n\t\)", edge, pcb, flags=re.S)
path = [
    (100, 38),
    (100, 94),
    (93, 101),
    (93, 187),
    (96, 190),
    (173.72, 190),
    (176.72, 187),
    (176.72, 129),
    (174.32, 126.6),
    (174.32, 38),
]
for a, b in zip(path, path[1:]):
    newfp += f'(gr_line(start {tuples(a)})(end {tuples(b)})(stroke(width 0.1)(type default))(layer "Edge.Cuts"))\n'


def trace(n, layer, width, *points):
    global newfp
    for u, v in zip(points, points[1:]):
        newfp += f'(segment(start {xy(*u)})(end {xy(*v)})(width {width})(layer "{layer}.Cu")(net {nets[nn(n)]}))\n'


def via(n, x, y):
    global newfp
    newfp += f'(via(at {xy(x, y)})(size 1.1)(drill 0.5)(layers "F.Cu" "B.Cu")(net {nets[nn(n)]}))\n'


# Preserve return widths and lift clearance at the positive C2 pad.
for old, new in [
    ("113.691 121.011", "112.191 119.511"),
    ("119.025 121.011", "119.025 119.511"),
]:
    assert pcb.count(old + ")") == 2
    pcb = pcb.replace(old + ")", new + ")")


def elbow(m):
    x, y = map(float, m.group(2, 3))
    if 111.14 <= x <= 116.121 and 126.1 <= y <= 131.076:
        return f"({m[1]} {x} {y + 1.6:.5f})"
    return m[0]


def shift_return(m):
    if (
        '(layer "B.Cu")' not in m[0]
        or "(width 2.54)" not in m[0]
        or f"(net {nets['/GND']})" not in m[0]
    ):
        return m[0]
    return re.sub(r"\((start|end) ([\d.]+) ([\d.]+)\)", elbow, m[0])


pcb = re.sub(r"\t\(segment\n.*?\n\t\)", shift_return, pcb, flags=re.S)
assert pcb.count("116.121 132.67600)") == 2
knee = "(start 116.121 132.67600)\n\t\t(end 136.57 131.076)"
assert pcb.count(knee) == 1
pcb = pcb.replace(knee, knee.replace("116.121 132.67600", "125 131.076"))
trace("GND", "B", 2.54, (16.121, 32.676), (23.4, 32.676), (25, 31.076))
trace("VBUS", "F", 2.54, (23.629, 43.579), (23.629, 56))
trace("Net-(D1-+)", "B", 2.54, (30.817, 46.284), (31.129, 46.596), (31.129, 56))
trace("GND", "B", 0.65, (11.146, 18.466), (2, 18.466), (-2, 22.466), (-2, 74))
via("GND", -2, 74)
trace("GND", "F", 0.65, (-2, 74), (2.875, 74))
trace("GND", "F", 0.65, (-2, 74), (-2, 85), (2.875, 85))
trace(
    "VBUS",
    "B",
    0.65,
    (23.629, 56),
    (23.629, 60),
    (29.629, 66),
    (67, 66),
    (72, 71),
    (72, 74),
)
via("VBUS", 72, 74)
trace("VBUS", "F", 0.65, (72, 74), (69.125, 74))
trace("VBUS", "F", 0.65, (72, 74), (72, 85), (69.125, 85))
trace("L_FUSED", "F", 0.6, (51.684, 44.036), (51.684, 55), (53.1, 55))
trace("L_FUSED", "F", 0.6, (51.684, 55), (51.684, 61), (53.1, 61))
trace("AC_N", "B", 0.6, (70.726, 36.099), (75.25, 36.099), (75.25, 55))
via("AC_N", 75.25, 55)
trace("AC_N", "F", 0.6, (75.25, 55), (70.9, 55))
trace("AC_N", "F", 0.6, (75.25, 55), (75.25, 61), (70.9, 61))
for ref, (x, y, n1, n2) in chosen.items():
    off = 3.125 if y > 65 else 0.9
    if "DIS" in n1:
        trace(n1, "F", 0.55, (x + off, y), (x + (12 if y > 65 else 8) - off, y))


def silk(x, y, t, size=1):
    global newfp
    newfp += f'(gr_text "{t}" (at {xy(x, y)} 0)(layer "F.SilkS")(effects(font(size {size} {size})(thickness 0.15))))\n'


for ref, (x, y, _, _) in chosen.items():
    silk(x, y - 3, ref, 0.8)
silk(28, 50, "R1   NTC / HOT")
silk(20, 30, "C2   +")
silk(10, 14, "-")
silk(30, 89, "R07     |     HIGH VOLTAGE     |     ENGINEERING ONLY", 0.85)
write(folder / (stem + ".kicad_pcb"), pcb.rstrip()[:-1] + newfp + ")")


# Approximate body/lead envelopes with explicit pin-one witness.
def vrml(pattern, shapes):
    s = "#VRML V2.0 utf8\n# nominal envelope, mm. Not a mechanical drawing.\n"
    for xyz, rgb, angle, geo in shapes:
        s += f"Transform {{ translation {tuples(xyz)} rotation 1 0 0 {angle} children [ Shape {{ appearance Appearance {{ material Material {{ diffuseColor {rgb} }} }} geometry {geo} }} ] }}\n"
    write(folder / "models" / (pattern + ".wrl"), s)


silver = "0.76 0.77 0.78"
vrml(
    parts["C2"][0],
    [
        (
            (0, 0, 22.8),
            "0.19 0.21 0.25",
            1.570796,
            "Cylinder { radius 17.5 height 45 }",
        ),
        ((0, 0, 45.32), silver, 1.570796, "Cylinder { radius 15 height 0.05 }"),
        ((-9.5, 9.5, 45.36), "0.14 0.14 0.14", 0, "Box { size 3 1 0.05 }"),
    ]
    + [
        (
            (i * 3.5355, -i * 3.5355, -1.7),
            silver,
            1.570796,
            "Cylinder { radius 0.7 height 4 }",
        )
        for i in [-1, 1]
    ],
)
vrml(
    parts["R1"][0],
    [((0, 0, 17.5), "0.16 0.19 0.21", 0, "Cylinder { radius 10.5 height 7 }")]
    + [
        ((i * 3.75, 0, 3.3), silver, 1.570796, "Cylinder { radius 0.5 height 12 }")
        for i in [-1, 1]
    ],
)
for ref, w, h, z in [("R64", 6.3, 3.15, 0.6), ("R76", 2, 1.25, 0.45)]:
    vrml(
        parts[ref][0],
        [((0, 0, z / 2), "0.14 0.17 0.19", 0, "Box { size " + tuples([w, h, z]) + " }")]
        + [
            (
                (i * w * 0.43, 0, z * 0.5),
                silver,
                0,
                "Box { size " + tuples([w * 0.15, h + 0.05, z + 0.05]) + " }",
            )
            for i in [-1, 1]
        ],
    )
rows = list(csv.reader(read(src / "BOM_R06_review.csv").splitlines(), delimiter=";"))
rows[0][1] = "R07"
rows[0][3] = "Архив, не для заказа"
rows[0].append("Артикул для проверки")
for q in rows[1:]:
    ref = q[0]
    q.append("")
    if ref in parts:
        q[1] = parts[ref][1]
        q[-1] = parts[ref][2]
        if ref == "R1":
            q[4:6] = [
                "S364, 21 × 7 × 28 мм",
                "Шаг 7,50 мм. Нужна проверка повторного включения и нагрева.",
            ]
        if ref == "C2":
            q[4:6] = [
                "VS, 35 × 45 мм",
                "Шаг 10,00 мм, готовые отверстия 2,00 мм. Вентиль сверху. Проверить ток пульсаций.",
            ]
    if ref in ("R31", "R34"):
        q[-1] = "TNPV0805470KBEEA"
    if ref == "R46":
        q[5] = "Масштаб BUS изменён. Только с адаптером ISO06."
    if ref == "C12":
        q[-1] = "C4532X7R2J104K230KA"
    if ref in ("F1", "C1", "RV1", "L1", "L5", "D1", "C28", "J1", "J2"):
        q[6] = "HOLD"
for ref in chosen:
    pat, v, mpn = parts[ref]
    rows.append(
        [
            ref,
            v,
            "Разряд C2" if int(ref[1:]) < 76 else "Разряд X2",
            "—",
            pat,
            "Проверить тепловой режим и импульсный допуск",
            "Проверить",
            mpn,
        ]
    )
with (root / "BOM_R07_review.csv").open("w", encoding="utf-8-sig", newline="") as f:
    csv.writer(f, delimiter=";", lineterminator="\n").writerows(rows)
