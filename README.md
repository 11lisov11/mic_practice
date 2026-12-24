# МИК · исследовательский стенд асинхронного привода

**Основной стенд на 24.12.2026** — две NUCLEO-G474RE, по одной на каждую заказанную IPM05F. Arduino Uno Q координирует работу и собирает данные. Первым планируется канал A. Совместная работа A+B пока рассматривается только в модели. Поставка и проверка комплектов не подтверждены.

[Состав и статус оборудования](docs/MIC_HARDWARE_STATUS_RU.md) · [Совместимость A и B](docs/NUCLEO_AB_COMPATIBILITY_RU.md) · [Задачи Codex](CODEX_TASKS_RU.md)

[Рукопись v5, PDF](docs/dissertation_2_9_3/MIC_dissertation_v5.pdf) · [Word](docs/dissertation_2_9_3/MIC_dissertation_v5.docx) · [Источники расчётов и сборка](docs/MIC_REVISION_V5_RU.md)

После отдельной калибровки режим +3 рад/с достигнут в моделировании. Проверка на стенде остаётся открытой. [Результаты по каждому пуску](https://github.com/11lisov11/mic_theory/blob/60f69a03f42b3524846a1336e70eb05cb992a9e0/research/mic_speed/tracking.csv)

[Экспериментальная проверка](docs/MIC_DEFENSE_RU.md) · [Архив v3](docs/dissertation_2_9_3/MIC_dissertation_v3.pdf) · [План на месяц](docs/MIC_MONTH_CURRENT_RU.md)

## Прежняя сборка и результаты

Плата NUCLEO-G431RB выбыла из состава стенда. Её прошивка сохранена только в архиве. STEVAL-IPM15B исключена после сообщения о КЗ. Описание и версии ниже относятся к прежнему стенду.

МИК управляет двигателем АИР56Б2 (250 Вт), записывает фазные токи и события защит, позволяет сравнивать скалярное управление V/f и бездатчиковое FOC. Второй контур использует сервопривод HLTNC T3D для чтения положения вала и подготовки опытов с нагрузкой.

```text
Браузер ─ Wi-Fi ─ Uno Q ─ UART 921600 ─ Nucleo-G431RB ─ IHM09M2 / STEVAL-IPM15B ─ АИР56Б2
ПК ─ изолированный USB–RS-485 ─ HLTNC T3D ─ сервомотор с абсолютным энкодером
ПК ─ USB ─ BSMCE04U со штатной прошивкой ─ сигнал разрешения T3D
```

Uno Q публикует телеметрию АИР и обслуживает веб-панель. Nucleo управляет ШИМ, измеряет токи и обрабатывает защиты. Панель на ПК сопоставляет по времени данные Uno Q и T3D. Угол и обороты T3D поступают по Modbus RTU. Программа сохраняет совместную запись в CSV и JSONL.

## Что проверено на прежней сборке и на ПК

| Условия | Результат |
| --- | --- |
| АИР, платы на USB, ШИМ выключен | Образы выпуска 2111/2112 ранее сверили чтением обратно. Максимум за 64 замера DWT составил 3822 из 4000 тактов. |
| АИР, силовые опыты | В опубликованном прогоне V/f токовая защита остановила привод через 303 мс. В отдельном опыте LSO-FOC ток намагничивания не достиг диапазона перехода в RUN. Стабильный разгон FOC до 50 Гц остаётся целью стенда. |
| T3D отдельно | Оператор подтвердил вращение через DrufelCNC. Калибровка угла на общем валу и совместный прогон с измерением нагрузки остаются открытыми задачами. |
| ПК и модель | Воспроизводятся блокировки пуска, декодирование телеметрии, сценарии Modbus и профили нагрузки. Сравнение алгоритмов управления в модели требует отдельной проверки на стенде. |

[Текущее состояние и версии](CURRENT_BENCH_STATUS_RU.md) · [Журнал проверок 2111/2112](docs/bench-validation.md) · [Архив результатов](docs/archive.md)

## Структура репозитория

| Путь | Содержимое |
| --- | --- |
| [`firmware/nucleo/`](firmware/nucleo/) | Архивная сборка STM32G431, MCSDK, ШИМ, АЦП и защита Break |
| [`UNOQ_MOTOR/`](UNOQ_MOTOR/) · [`web_hmi/`](web_hmi/) | Прошивка Uno Q, UART, RPC, веб-панель |
| [`load_bench/`](load_bench/) | Панель T3D, чтение энкодера, профили нагрузки и симулятор |
| [`tools/`](tools/) · [`tests/`](tests/) | Сборка и диагностика, регрессии на ПК |
| [`hardware/`](hardware/) · [`docs/`](docs/) | Схемы, протоколы и руководства |
| [`research/`](research/) · [`output/pvrve_2026/data/`](output/pvrve_2026/data/) | Модели, методики и компактные данные исследования |

## Проверки на ПК

Для регрессий установите Python 3.12, компилятор `g++` с поддержкой C++17 и Node.js 20 или новее. Команды запускаются из корня репозитория. Тесты подставляют имитацию связи с платами.

```sh
python -m pip install "pytest>=9" msgpack -r requirements-load-bench.txt
python -m pytest -q tests/test_t3d_observe.py tests/test_t3d_load_bench.py tests/test_red_board_load.py tests/test_t3d_stepdir_check.py tests/test_air56_hmi_transaction.py tests/test_air56_release_guard.py tests/test_air56_break_adc.py tests/test_air56_idle_watch.py tests/test_mcsdk_clear_ack.py tests/test_air56_operator_hmi.py tests/test_air56_vf_scurve.py
python -m load_bench simulate --profile step --out build/t3d-demo
```

Симулятор сохраняет результаты опыта в новый каталог. Для повторного запуска укажите другой путь. Сборку прошивок на ПК описывает [руководство сборки](docs/build.md).

## Руководства и исследования

- [Настройка T3D, чтение энкодера и запись обоих каналов](load_bench/READ_ME_RU.txt) · [руководства производителя](docs/vendor/HLTNC_T3D/)
- [Контракт UART между Uno Q и Nucleo](docs/UNOQ_MCSDK_UART_CONTRACT_RU.md) · [веб-панель Uno Q](web_hmi/README.md)
- [Опубликованные образы 2111/2112](https://github.com/11lisov11/mic_practice/releases/tag/v0.2.0-bench.1) · [кандидат LSO-FOC 2319/2320](https://github.com/11lisov11/mic_practice/releases/tag/v0.2.0-lso.1)
- [Протокол экспериментальной проверки АИР56Б2](docs/experiments/AIR56B2_PREREGISTRATION_RU.md) · [репозиторий моделирования](https://github.com/11lisov11/mic_theory) · [данные серии SNH-PWM](output/pvrve_2026/data/README_RU.txt)
- [Цитирование](CITATION.cff) · [происхождение компонентов](NOTICE.md)
