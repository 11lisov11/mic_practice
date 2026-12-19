"""Dimensioned envelope comparison. Uses the same candidate parts on both layouts."""

from pathlib import Path
import csv

root = Path(__file__).resolve().parent


def read(path):
    with path.open(encoding="utf-8-sig") as f:
        return {
            r[0]: list(map(float, r[2:4]))
            for r in list(csv.reader(f, delimiter=";"))[1:]
        }


old, new = read(root / "Reference/Pads_R07.csv"), read(root / "checks/Pads.csv")
parts = {
    "C1": (8.5, 13.5),
    "RV1": (9, 5.7),
    "F1": (8.5, 4),
    "J1": (9.09, 10.13),
    "L1": (16, 11),
    "D1": (5.7, 19.66),
    "C28": (8, 8.09),
    "L5": (7, 7),
}
out = [
    '<svg xmlns="http://www.w3.org/2000/svg" width="1180" height="618" viewBox="0 0 1180 618"><rect width="1180" height="618" fill="#f3f6fa"/><g font-family="Segoe UI,Arial,sans-serif" fill="#1d374d">'
]


def label(x, y, s, px, mid=False):
    anchor = "middle" if mid else "start"
    out.append(
        f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{px}" font-weight="600">{s}</text>'
    )


label(42, 43, "МИК   /   Сетевой вход   •   Проверка корпусов по координатам KiCad", 25)
for n, pads in enumerate((old, new)):
    left = 30 + 570 * n
    out.append(
        f'<rect x="{left}" y="67" width="550" height="462" rx="14" fill="white"/>'
    )
    label(
        left + 20,
        102,
        ["R07   /   Габариты новых деталей", "R08   /   После переноса"][n],
        20,
    )
    scale = 11.6
    for part, (w, d) in parts.items():
        pts = [v for k, v in pads.items() if k.split(".")[0] == part]
        cx, cy = [sum(v) / len(v) for v in zip(*pts)]
        if part == "J1":
            cx += 0.369
        X = lambda x: left + 25 + (x - 33) * scale
        Y = lambda y: 127 + (y - 84) * scale
        x, y = X(cx), Y(cy)
        if part == "RV1" and n == 0:
            w, d = d, w
        bg = (
            "#e8eef4"
            if part not in ["C1", "F1", "RV1"]
            else "#b1e2db"
            if n
            else "#f7ba9b"
        )
        out.append(
            f'<rect x="{x - scale * w / 2}" y="{y - scale * d / 2}" width="{w * scale}" height="{d * scale}" fill="{bg}" fill-opacity="0.84" stroke="#607788" stroke-width="1.25"/>'
        )
        for x0, y0 in pts:
            out.append(
                f'<circle cx="{X(x0)}" cy="{Y(y0)}" r="4.3" fill="white" stroke="#415d73" stroke-width="1.4"/>'
            )
        label(x, y + 5, part, 14, True)
    if n == 0:
        out.append(
            f'<rect x="{X(63.196 - 2.85)}" y="{Y(104.553 - 4.5)}" width="{scale * 2.045}" height="{9 * scale}" fill="#b02032" opacity=".8"/>'
        )
    else:
        x = X(64.5)
        out.append(
            f'<path d="M{x} {Y(93.6)}h18m-9 0v{2.55 * scale}m-9 0h18" stroke="#216959" stroke-width="2" fill="none"/>'
        )
        label(x + 22, Y(95.35), "2,55", 14)
    label(
        left + 20,
        509,
        [
            "C1 и RV1 перекрываются на 2,045 мм",
            "Зазор между C1 и RV1 составляет 2,55 мм",
        ][n],
        17,
    )
label(
    42,
    564,
    "Максимальные габариты C1 и RV1. Для L1 показан вариант 16 × 11 мм. Контакты обозначены условно.",
    17,
)
label(
    42,
    593,
    "Проекция корпусов на плату. Не использовать как шаблон сверления или подтверждение изоляции.",
    16,
)
out.append("</g></svg>")
(root / "Input_R08.svg").write_text("\n".join(out) + "\n", encoding="utf8")
