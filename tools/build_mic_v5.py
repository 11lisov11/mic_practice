"""Build the tracked correction of the v4 DOCX and refresh outline links."""
import csv
from pathlib import Path
from hashlib import sha256
import sys
import subprocess
import tempfile
import fitz
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter
import numpy as np
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm,Pt
from docx.enum.text import WD_ALIGN_PARAGRAPH

root=Path(__file__).resolve().parents[1]
src=root/"docs/dissertation_2_9_3/MIC_dissertation_v4.docx"
assert sha256(src.read_bytes()).hexdigest()=="3a9e0b67f918118774b57a4ac0aee54767e2b01e5a0e3433e6441a0e50eb4bcc"
data=Path(sys.argv[1]).resolve()/"research/mic_speed"
out=Path(sys.argv[2]).resolve()
out.mkdir(parents=True,exist_ok=True)
name="MIC_dissertation_v5"
def rows(rel):
    with (data/rel).open() as f:
        return list(csv.DictReader(f))
fresh=[r for r in rows("second/results.csv") if r["group"]=="fresh"]
assert len(fresh)==12 and all(r["result"]=="pass" and r["opposite"]=="0" for r in fresh)
assert round(np.mean([float(r['mae']) for r in fresh]),4)==.1080
assert round(min(float(r['min_signed']) for r in fresh),3)==1.835
assert sum(int(r['outside_10pct']) for r in fresh)==3729
paired=rows("paired.csv")
assert len(paired)==12 and sum(float(r["delta_mae"])>0 for r in paired)==3
assert sum(r["first_result"]=="fail" for r in paired)==2
assert sum(r["second_result"]=="pass" for r in paired)==12
old=np.genfromtxt(data/"../mic_validation/preflux_fixed_full.csv",delimiter=",",names=True)
new=np.genfromtxt(data/"second/paired.csv",delimiter=",",names=True)
fig,axes=plt.subplots(2,1,figsize=(7.1,4.95),layout="constrained")
for ax in axes:
    ax.spines[["top","right"]].set_visible(False)
    ax.grid(alpha=.25)
    for axis in [ax.xaxis,ax.yaxis]:
        axis.set_major_formatter(FuncFormatter(lambda v,pos:f"{v:g}".replace(".",",")))
    ax.set_ylabel("Скорость, рад/с")
    ax.axvline(.75,color="#777",ls=":",lw=1.2)
    ax.set_xlabel("Время, с")
ax=axes[0]
ax.plot(old["ms"]/1000,old["omega"],color="#933c1d",lw=1.15,label="Исходный контур")
ax.plot(new["end_s"],new["speed_rad_s"],color="#005381",lw=1.8,label="После калибровки")
ax.plot(new["end_s"],new["ref_rad_s"],color="#141414",ls="--",lw=1.1,label="Задание")
ax.set(xlim=(0,1.2),ylim=(-2.7,4.5))
ax.legend(loc="lower left",fontsize=9,ncol=3,bbox_to_anchor=(0,1.01),frameon=False)
ax=axes[1]
ax.axhspan(2.7,3.3,color="#c6ddd5",alpha=.5)
ax.plot(new["end_s"],new["estimate_rad_s"],color="#9a4e17",lw=1,label="Оценка")
ax.plot(new["end_s"],new["speed_rad_s"],color="#005381",lw=1.6,label="Модель объекта")
ax.axhline(3,color="#141414",ls="--",lw=1.1)
ax.set(xlim=(.6,1.2),ylim=(1.65,3.6))
ax.annotate("Наброс нагрузки",(.75,3.33),xytext=(.775,3.39),fontsize=9)
ax.legend(loc="lower right",frameon=False,fontsize=9)
fig.savefig(out/"MIC_speed_140200.png",dpi=230,bbox_inches="tight")
plt.close(fig)

doc=Document(src)
doc.core_properties.title="Асинхронный электропривод. Рабочая редакция № 5"
p=doc.paragraphs
def put(i,s):
    assert len(p[i].runs)==1, i
    p[i].runs[0].text=s

put(3,"Рабочая редакция № 5")
put(91,"Относительно задания 1,4 А переключение уменьшает среднюю мощность на 8,492 % за последние 0,5 с. В статье указано 8,4 %. При шаге Эйлера 1 мс выигрыш относительно постоянного задания 1,0 А составляет 0,00470 Вт. При шаге 125 мкс переключение уже требует на 0,02554 Вт больше. Знак малой разности зависит от шага интегрирования.")
put(233,"В расчётной реализации обе составляющие масштабируются в одной пропорции. Для нулевого задания принимается s = 1. При ненулевом векторе с компонентами d₀ и q₀ получаем")
eq=p[234]._p.find(qn("m:oMath"))
for x in list(eq):
    eq.remove(x)
r=OxmlElement("m:r")
pr=OxmlElement("m:rPr")
sty=OxmlElement("m:sty")
sty.set(qn("m:val"),"p")
pr.append(sty)
r.append(pr)
txt=OxmlElement("m:t")
txt.text="s = min{1, Iз / √(d₀² + q₀²)},    d = s d₀,    q = s q₀."
r.append(txt)
eq.append(r)
put(244,"Максимум модуля оценки восьмой ветви при переходе к одной координате снизился с 17 279,47 до 60,60 рад/с при исходном задании и с 99,91 до 58,32 рад/с при ограниченном. Регулятор получал оценку второй ветви. В десяти пусках причина отклонения осталась неопределённой. Даже при разрешённой смене ветви переключений не произошло.")
heading="4.6  Бездатчиковый пуск после калибровки"
put(254,heading)
p[40]._p.xpath('.//w:t')[0].text=heading
def para(text):
    return p[255].insert_paragraph_before(text,style="Normal")

para("Для проверки возможности движения по тому же заданию построен отдельный контур. На его вход поступают две фазные составляющие тока, заданная скорость и параметры предварительной калибровки. Наблюдатель использует историю команд преобразователя. Скорость объекта и внешний момент доступны только при моделировании движения и оценке результата.")
para("До пуска моделируется отдельный опыт без нагрузки с неподвижным ротором. По среднему отклику на разнополярные импульсы методом наименьших квадратов оцениваются суммарное сопротивление, приведённое сопротивление ротора, индуктивность намагничивания и амплитуда нелинейного падения напряжения. Значения индуктивностей рассеяния считаются известными. Первые 1,6 с исключены из обработки, затем использованы 40 с данных. Пуск начинается заново из состояния покоя при тех же параметрах.")
para("За первые 0,2 с пуска формируется поток вдоль неподвижной оси. Прогноз токов сверяется с измерениями. Далее расширенный фильтр Калмана оценивает два тока, две составляющие потока ротора, скорость и момент нагрузки. Прогноз состояния учитывает отдельные переключения ключей. Ковариация рассчитывается приближённо с постоянной матрицей линеаризации на периоде. Частота скольжения в регуляторе вычисляется по заданию поперечного тока.")
para("При периоде ШИМ 100 мкс центр выборки задан на отметке 20 мкс. Норма команды напряжения ограничена величиной 25 В для сохранения окна измерения. В модели заданы шум фазного тока 10 мА, шаг квантования 2 мА, разброс времени выборки до 0,2 мкс и вероятность пропуска 1 %. Изменены способ калибровки, наблюдатель, регулятор и выбор момента измерения. Вклад каждого изменения в общий результат по рисунку 4.3 выделить нельзя.")
q=para("")
q.alignment=WD_ALIGN_PARAGRAPH.CENTER
q.paragraph_format.first_line_indent=Cm(0)
q.paragraph_format.line_spacing=1.
q.paragraph_format.keep_with_next=True
q.add_run().add_picture(str(out/"MIC_speed_140200.png"),width=Cm(15.9))
cap=para("Рисунок 4.3 — Пуск 140200 и реакция на нагрузку 0,015 Н·м. Затенена полоса ±10 % от задания")
cap.paragraph_format.first_line_indent=Cm(0)
cap.alignment=WD_ALIGN_PARAGRAPH.CENTER
cap.paragraph_format.line_spacing=1.
cap.runs[0].font.size=Pt(12)
para("В опыте 140200 средняя абсолютная ошибка по концам 6000 тактов после разгона уменьшилась с 3,785 до 0,105 рад/с. Конечная скорость составила 2,895 рад/с. При использовании лишь первых 0,2 с для идентификации ошибка достигла 0,423 рад/с. При воспроизведении новых команд в уравнениях потокосцеплений статора и ротора максимальное расхождение скоростей составило 9,1·10⁻⁶ рад/с. Так проверено численное решение при одной физической модели.")
para("Пуск считался успешным, если после разгона скорость оставалась положительной, средняя абсолютная ошибка и отклонение средней скорости за последние 0,2 с от задания не превышали 0,30 рад/с, работа нагрузки была положительной и норма задания тока не превышала 1,25 А. Критерий допускает кратковременное отклонение больше 0,30 рад/с.")
para("При 200 периодах калибровочного сигнала по 0,2 с прошли проверку 10 из 12 пусков. Замена сигнала на 50 периодов по 0,8 с при прежней длительности опыта позволила пройти проверку во всех 12 повторах. В девяти парах ошибка уменьшилась, в трёх возросла. Эти повторы использованы при разработке.")
para("Все 12 новых пусков с разбросом параметров механики и независимыми помехами прошли проверку. Средняя абсолютная ошибка слежения составила 0,108 рад/с, ошибка оценивания скорости составила 0,104 рад/с. При включении нагрузки скорость падала до 1,835 рад/с. Вне полосы ±10 % оказались 3729 из 72 000 отсчётов. Средние скорости за последние 0,2 с лежали в диапазоне от 2,897 до 3,087 рад/с.")

para("Затем сопротивление обмотки изменили между калибровкой и пуском. В опыте 140200 уменьшение на 0,08 Ом привело к обратному вращению на 5401 из 6000 тактов. При этом проверка начального отклика токов допустила пуск. Следовательно, совпадения токов на этапе подготовки недостаточно для гарантии правильного направления.")
para("В дополнительном варианте к шести координатам фильтра добавлено суммарное сопротивление. На этапе прогноза оно постоянно, начальное стандартное отклонение принято равным 0,08 Ом. При коррекции изменение оценки определяется невязкой двух токов и взаимной ковариацией с сопротивлением. В этом же опыте ошибка снизилась с 4,249 до 0,104 рад/с, обратного вращения после разгона не было. Раздельно оценить сопротивления преобразователя и обмотки по этой поправке нельзя.")
held=[r for r in rows("tracking.csv") if r["group"]=="holdout"]
def group(drift,active):
    a=[r for r in held if bool(float(r["delta_rs_ohm"]))==drift and bool(float(r["sigma_rs"]))==active]
    assert len(a)==12 and len({r["seed"] for r in a})==12
    return a
def check(a,passes,mean):
    assert sum(r["result"]=="pass" for r in a)==passes
    assert round(np.mean([float(r["mae"]) for r in a]),3)==mean
check(group(True,False),0,2.074)
check(group(True,True),12,.141)
check(group(False,False),12,.123)
check(group(False,True),12,.142)
assert sum(float(r['mae'])>float(s['mae']) for r,s in zip(group(False,True),group(False,False)))==8
lp=rows("series_lp.csv")
assert len(lp)==176 and all(r['indistinguishable_lp']==r['indistinguishable_pair'] for r in lp)
put(204,p[204].text+" В 120 случаях основной сетки и 56 проверках на границе и вблизи неё критерий пары совпал с проверкой совместимости исходных линейных неравенств.")
para("На 12 новых реализациях помех оба наблюдателя проверены попарно. Каждой реализации сопоставили один сдвиг сопротивления из ряда ±0,02, ±0,04, …, ±0,12 Ом. Без коррекции ни один из 12 пусков со сдвигом не прошёл проверку, в четырёх возникло обратное вращение. С коррекцией прошли все 12. Средняя абсолютная ошибка снизилась с 2,074 до 0,141 рад/с. При повторе без сдвига оба варианта прошли проверку, но коррекция увеличила ошибку в восьми парах и в среднем с 0,123 до 0,142 рад/с.")
put(255,"При постоянном смещении вектора напряжения предварительная проверка отклонила пуск. Насыщение, нагрев и аппаратные задержки не проверены. В главе 5 потери рассчитаны при заданной скорости и идеальной ориентации поля.")
put(317,"В стендовом опыте необходимо сопоставить оценку с независимой записью скорости при изменении температуры обмотки. Для каждого пуска фиксируются направление, ошибка после разгона, минимум скорости при набросе нагрузки, токи и работа на валу. Отклонённые и неудачные пуски входят в статистику. Сравнение входных энергий допустимо лишь при сопоставимой работе и конечных состояниях.")
put(327,"3. В исходном контуре после преднамагничивания сохранялось обратное вращение. После отдельной калибровки в 12 контрольных пусках с заданием +3 рад/с средняя абсолютная ошибка составила 0,108 рад/с. При изменении сопротивления обмотки между калибровкой и пуском обратное вращение возникало вновь. Оценка суммарного сопротивления в замкнутом контуре исследована отдельно. Выводы ограничены расчётными режимами раздела 4.6.")
put(347,p[347].text.replace(", Хвостова О. В.",""))
assert 'Хвостова' in p[344].text and 'Хвостова' not in p[347].text
def render(folder):
    doc.save(folder/(name+".docx"))
    with tempfile.TemporaryDirectory() as profile:
        subprocess.run(["soffice","-env:UserInstallation="+Path(profile).as_uri(),"--headless",
                        "--convert-to","pdf","--outdir",str(folder),str(folder/(name+".docx"))],check=True)
    with fitz.open(folder/(name+".pdf")) as pdf:
        entries=pdf.get_toc()
        assert len(entries)==42
        assert all("�" not in page.get_text() for page in pdf)
        assert all(" ".join(title.split())==" ".join(p[11+j]._p.xpath(".//w:t")[0].text.split())
                   for j,(_,title,page) in enumerate(entries))
        return [v[2] for v in entries]
with tempfile.TemporaryDirectory() as tmp:
    pages=render(Path(tmp))
for j,num in enumerate(pages):
    p[11+j]._p.xpath(".//w:t")[-1].text=str(num)
assert render(out)==pages
with fitz.open(out/(name+".pdf")) as check:
    links=[k['page']+1 for k in sorted(check[1].get_links(),key=lambda z:z['from'].y0)]
    assert links==pages
    assert min(len(page.get_text().strip()) for page in check)>200
    print("pages",len(check),"outline",len(links),"tables",len(doc.tables),"chapter",pages[29])

