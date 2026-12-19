"""Generate R10 only beside an intact R09. No changes to copper or netlist."""

from pathlib import Path
import csv, re, shutil

root = Path(__file__).resolve().parent
src = root.with_name("ipm05f-dg-r09")
cad = root / "KiCad_R10"
bom = root / "BOM_R10_review.csv"
if cad.exists() or bom.exists():
    raise FileExistsError("Output already present")
shutil.copytree(src / "KiCad_R09", cad)


def put(p, t):
    p.write_text(t, encoding="utf8", newline="\n")


def adjust(t, ref):
    # Local board coordinates, connector axis with respect to the pin row.
    n = 2 if ref == "J1" else 3
    assert t.count("(drill 1.4)") == n
    t = t.replace("(drill 1.4)", "(drill 1.5)")
    x, y, X, Y = (-2.1, -6.08, 9.9, 6.08) if n == 2 else (-8.62, -3.8, 8.62, 4.8)
    lines = iter([(x, y, X, y), (X, y, X, Y), (X, Y, x, Y), (x, Y, x, y)])

    def line(m):
        u, v, w, h = next(lines)
        return f"(start {u} {v})" + m[1] + f"(end {w} {h})"

    s, k = re.subn(r"\(start [^()]+\)(\s*)\(end [^()]+\)", line, t)
    assert k == 4
    return s


def envelope(n):
    out = [
        "#VRML V2.0 utf8",
        "# Nominal DEGSON envelope in mm. Not a manufacturing model.",
    ]

    def shape(x, y, z, w, d, h, colour="0.08 0.39 0.27"):
        out.append(
            f"Transform {{ translation {x} {-y} {z} children [ Shape {{ appearance Appearance {{ material Material {{ diffuseColor {colour} }} }} geometry Box {{ size {w} {d} {h} }} }} ] }}"
        )

    metal = "0.68 0.72 0.74"
    if n == 2:
        shape(-0.1, 0, 4.3, 4, 12.16, 8.6)
        for y in [-5.68, 5.68]:
            shape(5.9, y, 4.3, 8, 0.8, 8.6)
        for z in [0.45, 7.15]:
            shape(5.9, 0, z, 8, 10.56, 0.9)
        for y in [-2.54, 2.54]:
            shape(0, y, -1.55, 1, 1, 3.1, metal)
            shape(5.4, y, 3.8, 7, 1, 1, metal)
    else:
        shape(0, 0.5, 2, 17.24, 8.6, 4)
        for x in [-8.17, 8.17]:
            shape(x, 0.5, 8, 0.9, 8.6, 8)
        for y in [-3.35, 4.35]:
            shape(0, y, 8, 15.44, 0.9, 8)
        for x in [-5.08, 0, 5.08]:
            shape(x, 0, 3.45, 1, 1, 14.9, metal)
    return "\n".join(out) + "\n"


board = cad / "IPM05F-DG.kicad_pcb"
pcb = board.read_text("utf8").replace("R09", "R10")
for n, ref in [(2, "J1"), (3, "J2")]:
    name = f"POW-5.08-{n}W_{ref}"
    start = pcb.index('(footprint "MIC_R02:' + name + '"')
    end = pcb.index('(model "', start)
    pcb = pcb[:start] + adjust(pcb[start:end], ref) + pcb[end:]
    mod = cad / "MIC_R02.pretty" / (name + ".kicad_mod")
    put(mod, adjust(mod.read_text("utf8"), ref))
    put(cad / "models" / (name + ".wrl"), envelope(n))
put(board, pcb)
sch = cad / "IPM05F-DG.kicad_sch"
put(
    sch,
    sch.read_text("utf8")
    .replace('(rev "09")', '(rev "10")')
    .replace("РЕДАКЦИЯ  09", "РЕДАКЦИЯ  10"),
)
with (src / "BOM_R09_review.csv").open(encoding="utf-8-sig") as file:
    rows = list(csv.reader(file, delimiter=";"))
rows[0][1] = "R10"
for row in rows:
    if row[0] == "J1":
        row[4:] = [
            "Угловой, шаг 5,08 мм",
            "Вилка 2EDGK-5.08-02P 10010001162. Выход к правой кромке. Проверить посадку и ввод.",
            "HOLD",
            "DEGSON 2EDGRC-5.08-02P 10030001535",
        ]
    if row[0] == "J2":
        row[4:] = [
            "Вертикальный, шаг 5,08 мм",
            "Вилка 2EDGK-5.08-03P 10010001164. Защёлка в сторону +Y. Проверить ШИМ и изоляцию.",
            "HOLD",
            "DEGSON 2EDGVC-5.08-03P 10030002437",
        ]
with bom.open("x", encoding="utf-8-sig", newline="") as file:
    csv.writer(file, delimiter=";", lineterminator="\n").writerows(rows)
