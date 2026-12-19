"""Reproduce the R06 power card from the immutable R05 design. No board I/O."""

import csv, json, shutil, re
from pathlib import Path

out = Path(__file__).resolve().parent
src = out.parent / "ipm05f-dg"
base = "IPM05F-DG"
old = src / "KiCad_R05"
new = out / "KiCad_R06"


def read(p):
    return p.read_text(encoding="utf-8-sig")


def write(p, v):
    p.write_text(v, encoding="utf-8", newline="\n")


def rows(p):
    return list(csv.reader(read(p).splitlines(), delimiter=";"))


def save(p, a):
    with p.open("w", encoding="utf-8-sig", newline="") as h:
        csv.writer(h, delimiter=";", lineterminator="\n").writerows(a)


changes = {
    "R31": (
        "470k 0.1% HV",
        "Vishay TNPV0805470KBEEA, 450 В, 0,2 Вт при 70 °C. Проверить импульсы и нагрев.",
    ),
    "R46": ("4k12 0.1%", "Масштаб BUS изменён. Только с адаптером R06."),
    "C9": (
        "1µ 16V",
        "X7R. Пересчитать реальную ёмкость за L2 и проверить резонанс при пуске.",
    ),
    "C12": (
        "100n 630V",
        "TDK C4532X7R2J104K230KA. Нужна проверка DC bias и импульсного режима.",
    ),
    "C2": (
        "680µ 450V TBD",
        "Не ставить snap-in в отверстия 1,30 мм. Требуются артикул, сверловка и проверка корпуса.",
    ),
    "R35": (
        "4k7 1%",
        "Для нагрузки 33 кОм на входе SD изолятора. Проверить фронты на стенде.",
    ),
    "C38": (
        "1n 5%",
        "C0G. Совместно с R35 и 33 кОм адаптера. Проверить SD и время защиты.",
    ),
}
changes["R34"] = changes["R31"]


def reserved(s):
    for k in ["J3", "J4"]:
        s = s.replace(
            '(dnp no) (property "Reference" "' + k + '"',
            '(dnp yes) (property "Reference" "' + k + '"',
        )
        s = re.sub(
            r'("Reference" "' + k + r'".{0,2200}?)\(attr through_hole\)',
            r"\1(attr through_hole dnp exclude_from_pos_files)",
            s,
            flags=re.S,
        )
    return s


def titles(s):
    for a, b in [
        ("РЕДАКЦИЯ  02", "РЕДАКЦИЯ  06"),
        (
            "Схема разработчика с уточнением L5     /     NUCLEO-G431RB, Uno Q и программатор остаются внешними",
            "Устанавливать только с ISO06. Прямая стыковка с Nucleo запрещена. Все контакты платы относятся к сети.",
        ),
        ("7,5 / 947,5 = 0,007916", "4,12 / 944,12 + смещение ISO06"),
        (
            "Линия U1.14 выведена на CN10-14 и CN10-16. В проекте STEVAL используется PA6.",
            "U1.14 через R59 и CN10-14 идёт на ISO06. Возврат через изолятор на PA6.",
        ),
        (
            "Интерфейс Morpho    /    внешняя NUCLEO-G431RB",
            "Разъёмы HOT    /    только для ISO06",
        ),
        (
            "09    Разъём датчиков и резервные сигналы",
            "09    Резерв. J3 и J4 не устанавливать",
        ),
    ]:
        s = s.replace(a, b)
    return s


if __name__ == "__main__":
    assert not new.exists(), "Generate only in a clean destination"
    shutil.copytree(old, new)
    tb = rows(src / "BOM_R05_review.csv")
    refs = {row[0]: row[1] for row in tb[1:]}
    for f in [new / (base + ".kicad_sch"), new / (base + ".kicad_pcb")]:
        s = read(f).replace('(rev "05")', '(rev "06")').replace("R05", "R06")
        for ref, (v, _) in changes.items():
            pat = (
                r'(\(property "Reference" "'
                + ref
                + r'".{0,450}?\(property "Value" ")'
                + re.escape(refs[ref])
                + '"'
            )
            s, n = re.subn(pat, lambda m: m[1] + v + '"', s, flags=re.S)
            assert n == 1, ref
        write(f, reserved(titles(s)))
    tb[0][1] = "Проект R06"
    for data, target in [
        (tb, out / "BOM_R06_review.csv"),
        (rows(old / "Parts_RU.csv"), new / "Parts_RU.csv"),
    ]:
        for row in data[1:]:
            if row[0] in ["J3", "J4"] and data is tb:
                row[-1] = "DNP"
            if row[0] in changes:
                row[1], row[5] = changes[row[0]]
            if row[0] in ["J3", "J4"]:
                row[5] = "Не монтировать. Резерв HOT, питание +5 отсутствует."
            if row[0] in ["CN7", "CN10"]:
                row[5] = "Только HOT через ISO06. Прямая установка Nucleo запрещена."
        save(target, data)
    e = out / "Standard_JSON"
    e.mkdir(exist_ok=True)
    for f in (src / e.name).glob("*.json"):
        data = json.loads(titles(read(f).replace("R05", "R06")))
        a = data["schematics"][0]["dataStr"] if "schematics" in data else data
        for ref, (v, _) in changes.items():
            key = "~" + refs[ref] + "~"
            ids = [
                i
                for i, line in enumerate(a["shape"])
                if line.startswith("LIB~") and "~" + ref + "~" in line and key in line
            ]
            assert len(ids) == 1, (ref, ids)
            a["shape"][ids[0]] = a["shape"][ids[0]].replace(key, "~" + v + "~")
        write(e / f.name, json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    write(
        out / "verify_power.py",
        read(src / "verify.py").replace("R05", "R06").replace("r05", "r06"),
    )
    print("R06 power card generated", len(tb) - 1)
