# Выпускной пакет MCSDK: NUCLEO-G431RB + IHM09M2 + IPM15B

> **Прежняя сборка.** Пакет сохранён для G431RB. Сборка и испытания на новой конфигурации не подтверждены. [План для NUCLEO-G474RE](MIC_HARDWARE_STATUS_RU.md).

## Подготовка LSO-FOC, 2026-10-25

`prepare_air56_lso_profile.py` теперь пересчитывает ток RMS в пиковые внутренние
единицы MCSDK, задаёт измеренный ток намагничивания вместо Id двигателя из примера,
пересчитывает LM/LS/LR, постоянные времени и sigma. `magnetizing_inductance_h` в
профиле — вход Workbench LMS; генерируемый LM равен 1,5 LMS. Если исходная
идентификация выдаёт динамическую взаимную индуктивность LM, мост модели уже
делит её на 1,5 перед созданием такого профиля.

Поля профиля `rotor_inertia_kg_m2` и `viscous_friction_nm_s` заданы в SI, тогда
как WB_UI_INERTIA и WB_UI_FRICTION — в микро-SI: запись умножается на 1e6.
Обратная проверка проекта нормализует инерцию в SI. Требуются также
`magnetizing_current_rms_a` и `viscous_friction_nm_s`; значения Siemens
не используются как замена отсутствующим измерениям. Режим `--validate-only`
проверяет профиль без генерации и изменений проекта; PowerShell-обёртка выполняет
его до копирования большого проекта.

Преобразования сравниваются с установленным кодом ST Workbench 6.4.2 командой
`python tools/check_lso_workbench_units.py --output artifacts/live_bench_20261025/lso_foc_preparation_r1/workbench_units.json`.
Три численных профиля в этой проверке — программные фикстуры, не измеренные
параметры АИР56B2. Подготовщик не заменяет генерацию, проверку регуляторов и
интеграцию прерываний. Скалярный `mic_current_adc_irq` управляет JSQR и TIM1 CH4;
его нельзя одновременно использовать с владельцем АЦП R3_2 в FOC без отдельной
проверенной интеграции. Установленная пара 2509/2510 остаётся V/f.


Этот документ определяет, что можно назвать готовым к прошивке пакетом. До выполнения всех пунктов существующие `nucleo_g431_uart_bridge_pio` сборки остаются только безопасными UART/PWM-bench прошивками, а не прошивкой привода.

## Основной пакет AIR56B2

Основной проект находится в `mcsdk_reference/AIR56B2_025KW_220V_DELTA_NAMEPLATE_VF_NOT_FOR_HV`. Он создан из официального MCSDK примера `ACIM V/F Open Loop` для `NUCLEO-G431RB + X-NUCLEO-IHM09M2 + STEVAL-IPM15B`, но его параметры заменены на паспортные значения целевого двигателя `IEK AIR56B2`.

- MCSDK: `6.4.2`; STM32CubeMX: `6.18.1`; STM32Cube FW G4: `1.6.3`.
- Подключение двигателя: `220 В Delta`; `0,25 кВт`, `1,24 А`, `50 Гц`, `1 пара полюсов`, `2720 об/мин` номинально.
- В модели MCSDK задано `127 В phase-to-neutral` (`220 / sqrt(3)`), `FLUX_K=0,5717009 В·с` и ограничение `3000 об/мин`, соответствующее `50 Гц` для одной пары полюсов.
- Его `Debug`-сборка проходит с `0 errors, 0 warnings`.
- В `STM32CubeIDE/Debug` лежат согласованные `ELF`, `BIN`, `HEX` и JSON-манифест с размерами и SHA-256.
- Это прошивка-кандидат AIR56B2 для этапа S1 V/F по шильдику. Она не является допуском к силовому запуску: измерения двигателя и автономный сетевой soft-start пока не подтверждены на стенде.

Пересобрать набор одной командой:

```powershell
powershell -ExecutionPolicy Bypass -File C:\mic_practice\tools\build_acim_reference.ps1
```

Скрипт не прошивает контроллер и не подаёт силовое питание. Когда появится заполненный профиль настоящего двигателя, gate запускается явно:

```powershell
powershell -ExecutionPolicy Bypass -File C:\mic_practice\tools\build_acim_reference.ps1 `
  -MotorProfile C:\path\to\actual_air56.json -RunReleaseGate
```

Для одновременной пересборки Nucleo AIR56B2 и его UNO Q UART-пира используйте `tools/build_firmware_bundle.ps1`. Без параметров команда собирает AIR56B2 V/F-пакет и проверяет совпадение числа пар полюсов в `.ioc` и UNO Q. Полный gate запускается так:

```powershell
powershell -ExecutionPolicy Bypass -File C:\mic_practice\tools\build_firmware_bundle.ps1 `
  -MotorProfile C:\path\to\actual_air56.json -RunReleaseGate
```

В эту же команду включена `tools/air56b2_firmware_profile_check.py`: она сверяет шильдик, `.ioc`, сгенерированные константы, ограничение частоты в UNO Q, ограничение в UART-адаптере Nucleo и SHA-256 собранных артефактов.

Описание кадра и прямого соединения UART: `docs/UNOQ_MCSDK_UART_CONTRACT_RU.md`.

## Повторная генерация из `.ioc`

Полную регенерацию нельзя выполнять поверх единственного рабочего проекта: Workbench/CubeMX переписывают сгенерированные файлы. Для этого добавлен безопасный сценарий, который сначала создаёт отдельную копию, затем запускает Workbench, проверяет сохранность UART-адаптера, восстанавливает потерянный CubeMX include-путь CMSIS-DSP и собирает проект:

```powershell
powershell -ExecutionPolicy Bypass -File C:\mic_practice\tools\regenerate_mcsdk_project.ps1 `
  -SourceProject C:\mic_practice\mcsdk_reference\AIR56B2_025KW_220V_DELTA_NAMEPLATE_VF_NOT_FOR_HV `
  -OutputProject C:\mic_practice\mcsdk_reference\generated\ACIM-NUCLEOG431RB-IPM15B-VF_OL
```

Сценарий не прошивает Nucleo, не обращается к ST-Link и не подаёт силовое питание. Отчёт `mcsdk_regeneration_report.json` остаётся в каталоге новой копии. В установленной связке Workbench/CubeMX возможен ненулевой код Workbench после уже успешно выполненной генерации из-за проверки обновлений CubeMX; это считается **degraded**-результатом и по умолчанию завершает сценарий ошибкой уже после статической проверки и сборки. Не подавлять его без изучения отчёта и лога. Параметр `-AllowWorkbenchNonZero` нужен только для документированного повторения этого известного поведения и не делает образ разрешённым к прошивке двигателя.

## Прежняя базовая конфигурация MC Workbench

1. В `X-CUBE-MCSDK 6.4.2` открыть официальный пример `ACIM V/F Open Loop` для `NUCLEO-G431RB`, `X-NUCLEO-IHM09M2`, `STEVAL-IPM15B`.
2. Внести только паспортные и измеренные параметры реального асинхронного двигателя. Шаблон профиля: `docs/mcsdk_acim_motor_profile.template.json`.
3. Сгенерировать проект STM32CubeIDE с HAL. TIM1, ADC, break/fault, PWM и выводы motor-control не редактировать вручную.
4. В текущем проекте адаптер уже находится в пользовательских секциях `Src/main.c` и вызывает только публичный API MCSDK. Он не меняет вручную TIM1, ADC, break/fault или PWM motor-control.
5. Адаптер использует прямой `USART1`: `PB6/TX -> UNO D0/RX`, `UNO D1/TX -> PB7/RX`, общая `HOT_GND`. При timeout 300 мс, E-stop или fault он обязан выполнить API-останов MCSDK и потребовать новую явную команду запуска.
6. После повторной генерации из `.ioc` обязательно запустить `tools/uno_nucleo_mcsdk_contract_check.py` и пересобрать оба образа: USART1 добавлен как пользовательская часть приложения, а не как настройка Motor Control Workbench.

Для АИР56B2, соединённого физически в `Delta` с инвертором `220 В line-to-line`, каталожное напряжение одной обмотки равно `220 В`, но в MCSDK V/F должно стоять `127 В phase-to-neutral` (`220 / sqrt(3)`). Это не смена соединения: это эквивалентное представление треугольника внутри трёхфазной модели контроллера. Паспортный профиль `docs/mcsdk_acim_motor_profile.iek_air56b2_catalog_operator_confirmed_vf_candidate.json` допустим только для V/f-этапа; он не содержит измеренной модели для FOC.

## Что положить в пакет

- исходный сгенерированный MCSDK/CubeIDE-проект;
- исходный JSON профиля реального двигателя;
- `ELF`, `BIN` и `HEX` одной проверенной конфигурации сборки; текущий AIR56B2 V/F-пакет собирается как `Debug`;
- JSON-отчёт `mcsdk_release_preflight.py`;
- лог компиляции и хэш исходников;
- после появления железа: Saleae CSV/отчёт без J7 и HIL-отчёт с регулируемым источником.

Нельзя подменять профиль параметрами из `motor_identification_prior.example.json` или результатами synthetic-симуляции: они годятся лишь для проверки софта.

## Локальный gate

После сборки выполнить:

```powershell
py -3 C:\mic_practice\tools\mcsdk_release_preflight.py `
  --project C:\path\to\generated_mcsdk_project `
  --control-mode foc `
  --motor-profile C:\path\to\actual_motor.json `
  --artifacts C:\path\to\generated_mcsdk_project\Debug `
  --output C:\path\to\generated_mcsdk_project\Debug\mcsdk_release_preflight.json
```

Gate проверяет: фактический `STM32G431RB` в `.ioc`, маркеры `NUCLEO-G431RB` (либо `IHM09M2`), `IPM15B`, `ACIM`, профиль двигателя и согласованный набор `ELF/BIN/HEX` больше 1 KiB. Для V/f указать `--control-mode vf`: принимается оператором подтверждённая модель по официальному паспорту IEK, но не случайный каталоговый кандидат; измеренные параметры FOC не требуются. Для FOC указать `--control-mode foc` (режим по умолчанию): обязательны измеренные `Rs`, `Rr`, `Lls`, `Llr`, `Lm`, инерция и протокол измерения, а величины сопоставляются с `.ioc`. Оба режима сохраняют обязательные аппаратные проверки soft-start и BKIN.

Дополнительно gate статически проверяет, что `STEVAL J2-1 -> IHM09M2 J7-1` приходит на `PA6/TIM1_BKIN`, break активен низким уровнем и автоматическое восстановление PWM запрещено. Физическое подтверждение принимается только отдельным протоколом `mic_ai.ipm_sd_bkin_hil.v1`, привязанным SHA-256 к конкретному HEX и файлу Saleae. Порядок испытания приведён в `docs/IPM_SD_BKIN_HIL_RU.md`.

Внешний сетевой soft-start устанавливается перед выпрямителем, автономно ограничивает ток четырьмя NTC и шунтирует их собственным внутренним реле. Управляющего GPIO от Nucleo нет, `PB4` не используется, а устаревший UART-бит реле всегда равен нулю. Адаптер разрешает MCSDK только после устойчивого `Vbus 250...385 В` в течение 3,5 с. Исходник содержит `MIC_EXTERNAL_SOFTSTART_CONFIGURED 1`, `MIC_SOFTSTART_GPIO_CONTROLLED 0` и `MIC_EXTERNAL_SOFTSTART_HIL_VALIDATED 0`. Последний признак меняется только после измерения пускового тока, времени шунтирования NTC, устойчивости DC-шины и поведения при повторном включении.

Этапы S1 V/F, S2 LSO-FOC, S3 AS5600 teacher, S4 AI shadow и S5 hybrid описаны в `docs/FIRMWARE_STAGES_RU.md`. До измерения `Rs`, `Rr`, `Lls`, `Llr`, `Lm` и инерции выпуск LSO-FOC-бинарника заблокирован; демонстрационные параметры ST использовать для AIR56B2 запрещено.

Отдельно gate сопоставляет профиль с уже сгенерированными константами MCSDK: пары полюсов, напряжение обмотки, допустимую механическую скорость и требуемую шину DC. Для `STEVAL-IPM15B` также запрещается профиль, которому требуется больше `400 В DC` по официальному пределу платы. Артефакты должны иметь общую базовую метку и лежать внутри того же каталога проекта. Gate не заменяет испытания на железе.
