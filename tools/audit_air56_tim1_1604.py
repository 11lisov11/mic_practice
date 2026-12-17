"""Replay TIM1 register access in archived ARM ELFs. No device I/O."""

import json
import struct
import zipfile

import numpy as np
from audit_air56_pwm_1604 import OUT, capture, elf, root, verify_images
from read_air56_lso_capture import AMP, decode, decode_axis_sample, page_data
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm_const as arm
from verify_air56_lso_timing_aspep import TIM1, Firmware

GPIO = 0x48000000
ADC = 0x50000000
regs = "CR1 CR2 SMCR DIER SR EGR CCMR1 CCMR2 CCER CNT PSC ARR RCR CCR1 CCR2 CCR3 CCR4 BDTR CCR5 CCR6 CCMR3 DTR2 ECR TISEL AF1 AF2 OR".split()


def hook(f, name, cb):
    addr = f.sym[name] & ~1
    return f.cpu.hook_add(UC_HOOK_CODE, cb, begin=addr, end=addr)


def success(cpu, *_):
    cpu.reg_write(arm.UC_ARM_REG_R0, 0)
    cpu.reg_write(arm.UC_ARM_REG_PC, cpu.reg_read(arm.UC_ARM_REG_LR))


def timer_init(k):
    f = Firmware(elf[k])
    f.cpu.mem_map(0xE0042000, 0x1000)
    f.cpu.mem_map(GPIO, 0x2000)
    f.cpu.mem_map(ADC, 0x2000)
    f.put(TIM1 + 0x2C, 65535)
    f.put(f.sym["SystemCoreClock"], 170000000)
    f.log = []
    f.at = {}
    f.events = []
    f.put(GPIO + 0x10, 64)

    def clear_sr(cpu, *_):
        if f.events:
            f.put(TIM1 + 0x10, f.events.pop())

    f.cpu.hook_add(UC_HOOK_MEM_READ, clear_sr, begin=TIM1 + 16, end=TIM1 + 16)
    f.snapshots = {}

    def trace(cpu, access, addr, size, value, _):
        if addr == TIM1 + 16:
            f.events[:] = [(f.events or [f.get(addr)])[0] & value]
        f.log.append(
            [
                regs[(addr - TIM1) // 4],
                hex(value & ((1 << (8 * size)) - 1)),
                hex(cpu.reg_read(arm.UC_ARM_REG_PC)),
            ]
        )

    f.cpu.hook_add(UC_HOOK_MEM_WRITE, trace, begin=TIM1, end=TIM1 + 0x68)
    for name in (
        "HAL_Init",
        "SystemClock_Config",
        "HAL_CORDIC_Init",
        "HAL_ADC_Init",
        "HAL_ADCEx_MultiModeConfigChannel",
        "HAL_ADCEx_InjectedConfigChannel",
        "HAL_ADC_ConfigChannel",
        "R3_2_ADCxInit",
    ):
        hook(f, name, success)
    hook(f, "HAL_UART_Init", lambda cpu, *_: cpu.emu_stop())
    try:
        f.call("main" if k == 2510 else "AIR56_InitHardware")
    except AssertionError:
        assert f.cpu.reg_read(arm.UC_ARM_REG_PC) == f.sym["HAL_UART_Init"] & ~1, hex(
            f.cpu.reg_read(arm.UC_ARM_REG_PC)
        )
    return f


def snap(f, label):
    s = dict(zip(regs, map(hex, f.words(TIM1, len(regs)))))
    s.pop("SR")
    s.pop("EGR")
    s.update(zip(["DCR", "DMAR"], map(hex, f.words(TIM1 + 0x3DC, 2))))
    f.snapshots[label] = s
    f.at[label] = len(f.log)


def simulate(k, fault=None):
    from verify_air56_adc_zero import polarize

    f = timer_init(k)
    snap(f, "HAL")
    f.pins = {}
    for port, i in [(0, j) for j in range(6, 11)] + [(1, 0), (1, 1)]:
        base = GPIO + 1024 * port
        af = f.get(base + 32 + (i // 8) * 4) >> (4 * (i % 8)) & 15
        mode = f.get(base) >> (2 * i) & 3
        f.pins["P" + "AB"[port] + str(i)] = [
            mode,
            af,
            f.get(base + 4) >> i & 1,
            f.get(base + 8) >> (2 * i) & 3,
            f.get(base + 12) >> (2 * i) & 3,
        ]
    p = f.sym["PWM_Handle_M1"]
    for name in ("ASPEP_start", "RCM_RegisterRegConv", "RVBS_Init", "NTC_Init"):
        hook(f, name, success)
    if k == 2510:
        hook(f, "PI_Float_HandleInit", success)  # unused closed-loop PI
    f.call("MCboot", 0x20007300)
    if k == 2510:
        old = f.sym["PWM_ParamsM1"]
    snap(f, "boot")
    # TIM2 ITR trigger is supplied by the fixture.
    f.put(TIM1, f.get(TIM1) | 1)
    f.put(TIM1 + 36, 0)
    if k == 2510:

        def conversion_done(cpu, access, addr, *_):
            f.put(addr, f.get(addr) & ~(1 << 5))

        for addr in [ADC + 8, ADC + 0x108]:
            f.cpu.hook_add(UC_HOOK_MEM_READ, conversion_done, begin=addr, end=addr)
        f.call("mic_current_init")
        snap(f, "idle")
        f.call("PWM_SwitchOnPWM", old)
        a = f.sym["ACIM_VF_Component_M1"]
        f.put(a + 28, 0.0, "f")
        f.put(a + 80, 160.0, "f")
    else:
        polarize(f, p)
        snap(f, "idle")
        f.call("R3_2_TurnOnLowSides", p, 0)
        snap(f, "bootstrap")

    import math

    from verify_air56_adc_zero import PINS

    s = f.sym
    f.put(s["pwmcHandle"], p)
    if k == 2510:
        f.put(s["pACIM_VF"], a)
        f.put(s["pwmHandle"], old)
        f.put(a + 32, 0.0, "f")
        f.put(a + 48, 1 / 16000, "f")
    else:
        f.put(s["Mci"] + 25, 16, "B")
        f.put(s["air56_algorithm"], 1, "B")

        f.put(s["BusVoltageSensor_M1"] + 6, round(320 * 65536 / 416), "H")
        f.call("TSK_MediumFrequencyTaskM1")
        assert f.get(s["Mci"] + 25, "B") == 4

    snap(f, "on")
    f.sequences = []
    f.ch = []
    f.duties = []
    for i in range(3 if fault else 3201):
        # Zero command followed by 3200 carriers with externally supplied plateau reference.
        if i == 1:
            if k == 2510:
                f.put(a + 28, 5.0, "f")
                f.put(a + 32, math.tau * 5, "f")
            else:
                f.put(s["air56_vf_voltage"], 2660, "H")
                f.put(s["air56_vf_increment"], 1342180)
                f.put(s["air56_vf_millihz"], 5000)
        f.put(TIM1 + 36, 0)
        f.put(TIM1, f.get(TIM1) & ~16)
        f.events[:] = [1]
        f.put(ADC, 0)
        f.put(ADC + 256, 0)
        before = len(f.log)
        f.call("TIM1_UP_TIM16_IRQHandler")
        assert f.get(TIM1 + 4) & 0x70 == 0x70
        middle = len(f.log)
        f.put(
            TIM1 + 36, 4800
        )  # synthetic down-count at IRQ service, no hardware clock emulation
        f.put(TIM1, f.get(TIM1) | 16)
        channels = []
        for unit, base in enumerate((ADC, ADC + 256), 1):
            ch = (f.get(base + 0x4C) >> 9) & 31
            channels.append(ch)
            f.put(base, 1 << 6)
            f.put(base + 128, PINS[unit, ch][0] if k != 2510 else 32768)
            f.put(base + 0x4C, 0)
        f.ch.append(channels)
        if i == 2 and fault:
            if fault == "late_adc":
                f.events[:] = [1]  # UIF already set at ADC entry
                f.call("ADC1_2_IRQHandler")
            elif fault == "break":
                # Hardware would have removed MOE before dispatching the IRQ.
                f.put(TIM1 + 0x44, f.get(TIM1 + 0x44) & ~0x8000)
                f.events[:] = [1 << 7]
                if k == 2510:
                    # Stop at the boundary with the unrelated legacy scheduler.
                    hook(f, "MC_Scheduler", success)
                f.call("TIM1_BRK_TIM15_IRQHandler")
            else:
                raise ValueError(fault)
            assert not f.get(TIM1 + 0x44) & 0x8000
            return dict(
                moe=False,
                writes=f.log[middle:],
                faults=f.call("MCI_GetCurrentFaults", s["Mci"]) & 65535,
            )
        f.call("ADC1_2_IRQHandler")
        assert f.get(TIM1 + 0x44) & 0x8000 and f.get(TIM1 + 32) == 0x555, (k, i)
        assert f.get(TIM1) & ~16 == 0x121
        assert f.words(TIM1 + 0x18, 2) == (0x6868, 0x7868)
        f.duties.append(f.words(TIM1 + 0x34, 4))
        f.sequences.append(
            [
                [v[0] for v in f.log[b:e]]
                for b, e in [(before, middle), (middle, len(f.log))]
            ]
        )
        f.put(TIM1, f.get(TIM1) & ~16)
        f.put(TIM1 + 36, 0)
    snap(f, "active")
    print(k, f.sequences[:1], f.duties[:3], f.ch[:2], flush=True)
    f.call(
        "PWM_SwitchOffPWM" if k == 2510 else "R3_2_SwitchOffPWM",
        old if k == 2510 else p,
    )
    snap(f, "off")
    return f


def burst(k, abc, pairs):
    output = []
    from verify_air56_adc_zero import adc_read, polarize

    f = Firmware(elf[k])
    f.cpu.mem_map(ADC, 0x1000)
    p = f.sym["PWM_Handle_M1"]
    polarize(f, p)
    f.put(TIM1 + 0x2C, 5312)
    with zipfile.ZipFile(root / capture(k)[0]["archive"]) as z:
        h, _ = decode(z.read("capture.bin"))

        def page(i):
            return page_data(z.read("page_%03d.bin" % i), i, h["start_ms"] & 65535)[1]

        labels = ["UV", "UW", "VW"]
        signatures = {
            tuple(row % 16): labels[int(tag.argmax())] for row, tag in zip(abc, pairs)
        }
        assert len(signatures) == 3
        for i in range(282, 290):
            _, n, u, v, alpha, beta, *_ = struct.unpack("<II5hH3f", page(i))
            ab = (alpha & 65535) | ((beta & 65535) << 16)
            adc_read(f, p, f.get(p + 122, "B"), [0, 0, 0])
            assert f.call("PWMC_SetPhaseVoltage", p, ab) == 0
            sec = f.get(p + 122, "B")
            planned = ("VW", "UW", "UW", "UV", "UV", "VW")[sec]
            measured = signatures[u % 16, v % 16, (-u - v) % 16]
            assert planned == measured
            output.append(
                dict(
                    carrier=n,
                    alpha=alpha,
                    beta=beta,
                    computed_CCR=f.words(TIM1 + 0x34, 4),
                    implied_pair=measured,
                    planned_pair=planned,
                )
            )
    return output


def fit(k):
    path = root / capture(k)[0]["archive"]
    with zipfile.ZipFile(path) as z:
        h, r = decode(z.read("capture.bin"))
        b = page_data(z.read("page_270.bin"), 270, h["start_ms"] & 65535)[1]
        boot = decode_axis_sample(b, h["start_ms"])
    a = np.array(r)
    t = a[:, 0] / 170000000
    sel = (t >= 3.1) & (t < 4.9)
    x = a[sel]
    t = t[sel]
    ab = x[:, 1:3]
    abc = np.column_stack([ab, -ab.sum(axis=1)])
    u, v = map(lambda x: x % 16, boot["used_offsets"])
    # UV uses measured U and V2, UW uses measured U and W, VW uses V1 and W.
    uv = (abc[:, 0] % 16 == u) & (abc[:, 1] % 16 == v)
    uw = (~uv) & (abc[:, 0] % 16 == u)
    vw = ~(uv | uw)
    pairs = np.column_stack([uv, uw, vw])
    assert np.unique(abc % 16, axis=0).shape == (3, 3)
    assert np.unique(abc[~uv, 2] % 16).size == 1
    assert np.all(pairs == np.tile(pairs[:20], (9, 1)))
    result = dict(
        bootstrap=boot, header=h, windows=len(x), burst=burst(k, abc, pairs), direct={}
    )
    with zipfile.ZipFile(path) as z:
        meta = struct.unpack("<7I", z.read("capture_identity.bin"))
        assert meta[1] == h["start_ms"] and meta[3] == h["end_ms"]
        result["aux_pages"] = [
            257 + i for i in range(64) if meta[4 + i // 32] >> (i % 32) & 1
        ]
        assert all("page_%03d.bin" % i in z.namelist() for i in result["aux_pages"])
        result["axes_present"] = [
            decode_axis_sample(
                page_data(z.read("page_%03d.bin" % i), i, h["start_ms"] & 65535)[1],
                h["start_ms"],
            )["present"]
            for i in range(267, 271)
        ]

    waves = np.column_stack([np.sin(2 * np.pi * 5 * t), np.cos(2 * np.pi * 5 * t)])
    for j, mask in enumerate([~vw, ~uw, ~uv]):
        values = abc[mask, j] * AMP * 1000
        b = pairs[mask]
        b = b[:, b.any(axis=0)]
        X = np.column_stack([waves[mask], b])

        def estimate(x, v):
            c = np.linalg.lstsq(x, v, rcond=None)[0]
            return round(np.linalg.norm(c[:2]) / np.sqrt(2), 2)

        result["direct"]["UVW"[j]] = dict(
            n=len(values),
            rms5_mA=estimate(X, values),
            p95_minus_p05_mA=round(float(np.ptp(np.quantile(values, [0.05, 0.95]))), 2),
        )
    peaks = x[:, 3:6] * AMP
    result.update(
        windows_any_phase_above_300mA=int(np.sum(np.max(peaks, axis=1) > 0.3)),
        median_of_window_max_A=float(np.median(np.max(peaks, axis=1))),
    )
    return result


def run():
    import csv

    import numpy as np
    from audit_air56_pwm_1604 import stats

    report = dict(
        images=verify_images(),
        runs={},
        fixture="Synthetic TIM2 trigger, counter position, ADC flags, JEOS and zero current, unasserted BKIN, software-initiated stop. Controlled reference after first zero vector. Clock, analog, asynchronous preemption, physical outputs and shadow latching not simulated. Calibration callbacks use mock waits and switch functions. SR writes recorded as masks. EGR is a strobe.",
    )
    report["archives"] = {k: fit(k) for k in (1208, 1604)}
    report["break_irq_before_scheduler"] = {
        k: simulate(k, "break") for k in (2510, 1208, 1604)
    }
    report["late_adc_irq_1604"] = simulate(1604, "late_adc")
    assert report["late_adc_irq_1604"]["faults"] == 1
    assert report["break_irq_before_scheduler"][1604]["faults"] == 1024
    allrows = {}
    for k in (2510, 1208, 1604):
        f = simulate(k)
        assert all(q == f.sequences[0] for q in f.sequences)
        assert not int(f.snapshots["off"]["BDTR"], 16) & 0x8000
        assert all(row[3] == 5184 for row in f.duties[1:])
        allrows[k] = np.column_stack([f.duties, f.ch])
        report["runs"][k] = dict(
            registers=f.snapshots,
            pins_mode_af_type_speed_pull=f.pins,
            steps=f.at,
            init_and_enable_writes=f.log[: f.at["on"]],
            off_writes=f.log[f.at["active"] :],
            irq_writes_each_cycle=f.sequences[0],
            plateau=stats(np.array(f.duties[1:])),
            cycles=len(f.duties),
        )
    assert (allrows[1208] == allrows[1604]).all()
    for k, r in report["runs"].items():
        assert (
            r["pins_mode_af_type_speed_pull"]
            == report["runs"][1604]["pins_mode_af_type_speed_pull"]
        )
        assert r["registers"]["HAL"] == report["runs"][1604]["registers"]["HAL"]
        assert r["registers"]["boot"] == report["runs"][1604]["registers"]["boot"]
    with (OUT / "irq_trace.csv").open("w", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(
            ["carrier"]
            + [
                str(k) + "_" + n
                for k in allrows
                for n in ("CCR1", "CCR2", "CCR3", "CCR4", "ADC1_ch", "ADC2_ch")
            ]
        )
        w.writerows(
            [[i, *row] for i, row in enumerate(np.column_stack(list(allrows.values())))]
        )
    (OUT / "tim1_trace.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    run()
