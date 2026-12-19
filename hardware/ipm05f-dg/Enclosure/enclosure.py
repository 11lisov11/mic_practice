from pathlib import Path
import numpy as np, trimesh as tr, manifold3d as md, json

d = Path(__file__).resolve().parent
out = d / "STL"
out.mkdir(exist_ok=True)


def box(x, X, y, Y, z, Z):
    return md.Manifold.cube((X - x, Y - y, Z - z)).translate((x, y, z))


def pin(x, y, z, Z, r):
    return md.Manifold.cylinder(Z - z, r, circular_segments=48).translate((x, y, z))


def through(x, z, y, Y, r):
    return (
        md.Manifold.cylinder(Y - y, r, circular_segments=64)
        .rotate((-90, 0, 0))
        .translate((x, y, z))
    )


def drill(b, xy, r):
    for x, y in xy:
        b -= pin(x, y, -60, 100, r)
    return b


parts = {}
data = {}
logs = []


def save(n, b, orient=0, keep=True):
    assert b.status() == md.Error.NoError and len(b.decompose()) == 1, n
    g = b.to_mesh()
    t = tr.Trimesh(g.vert_properties[:, :3], g.tri_verts)
    assert t.is_volume and t.is_watertight, n
    if keep:
        parts[n] = b
        data[n] = [t.vertices.tolist(), t.faces.tolist()]
    if orient:
        t.apply_transform(
            tr.transformations.rotation_matrix(np.pi / 2 * orient, [1, 0, 0])
        )
    t.apply_translation(-t.bounds[0])
    f = out / (n + ".stl")
    t.export(f)
    t = tr.load_mesh(f)
    assert t.is_volume and t.is_watertight and t.body_count == 1, n
    logs.append(
        n
        + "   "
        + str(np.round(t.extents, 2).tolist())
        + " mm    closed, positive volume"
    )


# mm. X across board, Y away from USB, Z from module surface
def rr(x, X, y, Y, z, Z, r):
    return md.Manifold.batch_boolean(
        [box(x + r, X - r, y, Y, z, Z), box(x, X, y, Y, z + r, Z - r)]
        + [through(i, j, y, Y, r) for i in [x + r, X - r] for j in [z + r, Z - r]],
        md.OpType.Add,
    )


def top(x, X, y, Y, z, Z, r):
    return md.Manifold.batch_boolean(
        [box(x + r, X - r, y, Y, z, Z), box(x, X, y + r, Y - r, z, Z)]
        + [pin(i, j, z, Z, r) for i in [x + r, X - r] for j in [y + r, Y - r]],
        md.OpType.Add,
    )


skin = rr(-8, 86, -33, 128, -23, 55, 5) - box(-3.6, 81.6, -34, 129, -20, 52)
# recessed band at the joint and shallow flutes in the grip
for a, b in [(-9, -7.3), (85.3, 87)]:
    for z in [7.2, 29, 33, 37, 41]:
        skin -= box(a, b, -34, 129, z, z + 1.6)
S = skin ^ box(-9, 87, -34, 129, -24, 8)
H = skin ^ box(-9, 87, -34, 129, 8, 56)
for x in [-5.7, 83.7]:
    S += box(x - 0.68, x + 0.68, -32.6, 127.6, 7, 9.3)
    H -= box(x - 0.92, x + 0.92, -34, 129, 7, 9.6)
# side-wall guides on the two levels of the assembled Morpho pair
for l, h, L, B in [(-7, 1.8, -8, 3.36), (72.46, 85, 70.98, 85)]:
    S += box(l, h, -33, 54.2, -17, -10.25)
    for z, Z in [(-17, -14.72), (-12.56, -10.25)]:
        S += box(L, B, -33, 54.2, z, Z)
    S += box(L, B, 54.2, 56, -17, -10.25)
# retain 2.82 mm left overhang of C2, keep side access for J1
S += box(-7, 1.24, -33, 114.85, -4.35, -1.89) + box(
    -7, -0.34, -33, 114.85, -4.35, -0.18
)
S += box(73.15, 85, -33, 114.85, -4.35, -1.89) + box(
    74.66, 85, -33, 114.85, -4.35, -0.18
)
S += box(74.66, 85, -33, 93, -1.89, 2.1) + box(73.68, 85, -33, 93, 0.29, 2.1)
S -= box(72.97, 81.7, 53, 66, -5.7, 3)
for x in [6, 64]:
    S += box(x, x + 6, 114.85, 116.85, -20, 0)
# slot runners. MCU board at x10.49 to 63.83, y -32.4 to 36.18. top at 13.5.
for x, X, j, J in [(-7, 10.19, -8, 11.48), (64.13, 85, 62.84, 85)]:
    H += box(x, X, -33, 36.64, 10.45, 15.75)
    for z, Z in [(10.45, 12.23), (13.77, 15.75)]:
        H += box(j, J, -33, 36.64, z, Z)
    H += box(j, J, 36.64, 37.5, 10.45, 15.75)

# Clearance for the 6.4 x 6.2 component on the UNO Q near the USB end.
H -= box(62.5, 64.12, -34, -22.6, 13.77, 16)
# matrix centred at 23.965,11.46. Unobstructed direct view with separate clear insert.
H -= top(10.965, 36.965, -7.54, 30.46, 51, 56, 3) + top(
    8.965, 38.965, -9.54, 32.46, 54, 56, 5
)
W = top(9.165, 38.765, -9.34, 32.26, 54, 55, 4.8)
# blind longitudinal ribs
for j in range(13):
    x = 2 + j * 6.15
    H -= top(x, x + 2.5, 65, 116, 54.1, 56, 1.15)
F = rr(-7.8, 85.8, -36, -33, -22.8, 54.8, 4.8)
A = rr(-7.8, 85.8, 128, 131, -22.8, 54.8, 4.8)
# panel recesses
F -= rr(0, 77, -37, -35.4, -18, 24, 3.8)
A -= rr(1, 77, 130.45, 132, -16, 0, 2.4)
for x, X in [(3.8, 6.6), (67.5, 70.6)]:
    F += box(x, X, -33.5, -29.12, -15.8, -11.2)
for x, X in [(12, 15), (60, 62.5)]:
    F += box(x, X, -33.5, -32.85, 12.3, 13.8)
for x in [-5.7, 83.7]:
    for z in [-11, 46]:
        F -= through(x, z, -37, -31, 1.39)
        A -= through(x, z, 127, 132, 1.39)
        holes = through(x, z, -34, -23, 1.02) + through(x, z, 118, 129, 1.02)
        if z < 8:
            S -= holes
        else:
            H -= holes
# Unpowered mockup with blank service panels. Geometry does not provide isolation.
save("03_USB_closed", F, 1)
save("04_Rear_closed", A, -1)
save("01_Lower", S, 1)
save("02_Roof", H, -1)
save("05_Window", W)
save("00_Lower_Gauge", S ^ box(-9, 87, -33, -19, -24, 10), 1, False)
save("00_Top_Gauge", H ^ box(-9, 87, -33, -19, 7, 56), 1, False)
lower = [
    box(0, 74.32, 0, 114.417, -1.6, 0),
    box(2.13, 72.13, -28.74, 53.76, -14.44, -12.84),
    box(17.3, 57.3, 38.4, 58.4, 6.065, 26.065),
    box(-2.82, 32.18, 69.28, 104.5, 0.1, 50.28),
    box(32.4, 41.9, -29.99, -23, -12.84, -9.36),
]
upper = [
    box(10.49, 63.83, -32.4, 36.18, 12.5, 13.5),
    box(11.8, 62.52, -32.4, 36.18, 13.5, 23.51),
    box(12, 62, -32.4, 36.18, 11.3, 12.5),
    box(43.86, 52.82, -32.923, -25, 13.5, 16.5),
    box(17.9, 56.43, -22.22, -19.2, 7.5, 12.5),
    box(17.9, 56.43, 24.64, 27.66, 7.5, 12.5),
]


def test(a, b, k):
    if (a ^ b).volume() > 0.00001:
        raise ValueError((k, (a ^ b).volume()))


for k, b in parts.items():
    for m, c in parts.items():
        if m > k:
            test(b, c, (k, m))
    for i, v in enumerate(lower + upper):
        test(b, v, (k, i))
for i in range(161):
    for j, v in enumerate(lower):
        test(S, v.translate((0, -i, 0)), ("IPM", i, j))
    for j, v in enumerate(upper):
        test(H, v.translate((0, -i, 0)), ("UNO", i, j))
for i in range(55):
    for j, v in enumerate(lower):
        test(H.translate((0, 0, i)), v, ("roof", i, j))

for i, u in enumerate(upper):
    for j, l in enumerate(lower):
        test(u, l, ("boards", i, j))
for x, z, y in [(48.344, 15, -32.923), (37.13, -11.1, -29.815)]:
    assert (F ^ box(x - 5, x + 5, -36, -33, z - 2, z + 2)).volume() > 85
    assert y > -33
logs += ["Closed model, unpowered fit only. No insulation or heat qualification."]

(out / "CHECKS.txt").write_text("\n".join(logs))
print(len(parts), "OK")

# Axis-aligned envelopes from Arduino ABX00162 STEP. Sweep complete approach along Y.
env = json.loads((d / "unoBox.json").read_text())
for i, (x, y, z, X, Y, Z) in enumerate(env):
    u = box(
        63.83 + y - 137.643,
        63.83 + Y - 137.643,
        -32.4 + x + 465.108,
        -32.4 + X + 465.108,
        13.5 + z - 16.934,
        13.5 + Z - 16.934,
    )
    for name, b in parts.items():
        test(u, b, ("UNO", i, name))
    a = box(
        63.83 + y - 137.643,
        63.83 + Y - 137.643,
        -32.4 + x + 465.108 - 161,
        -32.4 + X + 465.108,
        13.5 + z - 16.934,
        13.5 + Z - 16.934,
    )
    test(a, H, ("UNO sweep", i))
for k, (x, y, z, X, Y, Z) in json.loads((d / "bounds.json").read_text()).items():
    if k in ["PCB", "Rim", "01"] or min(X - x, Y - y, Z - z) <= 0:
        continue
    test(S, box(x, X, y - 161, Y, z, Z), ("Module sweep", k))
print("Passed", len(env), "STEP envelopes and lower part bounds")
