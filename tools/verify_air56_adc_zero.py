"""Exercise actual G431 calibration callbacks and motor firmware on the PC."""
import cmath
import json
import math
import shutil
import struct
import subprocess
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256

from unicorn import UC_HOOK_CODE, arm_const as arm

import verify_air56_lso_adc_window as adc
import verify_air56_vf_comparison as vf
from prepare_air56_adc_zero import BASE, FOC_RUN, NEW, OUT, ROOT, VF_RUN
from read_air56_lso_capture import AMP, decode, decode_axis_sample
from verify_air56_lso_step_window import page
from verify_air56_lso_timing_aspep import END, Firmware, TIM1
from verify_air56_st_lso_reference import BIN, NAME

ELF = OUT / "image" / (NAME + ".elf")
# Pin-level fixture. The two converters on PC1 deliberately differ.
PINS = {(1, 1): (32800, 0), (2, 7): (33008, 1),
        (1, 7): (32704, 1), (2, 6): (32864, 2)}
REG = 0x50000000


def stage():
    ELF.parent.mkdir(exist_ok=True)
    shutil.copyfile(OUT / "STM32CubeIDE/Debug" / ELF.name, ELF)
    for kind, ext in (("binary", ".bin"), ("ihex", ".hex")):
        subprocess.run([str(BIN / "arm-none-eabi-objcopy"), "-O", kind, ELF,
                        ELF.with_suffix(ext)], check=True)
    shutil.copyfile(OUT / "build/uno/UNOQ_MOTOR.ino.elf-zsk.bin", ELF.parent / "UNOQ-LSO_CAPTURE.elf-zsk.bin")


def polarize(fw, pwm, counts=(16, 16), entry="R3_2_CurrentReadingPolarization", *, stale_ab=False):
    """Suspend at the peripheral wait and deliver IRQ callbacks on a separate stack."""
    cpu, s = fw.cpu, fw.sym
    waits = []
    hooks = []
    def hook(name, fn):
        addr = s[name] & ~1
        hooks.append(cpu.hook_add(UC_HOOK_CODE, fn, begin=addr, end=addr))

    def return_lr(cpu, *_):
        cpu.reg_write(arm.UC_ARM_REG_PC, cpu.reg_read(arm.UC_ARM_REG_LR))

    def pause(cpu, *_):
        waits.append(True)
        cpu.emu_stop()

    hook("waitForPolarizationEnd", pause)
    hook("R3_2_SwitchOnPWM", return_lr)
    hook("R3_2_SwitchOffPWM", return_lr)
    hook("R3_2_TurnOnLowSides", lambda *_: (_ for _ in ()).throw(AssertionError("unexpected bootstrap")))
    cpu.reg_write(arm.UC_ARM_REG_SP, s["_estack"])
    cpu.reg_write(arm.UC_ARM_REG_LR, END | 1)
    cpu.reg_write(arm.UC_ARM_REG_R0, pwm)
    addr = s[entry]
    for count in counts:
        cpu.emu_start(addr | 1, END, count=150000)
        assert waits.pop() and cpu.reg_read(arm.UC_ARM_REG_PC) == (s["waitForPolarizationEnd"] & ~1)
        assert not fw.get(TIM1 + 0x20) & 0x555   # all phase outputs disabled for zero sampling
        saved = cpu.context_save()
        sector = fw.get(pwm + 122, 'B')
        assert sector in (0, 4)
        if stale_ab and sector == 0:
            # A previously armed UV conversion completes just after switching
            # to the VW callback. JDR still contains the previous UV values.
            cpu.reg_write(arm.UC_ARM_REG_SP, 0x20007f00)
            cpu.reg_write(arm.UC_ARM_REG_LR, END | 1)
            cpu.reg_write(arm.UC_ARM_REG_R0, pwm)
            cpu.reg_write(arm.UC_ARM_REG_R1, 0x20007f80)
            cpu.emu_start(fw.get(pwm) | 1, END, count=1000)
            assert cpu.reg_read(arm.UC_ARM_REG_PC) == END
        # Execute timer routing and the actual ADC callback loaded by polarization.
        cpu.reg_write(arm.UC_ARM_REG_SP, 0x20007f00)
        cpu.reg_write(arm.UC_ARM_REG_LR, END | 1)
        cpu.reg_write(arm.UC_ARM_REG_R0, pwm)
        cpu.emu_start(s["R3_2_TIMx_UP_IRQHandler"] | 1, END, count=10000)
        assert cpu.reg_read(arm.UC_ARM_REG_PC) == END
        for base, unit in ((REG, 1), (REG+256, 2)):
            channel = (fw.get(base + 0x4c) >> 9) & 31
            fw.put(base + 0x80, PINS[unit, channel][0])
            fw.put(base + 0x4c, 0)
        callback = fw.get(pwm)  # pFctGetPhaseCurrents, first member of PWMC_Handle_t
        assert callback & ~1 == s["R3_2_HFCurrentsPolarizationAB" if sector == 4 else "R3_2_HFCurrentsPolarizationC"] & ~1
        for _ in range(count):
            cpu.reg_write(arm.UC_ARM_REG_LR, END | 1)
            cpu.reg_write(arm.UC_ARM_REG_R0, pwm)
            cpu.reg_write(arm.UC_ARM_REG_R1, 0x20007f80)
            cpu.emu_start(callback | 1, END, count=1000)
            assert cpu.reg_read(arm.UC_ARM_REG_PC) == END
        cpu.context_restore(saved)
        addr = cpu.reg_read(arm.UC_ARM_REG_LR)
    cpu.emu_start(addr | 1, END, count=150000)
    assert cpu.reg_read(arm.UC_ARM_REG_PC) == END and not waits
    for token in hooks:
        cpu.hook_del(token)
    return PINS


def adc_read(fw, pwm, sector, expected):
    fw.put(pwm + 122, sector, 'B')
    fw.call("R3_2_TIMx_UP_IRQHandler", pwm)
    for base, unit in ((REG, 1), (REG+256, 2)):
        channel = (fw.get(base + 0x4c) >> 9) & 31
        zero, phase = PINS[unit, channel]
        fw.put(base + 0x80, zero - expected[phase])
        fw.put(base + 0x4c, 0)
    fw.call("R3_2_GetPhaseCurrents", pwm, 0x20007f80)
    return list(struct.unpack("<hh", fw.cpu.mem_read(0x20007f80, 4)))


def calibration_test(elf):
    fw = Firmware(elf)
    fw.cpu.mem_map(REG, 0x1000)
    pwm = fw.sym["PWM_Handle_M1"]
    polarize(fw, pwm)
    results = []
    for u, v in ((0, 0), (320, -144), (-224, 480)):
        expected = (u, v, -u-v)
        results.append([adc_read(fw, pwm, sector, expected) for sector in range(6)])
    return results


def closed_loop(case):
    adc.startup.NEW = NEW
    snapshots = {}
    def frozen(link):
        start = link.fw.get(link.trace+12)
        for n in (267, 268, 269):
            snapshots[n] = decode_axis_sample(page(link, n, start), start)
    def calibrate(fw, pwm):
        if case != "vf":
            assert fw.call("MCI_GetLastRampFinalSpeed", fw.sym['Mci']) == 50
            assert fw.call("MCI_GetLastRampFinalDuration", fw.sym['Mci']) == 1500
        return polarize(fw, pwm)
    args = dict(caps=3, use_adc_irq=True, prepare_feedback=calibrate, output=frozen,
                startup_limit_V=26, settled_from_s=3, report_speed_deviation=True)
    bus = 325
    if case == "trace":
        bus = 326
        header, rows = decode((FOC_RUN/"capture/capture.bin").read_bytes())
        assert header["elapsed_ms"] == 413 and header["first_fault"] == 16
        data = [(a*AMP, b*AMP, (-a-b)*AMP) for _, a, b, *_ in rows]
        args.update(duration_ms=500, expected_fault=0x10, expect_run=False,
                    sample_currents=lambda tick: data[min((tick-1)//160, len(data)-1)])
    elif case == "vf":
        args.update(algorithm=1, expect_run=False, rpm_range=(200, 305))
    elif case.endswith("V_high_loss"):
        bus = int(case.split("V")[0])
        args.update(pole_loss=10.9)
    else:
        args["pole_loss"] = float(case)
    result = adc.model_from_timer(ELF, OUT, bus, **args)
    assert snapshots[267]['present'] == (case != "vf")
    if case == "trace":
        assert snapshots[268]['present'] and snapshots[268]['sector'] == 5
        assert snapshots[269]['present'] and snapshots[269]['sector'] == 1
        assert snapshots[269]['programmed_ccr'] == snapshots[268]['programmed_ccr']
        assert abs(result['stop_ms']-400) <= 2
    return dict(result, bus_V=bus, snapshots=snapshots)


def partial_test(counts, already_zeroed):
    adc.startup.NEW = NEW
    link, step, _ = adc.startup.startup_fixture(ELF, caps=3)
    fw, s = link.fw, link.s
    fw.cpu.mem_map(REG, 0x1000)
    pwm = s["PWM_Handle_M1"]
    fw.put(s['pwmcHandle'], pwm)
    fw.put(TIM1 + 0x44, 0x93000)
    # Obtain the flag offset from debug info to avoid inferring it from padding.
    from elftools.elf.elffile import ELFFile
    with ELF.open('rb') as stream:
        dwarf = ELFFile(stream).get_dwarf_info()
        flag = next(d.attributes['DW_AT_data_member_location'].value
                    for cu in dwarf.iter_CUs() for d in cu.iter_DIEs()
                    if d.tag == 'DW_TAG_member' and 'DW_AT_name' in d.attributes and
                    d.attributes['DW_AT_name'].value == b'offsetCalibStatus')
    fw.put(pwm+flag, int(already_zeroed), 'B')
    fw.put(link.mc+25, 0, 'B')  # IDLE
    fw.put(link.mc+24, 1, 'B')  # MCI_START
    polarize(fw, pwm, counts, 'TSK_MediumFrequencyTaskM1')
    if not already_zeroed:
        step(2, 0)
    assert not fw.get(pwm+flag, 'B')
    assert fw.get(link.mc+32, 'H') & 0x80 and fw.get(link.trace+28) == 0x80
    step(4, 0)
    assert fw.get(link.mc+25, 'B') in (10, 11) and not fw.get(TIM1+0x44) & 0x8000
    return dict(completions=counts, restored=already_zeroed, state=fw.get(link.mc+25, 'B'), pwm=False)


def alternate_aperture():
    """An alternate pair must never shorten the shunt settling guard."""
    fw = Firmware(ELF)
    pwm, pending = fw.sym['PWM_Handle_M1'], fw.sym['air56_check_vw']
    checks = []
    for w, should_switch in ((2892, True), (5000, False)):
        for request in (0, 1):
            duties = (2656, 2420, w)
            for i, duty in enumerate(duties):
                fw.put(pwm + 80 + 2*i, duty, 'H')
            fw.put(pending, request, 'B')
            assert fw.call('R3_2_SetADCSampPointSectX', pwm) == 0
            compares = fw.words(TIM1 + 0x34, 4)
            sector = fw.get(pwm + 122, 'B')
            assert sector == (0 if request and should_switch else 4)
            assert compares[:3] == duties and adc.legal_window(duties, compares[3], sector)
            if not request:
                normal = compares
            else:
                assert compares == normal and not fw.get(pending,'B')
                checks.append(dict(ccr=compares, switched=should_switch))
    return checks


def motor_audit():
    nameplate = json.loads((ROOT/"artifacts/live_bench_20261029/air56_estimated_foc_r2/profile.json").read_text())["nominal"]
    model = json.loads((OUT/"AIR56B2_profile.json").read_text())["motor"]
    assert model["In"] == nameplate["line_current_a"] and model["Rs"] == (24.7 - .24) / 2
    omega = nameplate["rated_speed_rpm"] * math.tau / 60
    torque = nameplate["output_power_w"] / omega
    foc, foc_rows = decode((FOC_RUN/"capture/capture.bin").read_bytes())
    vf_header, vf_rows = decode((VF_RUN/"capture/capture.bin").read_bytes())
    assert foc['first_fault'] == 0x10 and vf_header['first_fault'] == 0
    plateau = [(t / 170e6, (a*AMP, b*AMP, (-a-b)*AMP)) for t, a, b, *_ in vf_rows if 1.5 < t/170e6 < 4.7]
    amplitudes = [abs(2*sum(i[k]*cmath.exp(-1j*math.tau*5*t) for t,i in plateau)/len(plateau)) for k in range(3)]
    foc_peaks = [max(row[i] for row in foc_rows)*AMP for i in range(3,6)]
    return dict(nominal_torque_Nm=torque, synchronous_rpm=60*model["Fn"]/model["polesPairs"],
                nominal_slip_fraction=(3000-nameplate["rated_speed_rpm"])/3000,
                line_peak_A=model['In']*math.sqrt(2), branch_rms_A=model['In']/math.sqrt(3),
                peak_trip_sinusoid_equivalent_rms_A=1.35/math.sqrt(2), vf_5Hz_amplitudes_A=amplitudes,
                vf_window_rows=len(plateau), foc_peak_abc_A=foc_peaks,
                sources_sha256={r.name:sha256((r/'capture/capture.bin').read_bytes()).hexdigest()
                                for r in (VF_RUN, FOC_RUN)})


def main():
    stage()
    old, new = (calibration_test(image) for image in (BASE/"image"/ELF.name, ELF))
    for expected, group in zip(([0,0], [320,-144], [-224,480]), new):
        assert group == [expected]*6
    assert old[0][0] == [-304,304] and old[0][5] == old[0][0] and old[0][4] == [0,0]
    partial = [partial_test(n, cached) for n in ((15,16),(16,15)) for cached in (True, False)]
    apertures = alternate_aperture()
    with ProcessPoolExecutor(max_workers=4) as pool:
        cases = {case:pool.submit(closed_loop,case) for case in
                 ("trace","0","10.9","vf","326V_high_loss","320V_high_loss","330V_high_loss")}
        dwt,_ = Firmware(ELF).off_dwt_fixture()
        assert len(dwt) == 64 and max(dwt) < 4000
        adc.test_ccm_startup(ELF)
        vf.ELF, vf.OUT, vf.NEW = ELF, OUT, NEW
        commands = vf.wire_checks()
        adc.startup.NEW = NEW
        overcurrent = adc.model_from_timer(ELF, OUT, 326, duration_ms=100, algorithm=2,
            caps=3, prepare_feedback=polarize, use_adc_irq=True, expect_run=False,
            expected_fault=0x40, sample_currents=lambda tick: (1.5,-.75,-.75) if tick>=640 else (0,0,0))
        assert overcurrent['stop_ms'] == 40
        hmi = adc.load("adc_zero_hmi", OUT / "web_hmi/server.py")
        assert all(hmi.AppState.trial_command_check(None, f"LSO PAGE {i}")[0] for i in (267,268,269))
        assert not hmi.AppState.trial_command_check(None, "LSO PAGE 270")[0]
        results = {name:task.result() for name, task in cases.items()}
    saved = json.loads((OUT / "preserved_inputs_sha256.json").read_text())
    for name, digest in saved.items():
        assert sha256((ROOT/name).read_bytes()).hexdigest() == digest, name
    for name in ("air56_st_lso_limits.h","drive_parameters.h","air56_lso_field_guard.h","air56_adc_pair.h"):
        assert (OUT/"Inc"/name).read_bytes() == (BASE/"Inc"/name).read_bytes()
    result = dict(passed=True, pair=NEW, hardware_commands=0, installed=False, models=results, motor=motor_audit(),
                  calibration_old_zero_counts=old[0], calibration_new_zero_counts=new[0],
                  partial_calibrations=partial, alternate_aperture=apertures,
                  commands=commands, raw_trip_replay=overcurrent, off_emulated_cases=len(dwt),
                  off_emulated_max_instructions=max(dwt), actual_target_DWT_pending=True,
                  DWT_limit=4000, ADC_age_limit_us=2000, raw_current_limit_A=1.35,
                  speed_band_all_models_pass=all(v["speed_band_pass"] for v in results.values() if v["checkpoints"]),
                  powered_release_qualified=False, preserved_files=len(saved),
                  web_hmi_sha256=sha256((OUT/"web_hmi/server.py").read_bytes()).hexdigest(),
                  images_sha256={p.name:sha256(p.read_bytes()).hexdigest() for p in ELF.parent.iterdir()})
    (OUT/"verification.json").write_text(json.dumps(result, indent=2)+'\n')
    print('Verified', NEW, 'PC only')


if __name__ == "__main__":
    main()
