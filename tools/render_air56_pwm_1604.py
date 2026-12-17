"""Render the offline report for the archived 16 December test."""

import json

import numpy as np
from audit_air56_pwm_1604 import OUT

data = json.loads((OUT / "archive_check.json").read_bytes())["archives"]
arr = np.genfromtxt(OUT / "compare_pwm.csv", skip_header=1, delimiter=",")
ramp = np.loadtxt(OUT / "ramp.csv", skiprows=1, delimiter=",")
colors = {"2510": "#b5690a", "1208": "#1466b8", "1604": "#008476"}


def graph(series, x1, x2, step, ticks, cols):
    def X(x):
        return 65 + (x - x1) * 800 / (x2 - x1)

    def Y(y):
        return 222 - (y - ticks[0]) * 200 / (ticks[-1] - ticks[0])

    svg = '<svg viewBox="0 0 910 260" role="img">'
    for v in ticks:
        svg += f'<path d="M65 {Y(v)}H865" stroke="#d7dee6"/><text x="54" y="{Y(v) + 5}" text-anchor="end">{v:g}</text>'
    for i in range(1 + round((x2 - x1) / step)):
        x = x1 + i * step
        svg += f'<path d="M{X(x)} 22V222" stroke="#e1e6ea"/><text x="{X(x)}" y="246" text-anchor="middle">{x:g}</text>'
    for k, t, y in series:
        pts = " ".join(f"{X(a):.2f},{Y(b):.2f}" for a, b in zip(t, y))
        svg += f'<polyline points="{pts}" stroke="{colors[k]}" stroke-width="2.4" fill="none"/>'
    return (
        svg
        + '</svg><div class="legend">'
        + "".join(f'<b style="color:{colors[k]}">{v}</b>' for k, v in cols.items())
        + "</div>"
    )


def pwm(line):
    def val(i):
        return (
            (arr[:, i] - arr[:, i + 1]) * 320 / 5312 if line else arr[:, i] * 100 / 5312
        )

    return graph(
        [(k, arr[:, 0], val(i)) for k, i in [("2510", 1), ("1604", 13)]],
        0,
        360,
        45,
        [-36, -24, -12, 0, 12, 24, 36] if line else [42, 46, 50, 54, 58],
        {"2510": "2510 · октябрь", "1604": "1604 · совпадает с 1204 и 1208"},
    )


def current(k):
    r = data[k]
    return graph(
        [(k, r["sample_times"], r["phase_u_A"])],
        3.1,
        4.9,
        0.2,
        [-0.6, -0.3, 0, 0.3, 0.6],
        {k: k + " · " + ("16 декабря" if k == "1604" else "12 декабря")},
    )


html = f"""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>АИР56Б2 · Сравнение ШИМ на 5 Гц</title>
<style>body{{margin:32px auto;padding:0 18px;font:16px/1.5 'Segoe UI',sans-serif;max-width:920px;color:#192f45;background:#f8fafc}}
header{{color:#245671;font-weight:600;letter-spacing:.08em}}h1{{line-height:1.15;font-size:clamp(24px,4vw,36px)}}h2{{font-size:20px;margin:0 0 9px}}p{{margin:8px 0 13px}}section{{padding:18px 22px;margin-top:18px;border:1px solid #d8e2eb;border-radius:13px;background:white;break-inside:avoid}}
svg{{display:block;width:100%;font-size:15px;fill:#415066}}.legend{{font-size:14px;display:flex;gap:22px;justify-content:center;flex-wrap:wrap}}summary{{cursor:pointer;font-weight:600;padding:12px 0;color:#155183}}th,td{{text-align:right;padding:9px;border-bottom:1px solid #d8e2eb}}th:first-child,td:first-child{{text-align:left}}table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}.tbl{{overflow:auto}}.note{{font-size:14px;color:#425870}}a{{color:#1466b8}}@media print{{body{{font-size:13px}}section{{border:0}}svg{{max-height:200px}}}}</style>
<header>АИР56Б2 · V/f · 5 Гц · 16.12.2026</header>
<h1>Расчёт ШИМ совпал с 1208, ток на 5 Гц почти исчез</h1>
<p>Прогон 1604 длился 5 с. Оператор не наблюдал движения и не слышал двигателя. Архив Nucleo подтверждает вращение заданного вектора напряжения, но не напряжение на обмотках. Энкодер был отключён.</p>
<section><h2>Заполнение канала U, % · электрический угол, °</h2>
<p>Эмуляция кода Nucleo при 320 В. Электрический период разбит на 3200 равных углов. В 2510 используются три синусоиды. В 1604 алгоритм добавляет одинаковое смещение ко всем трём фазам. Оно меняет форму заполнения, но сокращается в разности фаз.</p>
{pwm(False)}
<details open><summary>Расчётное напряжение U−V, В · электрический угол, °</summary>{pwm(True)}</details>
<p class="note">Значения восстановлены из CCR1–CCR3 без падений напряжения на ключах и мёртвого времени. Это расчёт, физической осциллограммы на выходе нет. В CSV поле CCR4 у 2510 пустое, поскольку сравниваемая функция этой версии записывает только CCR1–CCR3.</p>
<div class="tbl"><table><tr><th>Прошивка</th><th>Амплитуда задания фазы</th><th>Заполнение U</th><th>U−V, действующее</th></tr>
<tr><td>2510</td><td>20 В</td><td>43,73–56,23 %</td><td>24,44 В</td></tr>
<tr><td>1204 / 1208 / 1604</td><td>15 В</td><td>45,93–54,07 %</td><td>18,33 В</td></tr></table></div>
<p>На 2510 в двух пусках с подтверждённым вращением зафиксировано 0,424–0,436 А по показаниям RMS контроллера. Эти показания учитывают весь сигнал. Их нельзя напрямую сравнивать с одной гармоникой.</p></section>
<section><h2>Задание частоты, Гц · время регулятора, с</h2>
{graph([("1208", ramp[:, 0] / 1000, ramp[:, 1] / 1000), ("1604", ramp[:, 0] / 1000, ramp[:, 3] / 1000)], 0, 5, 0.5, [0, 1, 2, 3, 4, 5], {"1208": "1208 · 5 Гц с 1,000 с", "1604": "1604 · выход на 5 Гц за 2,942 с"})}
<p>В интервале 3,1–4,9 с обе прошивки уже вышли на задание. На шине 320 В эмуляция дала одинаковые CCR1–CCR4 во всех 3200 точках. Архивы реальных запусков содержат по восемь записей вектора в 3,100–3,275 с. В обоих случаях амплитуда около 15 В, направление поворота совпадает.</p></section>
<section><h2>Измеренный ток U, А · время от начала записи Nucleo, с</h2>
{current("1208")}{current("1604")}
<p>В таблице приведено действующее значение составляющей на 5 Гц, мА. Аппроксимация по 180 отсчётам на 9 периодах с учётом постоянного смещения. W восстановлена по U и V.</p>
<table><tr><th>Nucleo</th><th>U</th><th>V</th><th>W</th></tr>
<tr><td>1204</td><td>237,9</td><td>240,9</td><td>233,1</td></tr>
<tr><td>1208</td><td>253,2</td><td>254,3</td><td>245,7</td></tr>
<tr><td>1604</td><td>16,3</td><td>10,5</td><td>9,0</td></tr></table>
<p>По всем составляющим прореженной записи получено 254–265 мА на 1208 и 52–60 мА на 1604. Короткие пики до 1,22 А в отдельных окнах не означают устойчивый фазный ток. Прошивки используют номинальную шкалу АЦП.</p></section>
<section><h2>Что удалось исключить в модели</h2><p>Для каждого из трёх декабрьских образов проверено 180 входных наборов в шести секторах. Восстановление фазного тока из заданных кодов АЦП совпало во всех случаях. В модели без нагрузки и с идеальным инвертором 1208 и 1604 вышли примерно на 298 об/мин. Скорость получена в модели.</p>
<p>Проверки не охватывают уровни сигналов на разъёмах, питание драйвера, напряжение на обмотках и аналоговую часть измерителя. Точное место расхождения по этой записи не определить.</p>
<a href="compare_pwm.csv">Регистры таймера</a> · <a href="ramp.csv">Разгон</a> · <a href="replay.json">Результаты эмуляции</a> · <a href="archive_check.json">Проверка архивов</a></section></html>"""
(OUT / "comparison.html").write_text(html, encoding="utf-8")
