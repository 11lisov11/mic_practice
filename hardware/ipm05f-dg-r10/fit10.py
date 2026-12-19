"""Envelope study only. No fastening or enclosure geometry for manufacture."""

from pathlib import Path
import math, json, csv
import numpy as np
import trimesh as tr

base = Path(__file__).resolve().parent
r05 = base / "Reference"
boxes = json.loads((r05 / "bounds.json").read_text())
scene = tr.Scene()


def draw(mesh, name, color):
    mesh.visual.face_colors = tr.visual.color.hex_to_rgba(color)
    mesh.apply_scale(0.001)
    mesh.apply_transform(tr.transformations.rotation_matrix(-math.pi / 2, [1, 0, 0]))
    scene.add_geometry(mesh, node_name=name, geom_name=name)


def add(a, name, color):
    a = np.array(a)
    draw(
        tr.creation.box(
            a[3:] - a[:3],
            transform=tr.transformations.translation_matrix((a[3:] + a[:3]) / 2),
        ),
        name,
        color,
    )


def sep(a, b):
    return math.sqrt(
        sum(max(0, a[i] - b[i + 3], b[i] - a[i + 3]) ** 2 for i in range(3))
    )


def move(a):
    return list(np.array(a) + np.array([2.62, 22, 10.47] * 2))


def box(cx, cy, w, h, z, Z):
    return [cx - w / 2, cy - h / 2, z, cx + w / 2, cy + h / 2, Z]


add([0, 0, -1.6, 180, 86, 0], "ISO06 envelope", "#125753")
for j, (y, h) in enumerate(
    [(8, 10.3), (21, 10.3), (34, 10.3)] + [(44 + 9 * k, 5.9) for k in range(5)]
):
    add(box(90, y, 11.4, h, 0.1, 2.8), "ISO U" + str(j + 1), "#293745")
for i, x in enumerate([9.27, 70.23, 109.77, 170.73]):
    add(box(x, 47.86, 5.08, 48.26, 0.01, 8.0), "Interface " + str(i), "#232b33")
# Keep-out only. The exact height and overhang of the plugged-in controller are pending.
add([105, -5, 9, 175, 79, 10.6], "G431RB estimated area", "#3868b0")
add([110, 2, 10.6, 170, 70, 25], "G431 component reserve", "#5e7394")
env = json.loads((r05 / "unoBox.json").read_text())
mn = np.min(np.array(env)[:, :3], axis=0)
for j, q in enumerate(env):
    lo = np.array(q[:3]) - mn
    hi = np.array(q[3:]) - mn
    if min(hi - lo) > 0.0001:
        add(
            [113 + lo[1], 1 + lo[0], 30 + lo[2], 113 + hi[1], 1 + hi[0], 30 + hi[2]],
            "Uno part " + str(j),
            "#0a9593" if not j else "#384454",
        )
from shapely.geometry import Polygon
from shapely.ops import triangulate
from itertools import combinations

# Frame reference: x right, y down from the original top, z above laminate.
outline = Polygon(
    [
        (3, 0),
        (71.32, 0),
        (74.32, 3),
        (74.32, 91.6),
        (76.72, 94),
        (76.72, 152),
        (73.72, 155),
        (-4, 155),
        (-7, 152),
        (-7, 66),
        (0, 59),
        (0, 3),
    ]
)
# Chamfer approximation of the top edge, without slots or drills.
coords = list(outline.exterior.coords)[:-1]
triangles = [
    [coords.index(v) for v in list(tri.exterior.coords)[:-1]]
    for tri in triangulate(outline)
    if outline.covers(tri)
]
lam = tr.creation.extrude_triangulation(np.array(coords), np.array(triangles), 1.6)
assert lam.is_watertight
lam.apply_translation(move([0, 0, -1.6] * 2)[:3])
draw(lam, "Power board envelope", "#388d72")
with (base / "checks/Pads.csv").open(encoding="utf-8-sig") as f:
    pads = {
        p["Ref"]: [float(p["X"]), float(p["Y"])]
        for p in csv.DictReader(f, delimiter=";")
    }


def centre(ref):
    return np.mean([pads[ref + ".1"], pads[ref + ".2"]], axis=0)


dx = centre("J1")[0] - 68.326
assert abs(dx - 2.4) < 1e-5
x1, y1 = centre("J1")
x2, y2 = pads["J2.2"]
boxes["J1"] = box(x1 + 3.9, y1, 12, 12.16, 0, 8.6)
boxes["J2"] = box(x2, y2 + 0.5, 17.24, 8.6, 0, 12)
# Only exposed plug portions. Mating stems are inside their sockets.
boxes["Plug1"] = box(x1 + 14.9, y1, 10, 10.16, 0.05, 15.05)
boxes["Plug2"] = box(x2, y2 + 3.75, 15.24, 15, 12, 22)

objs = {}
boxes["C28"] = box(*centre("C28"), 8.5, 8.5, 0.1, 14.1)
boxes["C1"] = box(*centre("C1"), 8.5, 13.5, 0.1, 14.6)
boxes["RV1"] = box(*centre("RV1"), 9.0, 5.7, 0.1, 12.0)
boxes["F1"] = box(*centre("F1"), 8.5, 4.0, 0.1, 7.3)
for k, v in boxes.items():
    if (
        k not in ["J3", "J4", "C36", "C2", "01", "Rim", "Main", "R1", "PCB"]
        and min(v[j + 3] - v[j] for j in range(3)) > 0
    ):
        objs[k] = v
        add(
            move(v),
            "Power " + k,
            "#388d72"
            if k == "PCB"
            else "#202d3b"
            if k.startswith(("U", "D", "CN"))
            else "#6699bc"
            if k.startswith("J")
            else "#cbac83",
        )
cx, cy = centre("C2")
objs["C2"] = box(cx, cy, 36, 36, 0.8, 48.3)
m = tr.creation.cylinder(radius=18, height=47.5, sections=72)
m.apply_translation(move([cx, cy, 24.55] * 2)[:3])
draw(m, "C2 maximum size", "#394453")
objs["R1"] = box(*centre("R1"), 21, 7, 0.8, 28.8)
add(move(objs["R1"]), "S364 envelope", "#d67c45")
for i in range(64, 82):
    ref = "R" + str(i)
    dims = (6.4, 3.2) if i < 76 else (2, 1.25)
    objs[ref] = box(*centre(ref), *dims, 0.05, 0.8)
    add(move(objs[ref]), ref, "#434757")


def gap(a, b):
    if "C2" not in [a, b]:
        return sep(objs[a], objs[b])
    v = objs[b if a == "C2" else a]
    g = math.hypot(max(v[0] - cx, cx - v[3], 0), max(v[1] - cy, cy - v[4], 0)) - 18
    return max(g, v[2] - 48.3, 0.8 - v[5])


pairs = sorted(
    (gap(a, b), a, b)
    for a, b in combinations(objs, 2)
    if {a, b} not in ({"J1", "Plug1"}, {"J2", "Plug2"})
)
print("Minimum component gaps", pairs[:3])
assert all(d > 0 for d, a, b in pairs)
assert gap("C1", "RV1") > 2.5
assert gap("C1", "L1") > 1.0 and gap("C1", "F1") > 1.4
# R09 used a 10.13 mm body, now the full 12.16 mm housing.
assert math.isclose(gap("J1", "F1"), 1.881, abs_tol=0.001)
assert math.isclose(gap("J2", "U1"), 1.287, abs_tol=0.001)
assert gap("Plug2", "C2") > 1
assert gap("J1", "RV1") > 1.9 and gap("J2", "C2") > 1.9
with (base / "checks/neighbors.csv").open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.writer(f, delimiter=";", lineterminator="\n")
    w.writerow(["Ref1", "Ref2", "Envelope separation mm"])
    w.writerows((a, b, round(d, 3)) for d, a, b in pairs if d < 5 or "R1" in (a, b))
direct = box(37.3, 47.2, 76.2, 71.12, 5.91, 37.66)
offset = box(37.3, 24, 76.2, 71.12, 20, 51.75)
block = box(37.3, 47.2, 40, 20, 5.91, 20)
checks = [["Envelope", "Part", "AABB_min_mm"]]
for k, v in objs.items():
    if k == "U1":
        continue
    for name, vol in [("Centered", direct), ("Offset", offset), ("Spreader", block)]:
        checks.append([name, k, round(sep(vol, v), 4)])
for n in ["Centered", "Offset", "Spreader"]:
    print(n, sorted((dist, ref) for kind, ref, dist in checks[1:] if kind == n)[:5])
assert sep(direct, objs["C2"]) == 0 and sep(direct, objs["J2"]) == 0
assert all(dist > 0 for kind, ref, dist in checks[1:] if kind != "Centered")
add(move(block), "Thermal spacer concept only", "#c28249")
# Simplified fin envelope. Not a replica of the extrusion.
add(move(offset[:5] + [25]), "Envelope base", "#788ba1")
for j in range(13):
    add(
        move(box(37.3, 24 + (j - 6) * 5.75, 76.2, 1.8, 25, 51.75)),
        "Illustrative fins " + str(j),
        "#93a9bd",
    )
with (base / "checks/fit.csv").open("w", encoding="utf-8-sig", newline="") as h:
    csv.writer(h, delimiter=";", lineterminator="\n").writerows(checks)
scene.export(str(base / "Fit_R10.glb"))
print("GLB", len(tr.load(str(base / "Fit_R10.glb"), force="scene").geometry))
