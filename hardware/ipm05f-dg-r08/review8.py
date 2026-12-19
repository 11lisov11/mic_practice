"""Run from any directory. Only reads local designs and regenerates check reports and fit GLB."""

import os, sys, subprocess, re, json, csv
from pathlib import Path

root = Path(__file__).resolve().parent
if not __debug__:
    raise SystemExit("Do not disable assertions")


def run(script, exe=sys.executable):
    subprocess.run([exe, "-B", script], cwd=root, check=True)


for f in (
    "verify8.py",
    "audit8.py",
    "limits8.py",
    "test_model8.py",
    "fit8.py",
    "input8.py",
    "compare8.py",
):
    run(f)
if os.getenv("KICAD_PYTHON"):
    run("inspect6.py", os.environ["KICAD_PYTHON"])
else:
    print("SKIP: set KICAD_PYTHON to refresh ISO06 copper check")
for name in ("IPM05F-DG", "ISO06"):
    for check in ("ERC", "DRC"):
        d = json.loads(
            (root / "checks" / f"{name}_{check}.json").read_text(encoding="utf-8-sig")
        )
        if check == "ERC":
            assert d["sheets"] and not any(s["violations"] for s in d["sheets"])
        else:
            assert not any(
                d[l] for l in ("schematic_parity", "unconnected_items", "violations")
            )
cad = root / "KiCad_R08"
pcb = (cad / "IPM05F-DG.kicad_pcb").read_text(encoding="utf8")
models = re.findall(r'\(model\s+"\$\{KIPRJMOD\}/([^"]+)"', pcb)
assert len(models) == 147 and all((cad / m).is_file() for m in models), len(models)
for kind, expected in (("R_2512", "18k 1.5W"), ("R_0805_HV", "330k HV")):
    assert expected in (cad / "MIC_R02.pretty" / (kind + ".kicad_mod")).read_text(
        encoding="utf8"
    )
with (root / "BOM_R08_review.csv").open(encoding="utf-8-sig") as h:
    rows = list(csv.reader(h, delimiter=";"))[1:]
assert len(rows) == len({r[0] for r in rows}) == 147
assert {r[0] for r in rows if r[6] == "HOLD"} == {
    "C1",
    "F1",
    "D1",
    "J1",
    "J2",
    "RV1",
    "L1",
    "L5",
    "C28",
}
print("R08 offline review complete. Nine BOM holds. Manufacturing blocked.")
