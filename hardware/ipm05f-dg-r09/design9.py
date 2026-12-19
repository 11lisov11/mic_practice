"""Reproduce the candidate from sibling R08. Only generate in an empty CAD directory."""

import csv, shutil
from pathlib import Path

base = Path(__file__).resolve().parent
src = base.with_name("ipm05f-dg-r08")


def build():
    cad = base / "KiCad_R09"
    bom = base / "BOM_R09_review.csv"
    if cad.exists() or bom.exists():
        raise FileExistsError("Keep the existing project. Run in a new directory.")
    shutil.copytree(src / "KiCad_R08", cad)
    for path in [
        cad / "IPM05F-DG.kicad_sch",
        cad / "IPM05F-DG.kicad_pcb",
        *cad.rglob("0805_R12.kicad_mod"),
    ]:
        txt = path.read_text("utf8")
        if txt.count('(property "Value" "51k"') != 1 or '"Reference" "R12"' not in txt:
            raise ValueError(path)
        txt = (
            txt.replace('(property "Value" "51k"', '(property "Value" "45k3"')
            .replace("R08", "R09")
            .replace('(rev "08")', '(rev "09")')
            .replace("РЕДАКЦИЯ  08", "РЕДАКЦИЯ  09")
        )
        path.write_text(txt, encoding="utf8", newline="\n")
    with (src / "BOM_R08_review.csv").open(encoding="utf-8-sig") as h:
        rows = list(csv.reader(h, delimiter=";"))
    rows[0][1] = "R09"
    for row in rows:
        if row[0] == "R12":
            row[1] = "45k3"
            row[5:] = [
                "Вариант 45,3 кОм ±0,1%, 130 мВт. Верхнее плечо FB. Согласовать с R16 и VZ1.",
                "HOLD",
                "RESI PTFR0805B45K3P9 C2849238",
            ]
        if row[0] == "R16":
            row[5:] = [
                "13 кОм ±0,1%, 130 мВт. Нижнее плечо FB. Проверить разброс и температурный дрейф.",
                "HOLD",
                "RESI PTFR0805B13K0N9 C351611",
            ]
        if row[0] == "C28":
            row[7] = "AiSHi ERJ1HM101F12OT C106559"
        if row[0] == "VZ1":
            row[4] = "TP4148_VZ1, сверить SOD-123"

            row[5:] = [
                "Кандидат без подтверждённой посадки и ВАХ. Нужны ток в рабочем режиме, динамическое напряжение и допустимая мощность с учётом нагрева.",
                "HOLD",
                "CBI BZT52B15 C21714226",
            ]
    with bom.open("x", encoding="utf-8-sig", newline="") as h:
        csv.writer(h, delimiter=";", lineterminator="\n").writerows(rows)


if __name__ == "__main__":
    build()
