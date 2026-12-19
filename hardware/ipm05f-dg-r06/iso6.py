"""Engineering CAD source for ISO06, no release outputs."""

from pathlib import Path
import math, csv, uuid, json
from collections import defaultdict

root = Path(__file__).resolve().parent
dst = root / "ISO06"
dst.mkdir(exist_ok=True)


def write(name, s):
    (dst / name).write_text(s, encoding="utf-8", newline="\n")


def id(s):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "mic-iso06/" + s))


def uid(s):
    return "(uuid " + id(s) + ")"


def table(file, data):
    with (dst / file).open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f, delimiter=";", lineterminator="\n").writerows(data)


parts = {}
pads = {}
nets = defaultdict(list)


def part(ref, val, kind, pinlist):
    parts[ref] = (val, kind, pinlist)
    for pin, (x, y, w, h, n, name) in enumerate(pinlist, 1):
        pads[ref + "." + str(pin)] = (x, y, w, h, n, kind == "M38")
        if n:
            nets[n].append(ref + "." + str(pin))


H = "H_3V3"
G = "H_GND"
C = "C_3V3"
D = "C_GND"
V = "C_5V"
pwm = ["UH", "UL", "VH", "VL", "WH", "WL"]
adc = ["IU", "IV", "IW", "BUS", "TEMP"]
signals = {
    ("7", 28): "IU",
    ("7", 36): "IV",
    ("7", 38): "IW",
    ("7", 30): "BUS",
    ("7", 35): "TEMP",
    ("10", 23): "UH",
    ("10", 15): "UL",
    ("10", 21): "VH",
    ("7", 34): "VL",
    ("10", 33): "WH",
    ("10", 24): "WL",
}
for side, x in [("H", 8), ("C", 108.5)]:
    for hdr in ["7", "10"]:
        pins = []
        for i in range(1, 39):
            s = signals.get((hdr, i))
            n = (side + "_" + s) if s else ""
            if hdr == "7":
                if i == 16:
                    n = side + "_3V3"
                if i in (20, 22):
                    n = side + "_GND"
                if side == "C" and i == 18:
                    n = V
            elif (side, i) in [("H", 14), ("C", 13)]:
                n = side + "_SD"
            pins.append(
                (
                    x + (60.96 if hdr == "10" else 0) + 2.54 * ((i - 1) % 2),
                    25 + 2.54 * ((i - 1) // 2),
                    1.65,
                    1.65,
                    n,
                    str(i),
                )
            )
        part(
            "J" + ("1" if side == "H" else "2") + ("1" if hdr == "7" else "2"),
            side + "_CN" + hdr,
            "M38",
            pins,
        )


def chip(ref, val, cy, flip, connections, names):
    pins = []
    m = len(connections) // 2
    for j, (n, name) in enumerate(zip(connections, names.split(), strict=True)):
        a = 1 if j < m else -1
        if flip:
            a = -a
        pins.append(
            (
                90 - a * (5.45 if m == 4 else 4.875),
                cy + a * ((j % m) - (m - 1) / 2) * 1.27,
                1.8 if m == 4 else 1.65,
                0.6,
                n,
                name,
            )
        )
    part(ref, val, "DWV8" if m == 4 else ("DVE16" if ref == "U1" else "DW16"), pins)


def rc(ref, val, x, y, n1, n2, big=False):
    if x < 90 and ref.startswith("C"):
        n1, n2 = n2, n1
    w, h, p = (1.25, 1.75, 2.95) if big else (0.85, 0.9, 1.6)
    part(
        ref,
        val,
        "1206" if big else "0603",
        [(x - p / 2, y, w, h, n1, "1"), (x + p / 2, y, w, h, n2, "2")],
    )


chip(
    "U1",
    "UCC12050DVE",
    8,
    True,
    [V, D, V, D, "", D, D, D, G, G, G, G, G, H, G, G],
    "EN GNDP VINP SYNC SYNC_OK NC NC NC GNDS NC NC NC SEL VISO GNDS GNDS",
)
chip(
    "U2",
    "ISO7710FDW",
    21,
    False,
    [G, "", H, "H_SD", "", "", G, "", D, "", "", "", "C_SD", C, "", D],
    "GND1 NC VCC1 IN NC NC GND1 NC GND2 NC NC NC OUT VCC2 NC GND2",
)
chip(
    "U3",
    "ISO7760FDW",
    34,
    True,
    [C] + ["C_" + s for s in pwm] + [D, G] + ["H_" + s for s in reversed(pwm)] + [H],
    "VCC1 INA INB INC IND INE INF GND1 GND2 OUTF OUTE OUTD OUTC OUTB OUTA VCC2",
)
for k, (y, cl, ch) in enumerate([(9.9, H, V), (19.1, H, C), (38.4, H, C)]):
    for a, supply, ground in [(-1, cl, G), (1, ch, D)]:
        i = k * 2 + (1 if a < 0 else 2)
        rc("C" + str(i), "100n", 90 + a * 8.6, y, supply, ground)
        if k == 0:
            rc("C" + str(i + 6), "10u 16V", 90 + a * 12.3, y, supply, ground, True)
for j, s in enumerate(pwm):
    rc("R" + str(j + 1), "3k3", 104, 29 + (5 - j) * 1.65, "C_" + s, D)
rc("R7", "33k 1%", 76, 21, "H_SD", G)
rc("R8", "10k", 104, 21, "C_SD", D)
for j, s in enumerate(adc):
    y = 44 + 9 * j
    chip(
        "U" + str(4 + j),
        "AMC0311SDWV",
        y,
        False,
        [H, ("H_" + s if s != "TEMP" else "H_TS"), G, G, D, D, "C_" + s, C],
        "VDD1 INP SNSN GND1 GND2 REFIN OUT VDD2",
    )
    for a, supply, ground in [(-1, H, G), (1, C, D)]:
        for k in range(2):
            rc(
                "C" + str(11 + j * 4 + (a + 1) + k),
                ["100n", "1u"][k],
                90 + a * (9.2 + 3.1 * k),
                y - 1.9,
                supply,
                ground,
            )
rc("R9", "100k 0.1%", 74, 77, "H_TEMP", "H_TS")
rc("R10", "130k 0.1%", 74, 79, "H_TS", G)
rc("R11", "470k 0.1%", 74, 81, "H_TS", H)
rc("R12", "39k 0.1%", 74, 72, "H_BUS", H)
table(
    "BOM.csv",
    [["Ref", "Value", "Pattern"]] + [[r, v, k] for r, (v, k, p) in parts.items()],
)
table(
    "Pads.csv",
    [["Pin", "Net", "X", "Y"]]
    + [
        [ref, n or "NC", round(x, 4), round(y, 4)]
        for ref, (x, y, w, h, n, _) in pads.items()
    ],
)


def route():
    import numpy as np, heapq

    scale = 5

    def pixel(x):
        return int(round(x * scale))

    tracks = []
    vias = []
    # Cache distance to existing copper for routing on the two outer layers
    # and via placement. All inter-domain conductors excluded at x = 90.
    blocked = []
    for ref, (x, y, w, h, n, th) in pads.items():
        blocked.append((x, y, w, h, n, 2 if th else 0, "p"))

    def maps(n):
        mask = np.zeros((3, 431, 901), dtype=np.uint8)
        for x, y, w, h, m, z, k in blocked:
            if k == "p" or k == "v":
                for row in (0, 1, 2):
                    if row < 2 and (m == n or (z != row and z != 2)):
                        continue
                    edge = (0.335 if row != 2 else 0.59) + (0.025 if k == "v" else 0)
                    x1 = math.ceil((x - w / 2 - edge) * scale)
                    x2 = math.floor((x + w / 2 + edge) * scale)
                    y1 = math.ceil((y - h / 2 - edge) * scale)
                    y2 = math.floor((y + h / 2 + edge) * scale)
                    mask[row, y1 : y2 + 1, x1 : x2 + 1] = 1
            elif m != n:
                X = pixel(x)
                Y = pixel(y)
                mask[z, Y - 2 : Y + 3, X - 2 : X + 3] = 1
                mask[2, Y - 3 : Y + 4, X - 3 : X + 4] = 1
        mask[:, :6, :] = 1
        mask[:, -6:, :] = 1
        mask[:, :, :6] = 1
        mask[:, :, -6:] = 1
        if n.startswith("H_"):
            mask[:, :, 429:] = 1
        else:
            mask[:, :, :472] = 1
        return mask

    def wire(n, layer, points):
        for x, y in points:
            blocked.append((x, y, 0, 0, n, layer, "t"))
        start = points[0]
        prev = start
        old = None
        for x, y in points[1:]:
            delta = (round(x - prev[0], 4), round(y - prev[1], 4))
            if delta != old and prev != start:
                tracks.append((n, layer, start, prev))
                start = prev
            prev = (x, y)
            old = delta
        if start != prev:
            tracks.append((n, layer, start, prev))

    def via(n, x, y):
        vias.append((n, x, y))
        blocked.append((x, y, 0.65, 0.65, n, 2, "v"))

    def point(ref):
        x, y, w, h, n, th = pads[ref]
        return pixel(x), pixel(y), int(th)

    # Ground and 3.3 V use split solid planes. THT pads have direct plane connections.
    for n in [G, D, H, C]:
        mask = maps(n)
        for ref in nets[n]:
            x, y, t = point(ref)
            if t:
                continue
            opts = []
            for dy in range(-10, 11):
                for dx in range(-10, 11):
                    if mask[2, y + dy, x + dx]:
                        continue
                    X = (x + dx) / scale
                    Y = (y + dy) / scale
                    if any(math.hypot(X - vx, Y - vy) < 0.98 for _, vx, vy in vias):
                        continue
                    l = max(abs(dy), abs(dx))
                    pts = [
                        (x + round(dx * i / l), y + round(dy * i / l))
                        for i in range(l + 1)
                    ]
                    if any(mask[0, j, i] for i, j in pts):
                        continue
                    cost = math.hypot(dx, dy) + (1 if dx * dy else 0)
                    if ref.startswith("U") and (x - 450) * dx < 0:
                        cost += 4
                    opts.append((cost, pts))
            if not opts:
                raise ValueError(("plane escape", ref))
            path = min(opts)[1]
            wire(n, 0, [(i / scale, j / scale) for i, j in path])
            via(n, path[-1][0] / scale, path[-1][1] / scale)

    def link(n, fr, to, mask):
        x, y, t = point(fr)
        a, b, v = point(to)
        q = []
        best = {}
        prev = {}

        def put(cx, cy, z, g, u):
            key = (cx, cy, z)
            if g >= best.get(key, 10**8):
                return
            best[key] = g
            prev[key] = u
            dx = abs(a - cx)
            dy = abs(b - cy)
            est = 10 * max(dx, dy) + 4 * min(dx, dy) + (0 if v or not z else 360)
            heapq.heappush(q, (g + est, -g, key))

        for z in range(t + 1):
            put(x, y, z, 0, None)
        while q:
            _, ng, u = heapq.heappop(q)
            cx, cy, z = u
            if -ng != best[u]:
                continue
            if cx == a and cy == b and z <= v:
                break
            p = prev[u]
            for i, j in (
                (-1, 0),
                (1, 0),
                (0, 1),
                (0, -1),
                (-1, 1),
                (1, 1),
                (1, -1),
                (-1, -1),
            ):
                if mask[z, cy + j, cx + i]:
                    continue
                cost = (14 if i * j else 10) + (
                    0 if not p or (cx - p[0], cy - p[1]) == (i, j) else 12
                )
                put(cx + i, cy + j, z, cost - ng, u)
            if not mask[2, cy, cx]:
                put(cx, cy, 1 - z, 360 - ng, u)
        else:
            raise ValueError(("no route", n, fr, to))
        path = []
        while u:
            path.append(u)
            u = prev[u]
        path.reverse()
        z = path[0][2]
        pts = []
        for x, y, zz in path:
            if zz != z:
                wire(n, z, pts)
                pts = []
                via(n, x / scale, y / scale)
                z = zz
            pts.append((x / scale, y / scale))
        wire(n, z, pts)

    for j, s in enumerate(pwm):
        n = "C_" + s
        link(n, "U3." + str(j + 2), "R" + str(j + 1) + ".1", maps(n))
    for n in [V, "H_TS", "H_TEMP", "H_SD", "C_SD"] + [
        s + "_" + a for s in ["H", "C"] for a in pwm + adc if s + a != "HTEMP"
    ]:
        nodes = nets[n].copy()
        if n.startswith("C_") and n[2:] in pwm:
            nodes = [x for x in nodes if not x.startswith("U3")]
        done = [nodes.pop()]
        while nodes:
            _, fr, to = min(
                (math.dist(point(i)[:2], point(j)[:2]), i, j)
                for i in nodes
                for j in done
            )
            link(n, fr, to, maps(n))
            nodes.remove(fr)
            done.append(fr)
    print(len(tracks), "tracks", len(vias), "vias")
    return tracks, vias


if __name__ == "__main__":
    write("routing.json", json.dumps(route(), separators=(",", ":")) + "\n")
