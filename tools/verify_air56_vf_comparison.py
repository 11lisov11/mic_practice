"""Run the compiled V/f and LSO on the PC timer and motor fixture."""
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
import math
import shutil
import struct
import subprocess

from prepare_air56_vf_comparison import BASE, NEW, OUT, ROOT
import verify_air56_lso_adc_window as adc
from verify_air56_lso_timing_aspep import DWT, TIM1
from verify_air56_lso_uno_capture import UnoExchange
from verify_air56_st_lso_reference import BIN, NAME

ELF = OUT / 'image' / f'{NAME}.elf'


def model(algorithm):
    adc.startup.NEW = NEW
    frequencies = {}

    def sample(link, elapsed):
        fw = link.fw
        if algorithm == 1:
            assert fw.get(TIM1 + 0x44) & 0x8000
            if elapsed in (500, 1000, 4000):
                frequencies[elapsed] = fw.get(link.s['air56_vf_millihz'], 'H')

    result = adc.model_from_timer(ELF, OUT, 325, duration_ms=5000,
        expect_run=algorithm == 2, startup_limit_V=26, observe_command=sample,
        settled_from_s=3, use_adc_irq=True, algorithm=algorithm, caps=3,
        rpm_range=(200, 305) if algorithm == 1 else (285, 315))
    if algorithm == 1:
        assert 4900 <= frequencies[1000] <= 5000 and frequencies[4000] == 5000
        assert 2400 <= frequencies[500] <= 2500
        assert math.isclose(result['start_phase_voltage_vector_peak_V'], 15.0, abs_tol=.15)
        assert all(row['observer_rpm'] == 0 for row in result['checkpoints'])
    return dict(result, vf_frequency_mHz=frequencies)


def scalar_overcurrent():
    adc.startup.NEW = NEW

    def current(tick):
        return (1.5, -.75, -.75) if tick >= 640 else (0, 0, 0)

    result = adc.model_from_timer(ELF, OUT, 325, duration_ms=100,
        expect_run=False, expected_fault=0x40, sample_currents=current,
        use_adc_irq=True, algorithm=1, caps=3)
    assert result['stop_ms'] == 40
    return result


def wire_checks():
    command = lambda algorithm: struct.pack('<BBIBB', 3, algorithm, 0, 1, 0xa6)

    def selected_vf():
        link = UnoExchange(ELF, NEW[1], caps=3)
        assert link.qualify_link_and_bus()[5] == 2
        assert link.send(8, 0, command(1))[1][5] == 1
        return link

    assert not selected_vf().start(6)
    rejected = selected_vf().send(3, 1, struct.pack('<I', 5100))
    assert not rejected or rejected[1][31] == 0
    link = selected_vf()
    fw = link.fw
    assert link.start(3)
    fw.put(link.mc + 25, 4, 'B')
    fw.put(TIM1 + 0x44, fw.get(TIM1 + 0x44) | 0x8000)
    assert link.send(8, 0, command(2))[1][5] == 1
    assert link.send(3, 1, struct.pack('<I', 5000))[1][17] == 0
    link.send()
    assert not fw.get(TIM1 + 0x44) & 0x8000
    assert not link.start(3)
    return dict(default='FOC', vf_ack=True, wrong_mode_rejected=True,
                excess_frequency_rejected=True, live_switch_rejected=True,
                rotor_estimate_unavailable_in_vf=True, stop_disables_pwm=True,
                previous_capture_cannot_be_overwritten=True)


def stage_images():
    ELF.parent.mkdir(exist_ok=True)
    shutil.copyfile(OUT / 'STM32CubeIDE/Debug' / ELF.name, ELF)
    for fmt, ext in (('binary', 'bin'), ('ihex', 'hex')):
        subprocess.run([str(BIN / 'arm-none-eabi-objcopy.exe'), '-O', fmt, str(ELF),
                        str(ELF.with_suffix('.' + ext))], check=True, timeout=20)
    shutil.copyfile(OUT / 'build/uno/UNOQ_MOTOR.ino.elf-zsk.bin',
                    ELF.parent / 'UNOQ-LSO_CAPTURE.elf-zsk.bin')


def main():
    stage_images()
    with ProcessPoolExecutor(max_workers=2) as pool:
        trials = [pool.submit(model, algorithm) for algorithm in (1, 2)]
        wire = wire_checks()
        trip = scalar_overcurrent()
        cycles, _ = adc.Firmware(ELF).off_dwt_fixture()
        assert len(cycles) == 64 and max(cycles) < 4000
        models = dict(zip(('VF', 'FOC'), (trial.result() for trial in trials)))
    for name in ('Inc/air56_st_lso_limits.h', 'Inc/air56_lso_capture.h',
                 'Inc/air56_lso_field_guard.h', 'Inc/air56_adc_pair.h',
                 'Inc/current_adc_window_plan.h', 'Inc/drive_parameters.h',
                 'Src/stm32g4xx_mc_it.c', 'Src/pwm_common.c', 'Src/mc_interface.c'):
        assert (OUT / name).read_bytes() == (BASE / name).read_bytes(), name
    preserved = json.loads((OUT / 'preserved_inputs_sha256.json').read_text())
    for name, digest in preserved.items():
        assert sha256((ROOT / name).read_bytes()).hexdigest() == digest, name
    hmi = OUT / 'web_hmi/server.py'
    server = adc.load('vf_comparison_hmi', hmi)
    status = dict(zip(('fw_build', 'mc_fw_build'), NEW), research_native_valid=1,
                  research_native_caps=3, algorithm_qualification=128,
                  foc_experiment_flags=1, foc_timing_fault=0)
    hmi_modes = [mode['id'] for mode in server.research_catalog(status) if mode['hardware_ready']]
    assert hmi_modes == ['VF_FIXED', 'FOC_FIXED']
    report = dict(passed=True, pair=NEW, hardware_commands=0, installed=False,
        DWT_limit=4000, ADC_age_limit_us=2000, offtime_emulator_max=max(cycles),
        actual_target_DWT_pending=True, wire=wire, models=models, overcurrent=trip, hmi_modes=hmi_modes,
        preserved_files=len(preserved), web_hmi_sha256=sha256(hmi.read_bytes()).hexdigest(),
        images_sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in ELF.parent.iterdir()})
    (OUT / 'verification.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
