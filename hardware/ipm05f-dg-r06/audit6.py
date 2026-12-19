"""R06 offline design checks. Not a release or safety certification."""

from pathlib import Path
import math, csv, subprocess, os, json, itertools, tempfile
import xml.etree.ElementTree as ET

if not __debug__:
    raise SystemExit("Enable assertions")
r = Path(__file__).resolve().parent
c = r / "checks"
c.mkdir(exist_ok=True)


def write(name, data):
    with (c / name).open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f, delimiter=";", lineterminator="\n").writerows(data)


def run(*a):
    subprocess.run(
        [os.environ.get("KICAD_CLI", "kicad-cli"), *map(str, a)], check=True, cwd=r
    )


def cad(folder, stem):
    sch = Path(folder) / (stem + ".kicad_sch")
    pcb = sch.with_suffix(".kicad_pcb")
    for typ, cmd in [
        ("ERC", ["sch", "erc"]),
        ("DRC", ["pcb", "drc", "--schematic-parity"]),
    ]:
        f = c / (stem + "_" + typ + ".json")
        run(*cmd, "--format", "json", "-o", f, sch if typ == "ERC" else pcb)
        a = json.loads(f.read_text(encoding="utf-8"))
        assert not any(
            a.get(x) for x in ("schematic_parity", "violations", "unconnected_items")
        ), typ
        assert not any(s["violations"] for s in a.get("sheets", [])), typ
    with tempfile.TemporaryDirectory() as tmp:
        z = Path(tmp) / "nets.xml"
        run("sch", "export", "netlist", "--format", "kicadxml", "-o", z, sch)
        x = ET.parse(z)
        nodes = {
            t.get("ref") + "." + t.get("pin"): n.get("name").lstrip("/")
            for n in x.findall("nets/net")
            for t in n.findall("node")
        }
        components = {
            v.get("ref"): v.findtext("value") for v in x.findall("components/comp")
        }
        return nodes, components


a, p = cad("KiCad_R06", "IPM05F-DG")
n, f = cad("ISO06", "ISO06")
assert len(a) == 385 and len(p) == 129 and len(n) == 320 and len(f) == 52
for ref, v in {
    "C9": "1µ 16V",
    "R31": "470k 0.1% HV",
    "R34": "470k 0.1% HV",
    "C12": "100n 630V",
    "R46": "4k12 0.1%",
    "R35": "4k7 1%",
    "C38": "1n 5%",
    "C2": "680µ 450V TBD",
    "C36": "DNP",
}.items():
    assert p[ref] == v
for file in (r / "Standard_JSON").glob("*.json"):
    model = json.loads(file.read_text(encoding="utf-8-sig"))
    data = model["schematics"][0]["dataStr"] if "schematics" in model else model
    for ref in ["C9", "C12", "C2", "R35", "C38", "R46", "R31", "R34"]:
        assert (
            sum(
                v.startswith("LIB~")
                and "~" + ref + "~" in v
                and "~" + p[ref] + "~" in v
                for v in data["shape"]
            )
            == 1
        )
assert (n["R12.1"], n["R12.2"], f["R12"], a["R38.2"], p["R38"]) == (
    "H_BUS",
    "H_3V3",
    "39k 0.1%",
    "BUS_PA1",
    "22R",
)
assert f["U1"] == "UCC12050DVE" and f["U2"] == "ISO7710FDW" and f["U3"] == "ISO7760FDW"


def verify(adapter):
    hot = {"J11", "J12"}
    cold = {"J21", "J22"}
    for ref, s in adapter.items():
        if s.startswith("unconnected-"):
            continue
        prefix = ref.split(".")[0]
        if prefix in hot:
            assert s.startswith("H_")
        if prefix in cold:
            assert s.startswith("C_")
    for ref in f:
        levels = {
            v[:2]
            for key, v in adapter.items()
            if key.split(".")[0] == ref and not v.startswith("unconnected-")
        }
        assert levels <= {"C_", "H_"}
        if ref.startswith("U"):
            assert levels == {"C_", "H_"}
        else:
            assert len(levels) == 1
    for ref, expected in {
        "U1": "C_5V C_GND C_5V C_GND - C_GND C_GND C_GND H_GND H_GND H_GND H_GND H_GND H_3V3 H_GND H_GND",
        "U2": "H_GND - H_3V3 H_SD - - H_GND - C_GND - - - C_SD C_3V3 - C_GND",
        "U3": "C_3V3 C_UH C_UL C_VH C_VL C_WH C_WL C_GND H_GND H_WL H_WH H_VL H_VH H_UL H_UH H_3V3",
    }.items():
        for j, net in enumerate(expected.split(), 1):
            pin = adapter[ref + "." + str(j)]
            assert pin == net if net != "-" else pin.startswith("unconnected-")
    for j, s in enumerate(["IU", "IV", "IW", "BUS", "TEMP"], 4):
        assert f["U" + str(j)] == "AMC0311SDWV"
        assert [adapter["U%d.%d" % (j, t)] for t in range(1, 9)] == [
            "H_3V3",
            "H_" + ("TS" if j == 8 else s),
            "H_GND",
            "H_GND",
            "C_GND",
            "C_GND",
            "C_" + s,
            "C_3V3",
        ]
    for key, target in {
        "J11.16": "H_3V3",
        "J11.20": "H_GND",
        "J11.22": "H_GND",
        "J21.16": "C_3V3",
        "J21.18": "C_5V",
        "J21.20": "C_GND",
        "J21.22": "C_GND",
        "J12.14": "H_SD",
        "J22.13": "C_SD",
    }.items():
        assert adapter[key] == target
    for pin in ("J11.18", "J11.12", "J21.12", "J12.16", "J22.16", "J22.14"):
        assert adapter[pin].startswith("unconnected-")


verify(n)
for pin, value in [
    ("J21.20", "H_GND"),
    ("J11.18", "C_5V"),
    ("U2.13", "C_GND"),
    ("U3.2", "C_UL"),
    ("U4.7", "C_IV"),
    ("U1.13", "H_3V3"),
]:
    corrupt = n.copy()
    corrupt[pin] = value
    try:
        verify(corrupt)
    except AssertionError:
        pass
    else:
        raise ValueError(pin)
assert (
    a["U1.14"] == a["R59.1"] == "EM_STOP" and a["R59.2"] == a["CN10.14"] == "BRK_PA11"
)
assert a["D1.4"] == a["CN7.20"] == a["CN7.22"] == "GND"
connections = [["Power", "Net", "Hot", "Channel", "Cold", "MCU"]]
for i, h, pin, sig in [
    (2, "23", "PA8", "UH"),
    (2, "15", "PA7", "UL"),
    (2, "21", "PA9", "VH"),
    (1, "34", "PB0", "VL"),
    (2, "33", "PA10", "WH"),
    (2, "24", "PB1", "WL"),
    (1, "28", "PA0", "IU"),
    (1, "36", "PC1", "IV"),
    (1, "38", "PC0", "IW"),
    (1, "30", "PA1", "BUS"),
    (1, "35", "PC2", "TEMP"),
    (2, "14", "PA6", "SD"),
]:
    power = ("CN7." if i == 1 else "CN10.") + h
    hot = "J1%d." % i + h
    cold = "J2%d." % i + ("13" if sig == "SD" else h)
    assert n[hot] == "H_" + sig and n[cold] == "C_" + sig
    assert a[power] == (
        "BRK_PA11" if sig == "SD" else ("NTC" if sig == "TEMP" else sig) + "_" + pin
    )
    connections.append([power, a[power], hot, sig, cold, pin])
write("interface.csv", connections)
# Nominal screening. No claims on regenerative overvoltage or cooling qualification.
hv = [
    [
        "Vdc",
        "E_680u_J",
        "E_816u_J",
        "R31_V",
        "R31_mW",
        "ADC_bus_V",
        "low_V",
        "high_V",
        "t_20s_680u_divider_only",
    ]
]


def bus(v, u=3.3, lo=4120, hi=940000, pull=39000, rs=22):
    rt = hi * lo / (hi + lo)
    adc = ((rt + rs) * u + pull * v * lo / (hi + lo)) / (rt + rs + pull)
    node = (v / hi + u / (pull + rs)) / (1 / hi + 1 / lo + 1 / (pull + rs))
    return (adc, (v - node) / 2)


for vb in [0, 20, 300, 220 * 2**0.5, 230 * 2**0.5, 253 * 2**0.5, 400, 450]:
    div = 944120
    adc, vr = bus(vb)
    values = [
        bus(vb, u, lo, hi, r12, rs)[0]
        for u, lo, hi, r12, rs in itertools.product(
            [3.1, 3.5],
            [4115.88, 4124.12],
            [939060, 940940],
            [38961, 39039],
            [21.78, 22.22],
        )
    ]
    assert min(values) > 0.25 and max(values) < 2.25
    hv.append(
        [
            round(v, 5)
            for v in (
                vb,
                0.00034 * vb**2,
                0.000408 * vb**2,
                vr,
                vr**2 / 470,
                adc,
                min(values),
                max(values),
                0.00068 * div * math.log(vb / 20) if vb > 20 else 0,
            )
        ]
    )
write("bus.csv", hv)
print("BUS reference and slope", bus(0)[0], bus(1)[0] - bus(0)[0])
nt = [["C", "NTC_kOhm", "at_3V1", "at_3V3", "at_3V5"]]
for t in range(-40, 126, 5):
    R = 85 * math.exp(4092 * (1 / (273.15 + t) - 1 / 298.15))
    # 12k load on T2, R49 = 22 ohms then 100k series, 470k to H_3V3 and 130k to H_GND
    rt = 12 * R / (12 + R) + 100.022
    g = (12 / (12 + R) / rt + 1 / 470) / (1 / rt + 1 / 470 + 1 / 130)
    assert 0.25 < 3.1 * g and 3.5 * g < 2.25
    nt.append([t, round(R, 5)] + [round(v * g, 5) for v in (3.1, 3.3, 3.5)])
write("temperature.csv", nt)
# Scenario assumptions, no extrapolated guarantee of component maxima.
th = [
    [
        "Ipeak_A",
        "Vdc",
        "PWM_Hz",
        "E_scale",
        "Pcond_W",
        "Psw_W",
        "Ppkg_W",
        "Rsa_max_50C_95C_TIM1_K_W",
        "Tcase_Rsa6.78",
        "Tcase_Rsa4",
        "Tj_Rsa4_hotspot50pct",
        "Tcase_Rsa2.9",
        "Tj_Rsa2.9_hotspot50pct",
    ]
]
for peak, vb, freq, k in itertools.product(
    [0.8, 1.35], [325, 400], [16000, 20000], [1, 2]
):
    avg = peak * 2 / math.pi
    pc = 3 * avg * 1.5
    ps = 3 * freq * (197 + 84 + 21) * 1e-6 * (vb / 300) * avg / 7 * k
    pt = pc + ps + 0.25
    th.append(
        [
            round(u, 4)
            for u in (
                peak,
                vb,
                freq,
                k,
                pc,
                ps,
                pt,
                45 / pt - 1,
                50 + pt * 7.78,
                50 + pt * 5,
                50 + pt * 8,
                50 + pt * 3.9,
                50 + pt * 6.9,
            )
        ]
    )
write("thermal.csv", th)
print("Mapped all 12 channels, 6 bad variants rejected. Offline review only.")
print("Worst scenario", th[-1], "bus 400 V", hv[-2])
