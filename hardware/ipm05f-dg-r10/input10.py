"""Input net invariants, envelope fits and idealized transient screens. No HW IO."""

from pathlib import Path
import math, csv, itertools, json

if not __debug__:
    raise SystemExit("Assertions required")
base = Path(__file__).resolve().parent
c = base / "checks"


def load(path):
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.reader(f, delimiter=";"))[1:]


def save(name, lines):
    with (c / name).open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f, delimiter=";", lineterminator="\n").writerows(lines)


def pads(path):
    rows = load(path)
    assert len(rows) == 421
    return {row[0]: row[1:] for row in rows}


a = pads(base / "Reference/Pads_R07.csv")
b = pads(c / "Pads.csv")
changes = {
    "J1.1",
    "J1.2",
    "J2.1",
    "J2.2",
    "J2.3",
    "C1.1",
    "C1.2",
    "F1.1",
    "F1.2",
    "RV1.1",
    "RV1.2",
}


def validate(board):
    assert set(board) == set(a) and len(board) == 421
    assert {k for k in a if a[k] != board[k]} == changes
    assert all(board[k][0] == a[k][0] for k in a)
    for equal in (
        "J1.1 F1.1",
        "F1.2 C1.1 RV1.2 L1.2",
        "J1.2 C1.2 RV1.1 L1.3",
        "L1.1 D1.2",
        "L1.4 D1.3",
        "D1.1 R1.2",
        "R1.1 C2.1 U1.24 U3.13",
        "D1.4 C2.2 C28.2 D3.A",
        "D3.K L5.1 U3.1",
        "L5.2 C28.1 U1.13",
    ):
        assert len({board[k][0] for k in equal.split()}) == 1
    assert (
        len(
            {
                board[k][0]
                for k in "J1.1 J1.2 F1.2 D1.1 D1.2 D1.3 D1.4 C2.1 L5.1 L5.2".split()
            }
        )
        == 10
    )
    assert board["U3.6"][0].startswith("unconnected-")
    for ref, step, drill in [("RV1", 5, 1.8), ("C1", 10, 1.25), ("F1", 5.08, 1)]:
        pair = [list(map(float, board[ref + "." + k][1:])) for k in "12"]
        assert math.isclose(math.dist(pair[0][:2], pair[1][:2]), step)
        for v in pair:
            assert v[-1] == drill and min(v[2], v[3]) - drill >= 0.64


validate(b)
for k in [
    "C1.1",
    "F1.1",
    "RV1.2",
    "L1.3",
    "D1.3",
    "U3.6",
    "U1.14",
    "U1.15",
    "R1.1",
    "L5.1",
]:
    try:
        validate({**b, k: ["OPEN"] + b[k][1:]})
    except AssertionError:
        pass
    else:
        raise AssertionError(k)
save(
    "changes.csv",
    [["pin", "net", "old_x", "old_y", "old_drill", "new_x", "new_y", "new_drill"]]
    + [
        [k, b[k][0], *a[k][1:3], a[k][-1], *b[k][1:3], b[k][-1]]
        for k in sorted(changes)
    ],
)
dist = load(c / "Distances.csv")
for first, second, lower in [
    ("AC_N", "L_FUSED", 2.15),
    ("AC_N", "Net-(J1-L)", 2.05),
    ("Net-(J1-L)", "L_FUSED", 2.53),
]:
    score = min(float(v[3]) for v in dist if set(v[1:3]) == {first, second})
    print("CAD:", first, second, score)
    assert score >= lower


def centre(ref, index):
    holes = [row for key, row in b.items() if key.startswith(ref + ".")]
    assert len(holes) == (4 if ref == "L1" else 2)
    return sum(float(row[index]) for row in holes) / len(holes)


def cx(ref):
    return centre(ref, 1)


def cy(ref):
    return centre(ref, 2)


assert (round(cx("L1"), 3), round(cy("L1"), 3)) == (48.184, 105.036)
bounds = json.loads((base / "Reference/bounds.json").read_text())
fits = [
    ["L1 x mm", "L1 y mm", "C1 gap x mm", "D1 gap x mm", "L5 gap y mm", "R1 gap y mm"]
]
for w, h in [(11, 16), (16, 11)]:
    # Bounding box centered at the mean lead positions. Both orientations are scenarios only.
    margins = [
        cx("C1") - 4.25 - cx("L1") - w / 2,
        cx("L1") - w / 2 - bounds["D1"][3],
        cy("L1") - h / 2 - bounds["L5"][4],
        cy("R1") - 3.5 - cy("L1") - h / 2,
    ]
    assert min(margins) > 0.70
    fits.append([w, h] + [round(x, 4) for x in margins])
save("L1_fit.csv", fits)
# Ideal 15 V buck in continuous / discontinuous steady state.
# DCM pulse is set by energy balance: Iout = Ipk^2*L*f/(2*Vo*(1-Vo/Vi)).
buck = [
    [
        "Vin_V",
        "uH",
        "kHz",
        "load_mA",
        "mode",
        "CCM_boundary_mA",
        "Ipk_mA",
        "Irms_mA",
        "t_on_ns",
        "Pcu_mW_at_2.28ohm",
        "review",
    ]
]
for v, L, f, mA in itertools.product(
    (300, 325, 358, 400),
    (800, 1000, 1200),
    (54, 60, 66),
    (10, 25, 50, 75, 100, 125, 150, 200, 250),
):
    io = mA / 1000
    ripple = 15 * (1 - 15 / v) / (L * 1e-6 * f * 1e3)
    if 2 * io < ripple:
        mode = "DCM"
        peak = math.sqrt(2 * io * ripple)
        duty = peak / ripple
        rms = peak * math.sqrt(duty / 3)
        on = L * 1e-6 * peak / (v - 15)
        assert abs(peak * duty / 2 - io) < 1e-9 and 0 < duty < 1
    else:
        mode = "CCM"
        peak = io + ripple / 2
        rms = math.hypot(io, ripple / math.sqrt(12))
        on = 15 / (v * f * 1e3)
    assert peak >= rms >= io
    warnings = ["check_Isat_and_voltage"]
    if on < 450e-9:
        warnings.append("pulse_under_450ns")
    if rms > 0.25:
        warnings.append("rms_over_250mA")
    buck.append(
        [v, L, f, mA, mode]
        + [
            round(x, 4)
            for x in (500 * ripple, peak * 1000, rms * 1000, on * 1e9, rms * rms * 2280)
        ]
        + [",".join(warnings)]
    )
assert len(buck) == 325
save("buck15.csv", buck)
# First positive mains peak, static R, zero initial DC voltage, ideal bridge. No fault-current prediction.
cold = [["R_ohm", "Vac_rms", "C_uF", "I0_A", "tau_ms", "I2t_A2s", "stored_J"]]
for R, V, C in itertools.product((8, 10, 12), (220, 230, 253), (544, 680, 816)):
    v = V * math.sqrt(2)
    tau = R * C * 1e-6
    current = v / R
    energy = 0.5 * C * 1e-6 * v * v
    assert math.isclose(current**2 * tau / 2, energy / R)
    cold.append(
        [R, V, C] + [round(x, 5) for x in (current, 1000 * tau, energy / R, energy)]
    )
save("cold_step.csv", cold)
print(
    "All 421 pad assignments match. 11 pads changed vs R07. 10 mutations rejected. 324 buck and 27 cold cases."
)
