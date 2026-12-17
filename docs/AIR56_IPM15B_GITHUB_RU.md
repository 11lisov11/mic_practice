# АИР56Б2 и STEVAL-IPM15B. Сравнение прошивки 1512 с открытыми проектами

16 декабря 2026 года. Поиск по GitHub, документации и форуму ST. Проверены исходники, история коммитов и Issues двух проектов novaksta. Чужой код не запускался. Результаты по нашему стенду взяты из архивов.

## Совпадение оборудования и алгоритмов

[ST в руководстве по MCSDK 6.4.2](https://wiki.st.com/stm32mcu/wiki/STM32_MC_ACIM) описывает оба примера для NUCLEO-G431RB, X-NUCLEO-IHM09M1 или M2 и STEVAL-IPM15B. В проектах novaksta стоит MCSDK 6.3.2. Несмотря на IPM20B в именах файлов, в обоих проектах параметр `M1_POWERBOARD_NAME` указывает STEVAL-IPM15B. Соответствие конкретной разводки переходника пользователя в этих репозиториях не документировано.

| Проект | Что подтверждает исходный код |
|---|---|
| [Скалярный V/f без обратной связи](https://github.com/novaksta/ACIM-NUCLEOG431RB-IPM15B-VF_OL) | [Модель платы](https://github.com/novaksta/ACIM-NUCLEOG431RB-IPM15B-VF_OL/blob/a42d1cf54d02c1f0f0834062866261afafc80661/out-ACIM-NUCLEOG431RB-IPM20B-VF_OL.ioc#L339), [вызов ACIM_VF_Controller](https://github.com/novaksta/ACIM-NUCLEOG431RB-IPM15B-VF_OL/blob/a42d1cf54d02c1f0f0834062866261afafc80661/Src/mc_tasks.c#L515), [двигатель на 157 Гц](https://github.com/novaksta/ACIM-NUCLEOG431RB-IPM15B-VF_OL/blob/a42d1cf54d02c1f0f0834062866261afafc80661/Inc/acim_motor_parameters.h#L71). |
| [Бездатчиковый LSO-FOC](https://github.com/novaksta/ACIM-NUCLEOG431RB-IPM15B-LSO_FOC) | [Модель платы](https://github.com/novaksta/ACIM-NUCLEOG431RB-IPM15B-LSO_FOC/blob/30b9f517393a3f22f519e19c18fa9e29bbd12b4a/ACIM-NUCLEOG431RB-IPM20B-LSO_FOC.ioc#L347), [измерение фазных токов](https://github.com/novaksta/ACIM-NUCLEOG431RB-IPM15B-LSO_FOC/blob/30b9f517393a3f22f519e19c18fa9e29bbd12b4a/Src/mc_tasks.c#L788), [двигатель на 157 Гц](https://github.com/novaksta/ACIM-NUCLEOG431RB-IPM15B-LSO_FOC/blob/30b9f517393a3f22f519e19c18fa9e29bbd12b4a/Inc/acim_motor_parameters.h#L86). |
| [Наш профиль](../artifacts/air56_start_guard_service/Inc/acim_motor_parameters.h#L86) | Номинальная частота 50 Гц. Настройки регуляторов и наблюдателя чужого двигателя переносить напрямую нельзя. |

В [отдельном скрипте переноса](https://github.com/novaksta/ACIM-ioc-porting-script) автор упоминает проверку V/f с G431 и аналогом MC-разъёма. Условия силового испытания, осциллограммы SD и исправление скачков тока для этой сборки не опубликованы в проверенных материалах. [Другая реализация частотника](https://github.com/ealex/stm32f334_3phase_vfd) использует тот же модуль STGIB15CH60TS-L с STM32F334. [Проект masamotech](https://github.com/masamotech/STM32MotorDrive) упоминает IPM15B, F302R8 и IHM09M1.

## Различия, важные для диагностики

* Совпадают ШИМ 16 кГц, заданное мёртвое время 1350 нс, шунт 0,04 Ом и усиление 2,1. В [таблице FOC](https://github.com/novaksta/ACIM-NUCLEOG431RB-IPM15B-LSO_FOC/blob/30b9f517393a3f22f519e19c18fa9e29bbd12b4a/Src/mc_parameters.c#L50-L78) и [1512](../artifacts/air56_start_guard_service/Src/mc_parameters.c#L50-L78) совпадают все шесть пар каналов ADC1/ADC2 первого ранга в порядке таблицы — 7/6, 1/6, 1/6, 1/7, 1/7, 7/6. Это проверка конфигурации, физические сигналы она не проверяет.
* В [инициализации FOC](https://github.com/novaksta/ACIM-NUCLEOG431RB-IPM15B-LSO_FOC/blob/30b9f517393a3f22f519e19c18fa9e29bbd12b4a/Src/main.c#L261) задано 6,5 такта выборки, в [1512](../artifacts/air56_start_guard_service/Src/main.c#L274) — 24,5. Внешний [драйвер FOC](https://github.com/novaksta/ACIM-NUCLEOG431RB-IPM15B-LSO_FOC/blob/30b9f517393a3f22f519e19c18fa9e29bbd12b4a/MCSDK_v6.3.2-Full/MotorControl/MCSDK/MCLib/G4xx/Src/r3_2_g4xx_pwm_curr_fdbk.c#L1600-L1601) загружает таблицу в JSQR и [читает JDR1](https://github.com/novaksta/ACIM-NUCLEOG431RB-IPM15B-LSO_FOC/blob/30b9f517393a3f22f519e19c18fa9e29bbd12b4a/MCSDK_v6.3.2-Full/MotorControl/MCSDK/MCLib/G4xx/Src/r3_2_g4xx_pwm_curr_fdbk.c#L587-L588). Наш [драйвер](../artifacts/air56_start_guard_service/MCSDK_v6.4.2-Full/MotorControl/MCSDK/MCLib/G4xx/Src/r3_2_g4xx_pwm_curr_fdbk.c#L1703-L1714) при выполнении условий добавляет второй ранг. Наличие двух рангов при инициализации ещё не говорит, что оба читаются во время работы.
* Фильтр Break в [примерах](https://github.com/novaksta/ACIM-NUCLEOG431RB-IPM15B-LSO_FOC/blob/30b9f517393a3f22f519e19c18fa9e29bbd12b4a/Src/main.c#L497-L506) имеет код 3, у [1512](../artifacts/air56_start_guard_service/Src/main.c#L510-L518) — 9. У обоих примеров PA6 подключён к TIM1_BKIN. Первый Break направляется в [обработчик перенапряжения в V/f](https://github.com/novaksta/ACIM-NUCLEOG431RB-IPM15B-VF_OL/blob/a42d1cf54d02c1f0f0834062866261afafc80661/Src/stm32g4xx_mc_it.c#L136-L147) и в [обработчик сверхтока в FOC](https://github.com/novaksta/ACIM-NUCLEOG431RB-IPM15B-LSO_FOC/blob/30b9f517393a3f22f519e19c18fa9e29bbd12b4a/Src/stm32g4xx_mc_it.c#L136-L147). Оба вызывают планировщик внутри прерывания. [1512](../artifacts/air56_start_guard_service/Src/stm32g4xx_mc_it.c#L185-L208) фиксирует защиту драйвера до сброса BIF и оставляет планировщик в SysTick. Причина этого решения описана в [тесте перехода в START](AIR56_START_GUARD_RU.md).

## Сверка сообщений на форуме с нашими записями

[Автор темы о STM32G431](https://community.st.com/stm32-mcus-products-25/stm32g431-adc-glitches-when-triggered-by-timer-158583) наблюдал выбросы только на ADC2 при запуске от TIM3. Все аномальные коды у него делились на 8. Для проверки этого признака взяты четыре уникальных события при выключенном ШИМ. Повторные чтения одного `peak_index` исключены. Из тройки выбран отсчёт с наибольшим общим отклонением от уровня покоя. Перед проверкой кратности значения регистров с [левым выравниванием](../artifacts/air56_start_guard_service/Src/main.c#L244) сдвинуты вправо на 4 бита.

| Прошивка и индекс события | V и W в 12-битных кодах | Остатки от деления на 8 |
|---|---|---|
| [1506 · 96584095](../artifacts/air56_idle_watch_1506/20261216_000130_787476/audit.json) | 1993, 1994 | 1, 2 |
| [1506 · 13051289](../artifacts/air56_idle_watch_1506/20261216_020149_304552/audit.json) | 2180, 2173 | 4, 5 |
| [1512 · 48878](../artifacts/air56_idle_watch_1512/20261216_020548_616844/audit.json) | 2008, 2031 | 0, 7 |
| [1512 · 1405614](../artifacts/air56_idle_watch_1512/20261216_020805_283302/audit.json) | 2019, 2004 | 3, 4 |

На ADC2 ни одно из четырёх значений не делится на 8. Все четыре записи показывают SD HIGH и BIF=0 в момент наблюдения. Выборка состоит из сохранённых максимумов и не позволяет оценить частоту выбросов.

[В другой теме с IPM15B](https://community.st.com/power-management-53/is-anyone-successfully-using-nucleo-f303re-steval-ipm15b-44874) участник связал устранение Fault 64 с частотой ШИМ и настройкой контуров момента и потока. Там F303RE и другой двигатель. Эта история не объясняет скачок двух каналов при выключенном ШИМ.

По [UM2014, §4.3 и таблице 1](https://www.st.com/resource/en/user_manual/um2014-1500-w-motor-control-power-board-based-on-stgib15ch60tsl-sllimm-2nd-series-ipm-stmicroelectronics.pdf#page=11) модуль может притянуть SD к нулю при срабатывании компаратора CIN или просадке питания драйвера. Типовые 24 и 70 мкс относятся к удержанию выхода для коротких событий без внешней RC-цепи. В [записях 1220 и 1224](AIR56_ORIGINS_20261216_RU.md) измерена задержка от триггера АЦП до обработчика. Подставлять её вместо ширины импульса SD нельзя.

Приоритет для диагностики — разделить две задачи. Для общих выбросов АЦП сопоставить V/W с опорой и смещением усилителей при выключенном ШИМ. Для аппаратных остановок нужна синхронная изолированная запись SD, CIN и питания драйвера. Оснований менять предел тока, фильтр Break или переносить чужую прошивку по результатам поиска нет.
