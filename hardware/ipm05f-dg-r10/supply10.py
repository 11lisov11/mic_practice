"""Static sensitivity study only. No release decision, no instrument access."""

from pathlib import Path
import math, csv, itertools

root = Path(__file__).resolve().parent
c = root / "checks"
if not __debug__:
    raise SystemExit("Assertions required")


def read(path):
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.reader(f, delimiter=";"))[1:]


def write(name, header, rows):
    with (c / name).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";", lineterminator="\n")
        w.writerow(header.split())
        w.writerows(
            [[round(v, 6) if isinstance(v, float) else v for v in row] for row in rows]
        )


expected = {
    "R12.1": "Net-(C18-Pad2)",
    "R12.2": "FB",
    "R16.1": "SW_RET",
    "R16.2": "FB",
    "D2.A": "+15",
    "D2.K": "Net-(C18-Pad2)",
    "D3.A": "GND",
    "D3.K": "SW_RET",
    "VZ1.A": "GND",
    "VZ1.K": "+15",
    "C18.1": "SW_RET",
    "C18.2": "Net-(C18-Pad2)",
    "C22.1": "SW_RET",
    "C22.2": "VDD_U3",
    "U3.5": "VDD_U3",
    "U3.7": "FB",
    "U3.1": "SW_RET",
}
parts = {
    "R12": "45k3",
    "R16": "13k",
    "VZ1": "15V",
    "U3": "VIPer16LD",
    "C18": "220n",
    "C22": "100n",
    "D2": "STTH1L06A",
    "D3": "STTH1L06A",
    "U1": "STGIF7CH60TS-X",
}


def valid(n, v):
    return all(n.get(k) == s for k, s in expected.items()) and all(
        v.get(k) == s for k, s in parts.items()
    )


pads = read(c / "Pads.csv")
assert len(pads) == 421
previous = {row[0]: row for row in read(root / "Reference/Pads_R09.csv")}
for row in pads:
    old = previous[row[0]]
    if row[0] in {"J1.1", "J1.2", "J2.1", "J2.2", "J2.3"}:
        assert old[:-1] == row[:-1] and old[-1] == "1.4" and row[-1] == "1.5"
    else:
        assert old == row

nets = {r[0]: r[1] for r in pads}
bom = {r[0]: r[1] for r in read(root / "BOM_R10_review.csv")}
assert valid(nets, bom)
for key in expected:
    assert not valid({**nets, key: "DISCONNECTED"}, bom)
for key in parts:
    assert not valid(nets, {**bom, key: "DNP"})
assert not valid(nets, {**bom, "R12": "13k", "R16": "45k3"})
assert not valid(nets, {**bom, "R12": "51k"})


# R in kOhm, I in uA. Positive current is sourced by the FB pin.
def held(top, bottom, ref, pull):
    return ref * (1 + top / bottom) - pull * top / 1000


assert math.isclose(held(51, 13, 3.3, 0), 16.246153846153845)
assert math.isclose(held(45.3, 13, 3.3, 1), 14.75393076923077)
assert math.isclose(held(51, 13, 3.3, 0) - held(51, 13, 3.3, 1), 0.051)
summary = []
details = []
for label, top, tol in [
    ("R08_assumed", 51, 0.01),
    ("R08_precision", 51, 0.001),
    ("alt", 43.2, 0.001),
    ("alt", 44.2, 0.001),
    ("R10", 45.3, 0.001),
    ("alt", 46.4, 0.001),
    ("alt", 47.5, 0.001),
]:
    samples = []
    outputs = []
    for a, b, ref, pull in itertools.product((-1, 1), (-1, 1), (3.2, 3.4), (0, 1)):
        rt = top * (1 + a * tol)
        rb = 13 * (1 + b * tol)
        vh = held(rt, rb, ref, pull)
        samples.append(vh)
        # Illustrative droop of C18, loaded by divider only for one 60 kHz cycle.
        loss = vh * (-math.expm1(-1 / (60000 * (rt + rb) * 1000 * 220e-9)))
        for delta, droop in itertools.product((-0.5, 0, 0.5), (0, loss)):
            demand = vh + delta + droop
            outputs.append(demand)
            details.append(
                [
                    label,
                    rt,
                    rb,
                    ref,
                    pull,
                    vh,
                    delta,
                    droop,
                    demand,
                    demand - 13.5,
                    18 - demand,
                    15 - demand,
                ]
            )
    summary.append(
        [
            label,
            top,
            13,
            100 * tol,
            held(top, 13, 3.3, 0),
            held(top, 13, 3.3, 1),
            min(samples),
            max(samples),
            min(outputs),
            max(outputs),
            min(outputs) - 13.5,
            18 - max(outputs),
            14.25 - max(outputs),
            15 - max(outputs),
            15.75 - max(outputs),
        ]
    )
write(
    "feedback.csv",
    "variant R12_kOhm R16_kOhm tol_pct ideal_V typical_V hold_min_V hold_max_V demand_min_V demand_max_V margin_to_13.5_V margin_to_18_V gap_to_14.25_V gap_to_15_V gap_to_15.75_V",
    summary,
)
write(
    "corners.csv",
    "variant R12_kOhm R16_kOhm Vref_V Iout_FB_uA hold_V Vf2_minus_Vf3_V droop_V demand_V margin_low_V margin_high_V gap_to_15_V",
    details,
)
assert len(details) == 672
viable = [s for s in summary if s[10] >= 0 and s[11] >= 0]
assert min(viable, key=lambda s: s[9])[1] == 44.2
# Apply the R10 candidate TCR budget to all ratios for comparison.
# Delta T is a sensitivity scenario, not the measured local temperature.
thermal = []
for row in summary:
    label, top, _, pct = row[:4]
    for delta_T in [0, 25, 50, 75]:
        rt = top * (1 - pct / 100) * (1 - 25e-6 * delta_T)
        rb = 13 * (1 + pct / 100) * (1 + 10e-6 * delta_T)
        low = held(rt, rb, 3.2, 1) - 0.5
        rt = top * (1 + pct / 100) * (1 + 25e-6 * delta_T)
        rb = 13 * (1 - pct / 100) * (1 - 10e-6 * delta_T)
        high = (
            held(rt, rb, 3.4, 0)
            * (1 - math.expm1(-1 / (60000 * (rt + rb) * 1000 * 220e-9)))
            + 0.5
        )
        thermal.append(
            [label, top, delta_T, low, high, low - 13.5, 18 - high, 15 - high]
        )
        if delta_T == 0:
            assert math.isclose(low, row[8]) and math.isclose(high, row[9])
write(
    "feedback_temp.csv",
    "variant R12_kOhm delta_T_K demand_min_V demand_max_V margin_to_13.5_V margin_to_18_V gap_to_15_V",
    thermal,
)
warm = [s for s in thermal if s[2] == 75 and s[5] >= 0 and s[6] >= 0]
assert min(warm, key=lambda s: s[4])[0] == "R10"
assert not any(s[13] >= 0 for s in viable)
# For an ideal divider gain G, the two extrema alone require mutually
# exclusive bounds on G even before resistor error, bias or droop.
assert (13.5 + 0.5) / 3.2 > (15 - 0.5) / 3.4
write(
    "zener.csv",
    "hypothetical_voltage_V assumed_current_mA dissipation_mW",
    [
        [v, i, v * i]
        for v, i in itertools.product((14.25, 15, 15.75), (5, 10, 25, 50, 100))
    ],
)
write(
    "fault_screen.csv",
    "AC_RMS_V assumed_loop_ohm prospective_A exceeds_catalog_50A",
    [
        [v, z, v / z, v / z > 50]
        for v, z in itertools.product((220, 230, 253), (0.25, 0.5, 1, 2, 4, 5, 6, 10))
    ],
)
print(
    "R10: 421 nets unchanged, 5 connector drills updated, 28 negative cases, 672 corners; no verified clamp margin."
)

# Nominal C28 centre, maximum RJ body envelope, no lead play.
padmap = {row[0]: list(map(float, row[2:])) for row in pads}
a, b = padmap["C28.1"], padmap["C28.2"]
assert nets["C28.1"] == "+15" and nets["C28.2"] == "GND"
assert a[4] == b[4] == 0.8 and math.isclose(math.dist(a[:2], b[:2]), 3.5)
x, y = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
from math import hypot
import json

bounds = json.loads((root / "Reference/bounds.json").read_text("utf8"))
gaps = []
for ref in ["C26", "L5"]:
    X, Y, _, X1, Y1, _ = bounds[ref]
    gap = hypot(max(X - x, x - X1, 0), max(Y - y, y - Y1, 0)) - 4.25
    gaps.append([ref, "reference_body", gap])
    for pad, (cx, cy, w, h, _) in padmap.items():
        if pad.startswith(ref + "."):
            gaps.append(
                [
                    pad,
                    "pad_box",
                    hypot(max(abs(cx - x) - w / 2, 0), max(abs(cy - y) - h / 2, 0))
                    - 4.25,
                ]
            )
assert min(g[2] for g in gaps) > 0
write("C28_fit.csv", "ref comparison nominal_centre_gap_mm", gaps)
with (root / "BOM_R10_review.csv").open(encoding="utf-8-sig") as file:
    items = {row[0]: row for row in csv.reader(file, delimiter=";")}
for ref, sku in {
    "C28": "C106559",
    "R12": "C2849238",
    "R16": "C351611",
    "VZ1": "C21714226",
}.items():
    assert items[ref][6] == "HOLD" and sku in items[ref][7]
