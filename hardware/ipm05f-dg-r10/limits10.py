"""Thermal and discharge screening only. No prediction of safe access times."""

import csv
from pathlib import Path
from math import sqrt, log, exp
from itertools import product

if not __debug__:
    raise RuntimeError("Enable assertions")
base = Path(__file__).resolve().parent
checks = base / "checks"


def read(path):
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.reader(f, delimiter=";"))[1:]


def save(name, rows):
    with (checks / name).open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f, delimiter=";", lineterminator="\n").writerows(rows)


pads = {r[0]: r[1] for r in read(checks / "Pads.csv")}
bom = {r[0]: r for r in read(base / "BOM_R10_review.csv")}


def validate(p):
    for i, (start, end, first, count) in enumerate(
        [
            ("GND", "VBUS", 64, 6),
            ("GND", "VBUS", 70, 6),
            ("L_FUSED", "AC_N", 76, 3),
            ("L_FUSED", "AC_N", 79, 3),
        ],
        1,
    ):
        nodes = [start] + [f"DIS{i}_{n}" for n in range(1, count)] + [end]
        for j in range(count):
            ref = "R" + str(first + j)
            assert [p[ref + ".2"], p[ref + ".1"]] == nodes[j : j + 2], ref
            assert bom[ref][-1] == (
                "CRCW251218K0FKEGHP" if first < 76 else "TNPV0805330KBEEA"
            )
        for net in nodes[1:-1]:
            assert list(p.values()).count(net) == 2


validate(pads)
for k in range(64, 82):
    try:
        validate({**pads, f"R{k}.1": "OPEN"})
    except AssertionError:
        pass
    else:
        raise AssertionError(k)

cases = [
    [
        "capacitor",
        "V0_V",
        "C_uF",
        "paths",
        "R_ohm",
        "energy_J",
        "to60_s",
        "to20_s",
        "V_at_60s",
    ]
]
for cap, volts, uf, r in [
    ("C2", [325, 400, 450], 680, 108000),
    ("C1", [253 * sqrt(2)], 0.33, 990000),
]:
    for v, n, high in product(volts, (2, 1), (False, True)):
        # +1% also used as a conservative bound for TNPV. X2 +20% is a scenario.
        c = uf * (1.2 if high else 1) * 1e-6
        R = r * (1.01 if high else 1) / n
        tau = R * c
        t60, t20 = [tau * log(v / u) for u in [60, 20]]
        assert abs(v * exp(-t20 / tau) - 20) < 1e-9
        cases.append(
            [cap]
            + [
                round(x, 6)
                for x in (v, c * 1e6, n, R, c * v * v / 2, t60, t20, v * exp(-60 / tau))
            ]
        )
assert 277 < cases[12][7] < 278
assert 109 < cases[5][7] < 111
save("discharge.csv", cases)
power = [
    [
        "chain",
        "volts_DC_or_rms",
        "shorted",
        "P_branch_W",
        "P_max_part_W",
        "V_max_part",
        "T_C",
        "P70_linear_screen_W",
        "screen",
    ]
]
for name, volts, n, r, pr in [
    ("C2", [325, 400, 450], 6, 18000, 1.5),
    ("C1", [253], 3, 330000, 0.20),
]:
    for v, short, T in product(volts, (0, 1), (70, 100, 125)):
        m = n - short
        vals = [
            (v * v * a / (a + (m - 1) * b) ** 2, v * a / (a + (m - 1) * b))
            for a, b in product((r * 0.99, r * 1.01), repeat=2)
        ]
        worst = max(q[0] for q in vals)
        limit = (
            pr * (155 - T) / 85
        )  # screening assumption only, requires qualified copper and cooling
        power.append(
            [
                name,
                v,
                short,
                round(v * v / (m * r), 4),
                round(worst, 4),
                round(max(q[1] for q in vals), 3),
                T,
                round(limit, 4),
                "REVIEW" if worst >= limit else "below",
            ]
        )
assert not any(r[-1] == "REVIEW" for r in power)
save("resistors.csv", power)
cold = [["V_rms", "Vpk", "Vpk_div_8ohm_A", "energy_816u_J", "note"]]
for v in (220, 230, 253):
    peak = v * sqrt(2)
    cold.append(
        [
            v,
            round(peak, 3),
            round(peak / 8, 3),
            round(0.000816 * v * v, 4),
            "25C cold estimate only",
        ]
    )
save("inrush.csv", cold)
# Backsolve the enclosure resistance budget. Shared ambient, extra losses swept separately.
heat = [
    [
        "Vdc",
        "Hz",
        "P_IPM_W",
        "P_DC_W",
        "P_X2_W",
        "other_W",
        "T_room_C",
        "T_inside_C",
        "R_box_max_K_W",
        "R_sink_max_K_W_at_case95",
    ]
]
for row in read(checks / "thermal.csv"):
    if row[0] != "1.35" or row[3] != "2":
        continue
    v, f, p = map(float, [row[1], row[2], row[6]])
    for other, room in product((0, 5, 10), (25, 40)):
        dc = v * v / 54000
        ac = 253**2 / 495000
        heat.append(
            [
                round(z, 4)
                for z in (
                    v,
                    f,
                    p,
                    dc,
                    ac,
                    other,
                    room,
                    50,
                    (50 - room) / (p + dc + ac + other),
                    45 / p - 1,
                )
            ]
        )
assert len(heat) == 25
save("case_budget.csv", heat)
print("4 strings, 18 broken variants rejected", cases[12], cold[-1], heat[-1])
