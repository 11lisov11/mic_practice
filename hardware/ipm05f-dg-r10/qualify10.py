"""Independent screening of R10 candidates. All outputs are review-only."""

import csv, math, itertools, json
from pathlib import Path
from math import hypot

base = Path(__file__).resolve().parent
c = base / "checks"
if not __debug__:
    raise SystemExit("Do not disable assertions")


def rows(path):
    with path.open(encoding="utf-8-sig") as file:
        return list(csv.reader(file, delimiter=";"))[1:]


def save(name, header, rows):
    with (c / name).open("w", encoding="utf-8-sig", newline="") as file:
        w = csv.writer(file, delimiter=";", lineterminator="\n")
        w.writerow(header.split())
        w.writerows(
            [[round(v, 6) if isinstance(v, float) else v for v in row] for row in rows]
        )


pads = {r[0]: list(map(float, r[2:])) for r in rows(c / "Pads.csv")}
parts = {r[0]: r for r in rows(base / "BOM_R10_review.csv")}


def connector(board):
    for ref, n, code, plug in [
        ("J1", 2, "10030001535", "10010001162"),
        ("J2", 3, "10030002437", "10010001164"),
    ]:
        if code not in parts[ref][7] or plug not in parts[ref][5]:
            return False
        for i in range(1, n + 1):
            x, y, w, h, d = board[f"{ref}.{i}"]
            if not (math.isclose(d, 1.5) and min(w, h) >= 3):
                return False
            if i > 1 and not math.isclose(
                math.dist((x, y), board[f"{ref}.{i - 1}"][:2]), 5.08
            ):
                return False
    return True


assert connector(pads)
for key in ["J1.1", "J1.2", "J2.1", "J2.2", "J2.3"]:
    for i, delta in [(0, 0.3), (4, -0.1), (2, -0.25)]:
        bad = pads[key].copy()
        bad[i] += delta
        assert not connector({**pads, key: bad})
# Conservative sharp square leads. Actual plating, true position and corner radii unknown.
drill = []
for hole, loss, side in itertools.product([1.4, 1.5], [0, 0.05, 0.1], [0.95, 1, 1.05]):
    diag = side * math.sqrt(2)
    drill.append([hole, loss, side, diag, hole - loss - diag, (3 - hole) / 2])
save(
    "connector_fit.csv",
    "CAD_hole_mm diameter_loss_scenario_mm pin_side_mm diagonal_mm diametral_room_mm nominal_copper_ring_mm",
    drill,
)
assert 0 < 1.5 - 1.05 * math.sqrt(2) < 0.016 and 1.45 < 1.05 * math.sqrt(2)
# D1 actual pitch versus an ideal row. Not a tolerance guarantee for a particular vendor.
ys = [pads[f"D1.{j}"][1] for j in range(1, 5)]
assert len({pads[f"D1.{j}"][0] for j in range(1, 5)}) == 1
step = 5.08


def bridge(pitch):
    raw = [v + i * pitch for i, v in enumerate(ys)]
    best = (max(raw) + min(raw)) / 2
    return [v - best for v in raw]


save(
    "bridge.csv",
    "assumed_pitch_mm misalignment_1_mm misalignment_2_mm misalignment_3_mm misalignment_4_mm max_abs_mm",
    [[p, *bridge(p), max(map(abs, bridge(p)))] for p in (4.83, 5.08, 5.33)],
)
assert math.isclose(max(map(abs, bridge(step))), 0.0635)


# L1 mechanical alternatives ONLY. No winding/pin or safety approval.
def centre(ref):
    p = [v for k, v in pads.items() if k.startswith(ref + ".")]
    return [sum(r[i] for r in p) / len(p) for i in (0, 1)]


b = json.loads((base / "Reference/bounds.json").read_text("utf8"))


def rect(ref, w, h):
    x, y = centre(ref)
    return x - w / 2, y - h / 2, x + w / 2, y + h / 2


def body(ref):
    x, y, _, X, Y, _ = b[ref]
    return (x, y, X, Y)


other = {
    "C1": rect("C1", 8.5, 13.5),
    "D1": body("D1"),
    "L5": body("L5"),
    "R1": rect("R1", 21, 7),
}
xs, ys0 = centre("C28")


def evaluate(w, h, dy):
    x, y, X, Y = rect("L1", w, h)
    y += dy
    Y += dy
    margins = [max(x - u[2], u[0] - X, y - u[3], u[1] - Y) for u in other.values()]
    margins.append(hypot(max(x - xs, xs - X, 0), max(y - ys0, ys0 - Y, 0)) - 4.25)
    return margins


grid = []
for w, h in [(23, 12), (12, 23), (9.5, 21)]:
    for dy in [0, 0.5, 1, 1.5, 2]:
        dist = evaluate(w, h, dy)
        grid.append([w, h, dy, *dist, min(dist)])
save(
    "choke.csv",
    "X_mm Y_mm Y_shift_mm signed_XY_C1 signed_XY_D1 signed_XY_L5 signed_XY_R1 signed_radial_C28 smallest_mm",
    grid,
)
assert min(evaluate(23, 12, 0)) < 0 and min(evaluate(12, 23, 0)) < 0
assert min(evaluate(9.5, 21, 0)) > 0
assert math.isclose(math.dist(pads["L1.1"][:2], pads["L1.2"][:2]), 7)
assert math.isclose(math.dist(pads["L1.1"][:2], pads["L1.4"][:2]), 8)
# Candidate geometry only. Physical winding start must be identified separately.
x0, y0 = centre("L1")
save(
    "XR_candidate.csv",
    "pin old_x old_y candidate_x_REF candidate_y_REF winding start_dot",
    [
        [
            j,
            *pads[f"L1.{j}"][:2],
            x0 + (-4 if j in (1, 4) else 4),
            y0 + (3 if j in (1, 2) else -3),
            1 if j <= 2 else 2,
            int(j in (1, 4)),
        ]
        for j in range(1, 5)
    ],
)
# A smaller choke may fit but still be inadequate. No extrapolation to startup pulses.
buck = rows(c / "buck15.csv")


def point(v, l, f, ma):
    slope = 15 * (1 - 15 / v) * 1e9 / l / f / 1000
    pk = math.sqrt(2 * ma * slope) if ma < slope / 2 else ma + slope / 2
    rms = (
        pk * math.sqrt(pk / slope / 3)
        if ma < slope / 2
        else math.hypot(ma, slope / math.sqrt(12))
    )
    return [
        v,
        l,
        f,
        ma,
        "",
        slope / 2,
        pk,
        rms,
        l * pk / (v - 15) if ma < slope / 2 else 15e6 / v / f,
    ]


for line in buck:
    res = point(*map(float, line[:4]))
    assert all(abs(float(line[i]) - res[i]) < 0.00006 for i in [5, 6, 7, 8])
screen = []
for name, imin, imax, Isat10, Isat20, rms20 in [
    ("MSS7348-105MEC", 800, 1200, 220, 270, 260),
    ("MSS1038-105KLC", 900, 1100, 350, 430, 330),
]:
    for ma in sorted({int(row[3]) for row in buck}):
        group = [
            point(v, L, f, ma)
            for v, L, f in itertools.product(
                (300, 325, 358, 400), (imin, 1000, imax), (54, 60, 66)
            )
        ]
        peak = max(float(r[6]) for r in group)
        rms = max(float(r[7]) for r in group)
        screen.append(
            [
                name,
                ma,
                min(int(r[1]) for r in group),
                max(int(r[1]) for r in group),
                peak,
                rms,
                Isat10 - peak,
                Isat20 - peak,
                rms20 - rms,
                sum(float(r[8]) < 450 for r in group),
            ]
        )
save(
    "inductors.csv",
    "part load_mA Lmin_grid_uH Lmax_grid_uH peak_mA rms_mA room_Isat10_mA room_Isat20_mA room_Irms20_mA below_450ns_cases",
    screen,
)
# Compare closed case, vs ideal external heat path carrying only the IPM losses.
heat = []
for line in rows(c / "case_budget.csv"):
    v, f, p, dc, x2, other_w, room, inside, rbox, rsink = map(float, line)
    internal = dc + x2 + other_w
    for fraction in (0, 0.5, 1):
        box = (inside - room) / (internal + (1 - fraction) * p)
        # Total case-to-room thermal resistance if ALL module heat goes outside.
        # No sink sizing implied for a split path.
        rcase = (95 - room) / p if fraction == 1 else ""
        heat.append([v, f, p, other_w, room, fraction, box, rcase])
        if fraction == 0:
            assert abs(box - rbox) < 0.00025
save(
    "heat_paths.csv",
    "Vdc Hz IPM_W other_W room_C fraction_IPM_outside box_Rmax_K_W case_to_room_Rmax_if_external_K_W",
    heat,
)
assert len(heat) == 72
# Worst screening case per frequency. Single hot die carries assumed 50% of losses.
for p in (8.8635, 10.05):
    assert 95 + 6 * 0.5 * p > 120
cold = rows(c / "cold_step.csv")
assert max(float(r[5]) for r in cold) < 73.53
assert abs(max(float(r[6]) for r in cold) - 52.23134) < 0.0001
print(
    "R10: connectors, 15 fault injections, bridge pitch, choke, buck, cold start and 72 thermal budgets checked. Not qualified."
)

# CBI SOD-123. Axial overlap at centred placement, no solder fillet allowance.
pad_pitch = math.dist(pads["VZ1.A"][:2], pads["VZ1.K"][:2])
edge = (pad_pitch - 1.524) / 2
outer = (pad_pitch + 1.524) / 2
for he, lp in itertools.product((3.45, 3.85), (0.2, 0.45)):
    assert he / 2 - lp > edge and he / 2 < outer
assert math.isclose(pad_pitch, 3.429)
save(
    "clamp_limits.csv",
    "ambient_C assumed_I_mA assumed_V P_mW Tj_at_datasheet_Rtheta_C exceeds_150C exceeds_350mW",
    [
        [amb, i, v, i * v, amb + 0.357 * i * v, amb + 0.357 * i * v > 150, i * v > 350]
        for amb, i, v in itertools.product(
            (25, 50, 70), (5, 10, 15, 20, 25), (14.7, 15.3)
        )
    ],
)
# DC divider loss when FB is regulating. Compare to catalogue ratings at reference conditions only.
p12 = (3.4 / 12987) ** 2 * 45345.3
p16 = 3.4**2 / 12987
assert p12 < 0.0032 and p16 < 0.0009
save(
    "divider_power.csv",
    "part W_upper_static rated_W_at_reference utilization_pct",
    [[k, p, 0.13, p / 0.13 * 100] for k, p in [("R12", p12), ("R16", p16)]],
)
# Project thermal targets, not the manufacturer's absolute maximum.
junction = []
for line in rows(c / "thermal.csv"):
    if line[0] != "1.35" or line[3] != "2":
        continue
    v, f, loss = map(float, (line[1], line[2], line[6]))
    for frac in (0.25, 0.5):
        for die, rjc in [("IGBT", 4.8), ("diode", 6)]:
            tcase = min(95, 120 - rjc * frac * loss)
            junction.append(
                [
                    v,
                    f,
                    loss,
                    frac,
                    die,
                    tcase,
                    (tcase - 50) / loss - 1,
                    (tcase - 40) / loss - 1,
                ]
            )
save(
    "junction.csv",
    "Vdc Hz IPM_W die_fraction die Tcase_max_for_120_C R_sink_at_50C_TIM1_K_W R_external_at_40C_TIM1_K_W",
    junction,
)
print(
    "SOD-123 centred fit, divider static load, 30 clamp and 16 thermal scenarios checked."
)
