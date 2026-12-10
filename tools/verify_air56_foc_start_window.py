"""Verify the compiled FOC magnetization change without operating the drive."""
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
import math
import shutil
import struct
import subprocess

from prepare_air56_foc_start_window import NATIVE, NEW, OUT, ROOT
from read_air56_lso_capture import AMP, decode, decode_start_windows
import verify_air56_lso_adc_window as adc
import verify_air56_vf_comparison as vf
from verify_air56_lso_step_window import page
from verify_air56_st_lso_reference import BIN, NAME

ELF = OUT / 'image' / f'{NAME}.elf'
RECORDED = OUT.parent / 'lso_2324_5hz_20261127_130902_346433/capture'


def model(variant):
    adc.startup.NEW = NEW
    f = {}
    if variant == 'vf':
        vf.NEW, vf.ELF, vf.OUT = NEW, ELF, OUT
        return vf.model(1)

    def collect(link):
        start = link.fw.get(link.trace + 12)
        f.update(decode_start_windows(page(link, 266, start), start))

    def observe(link, _):
        fw, syms = link.fw, link.s
        if fw.get(link.mc + 25, 'B') == 4 and not fw.get(syms['air56_start_q_enabled'], 'B'):
            assert fw.get(syms['FOCVars'] + 18, 'h') == 0  # Vqd.q during initial flux acquisition.

    if variant == 'recorded_2324':
        baseline, rows = decode((RECORDED / 'capture.bin').read_bytes())
        assert baseline['elapsed_ms'] == 413 and baseline['first_fault'] == 0x10
        currents = [(ia * AMP, ib * AMP, (-ia - ib) * AMP) for _, ia, ib, *_ in rows]
        result = adc.model_from_timer(ELF, OUT, 325, duration_ms=500, caps=3,
            expect_run=False, startup_limit_V=18, expected_fault=0x10,
            sample_currents=lambda tick: currents[min((tick-1)//160, len(currents)-1)],
            use_adc_irq=True, output=collect, observe_command=observe)
        assert abs(result['stop_ms'] - 400) <= 2
        assert f['neutral_q_samples'] == f['samples'] and f['max_id_A'] < .354
    else:
        result = adc.model_from_timer(ELF, OUT, 325, pole_loss=float(variant), caps=3,
            use_adc_irq=True, output=collect, observe_command=observe,
            startup_limit_V=26, settled_from_s=3)
        assert 0 < f['neutral_q_samples'] < f['samples']
        assert result['first_run_ms'] < 400
    assert f['accepted'] and f['min_samples'] >= 24 and f['max_samples'] <= 40
    return dict(result, window=f)


def bad_windows():
    adc.startup.NEW = NEW
    result = {}
    for case, n, sum_id, last_id in (('partial', 1, 843, 843), ('oversized', 41, 843*41, 843),
                                       ('one_large_tail', 32, 843, 843)):
        link, step, frozen = adc.startup.startup_fixture(ELF, caps=3)
        fw, syms = link.fw, link.s
        for ms in range(2, 402, 2):
            fw.cpu.mem_write(syms['air56_start_window'], struct.pack('<iiHxx', sum_id, 0, n))
            fw.cpu.mem_write(syms['air56_start_latest'], struct.pack('<hhhhIHxx', 0, last_id, 0, 2918, 0, 4))
            step(ms, 843)
            assert fw.get(link.mc+25, 'B') != 6
        step(402, 843)
        trace = frozen()
        assert trace['terminal_faults'] == 0x10 and not trace['entered_run']
        fw_mask = fw.get(syms['air56_start_q_enabled'], 'B')
        valid, invalid = fw.words(syms['air56_avg_diag']+8, 2)
        assert not fw_mask and valid==(200 if case=='one_large_tail' else 0) and invalid==200-valid
        result[case] = dict(accepted=valid, rejected=invalid, run=False, fault=0x10)
    return result


def stage_images():
    ELF.parent.mkdir(exist_ok=True)
    shutil.copyfile(OUT/'STM32CubeIDE/Debug'/ELF.name, ELF)
    for fmt, ext in (('binary','bin'), ('ihex','hex')):
        subprocess.run([str(BIN/'arm-none-eabi-objcopy.exe'), '-O', fmt, str(ELF),
                        str(ELF.with_suffix('.'+ext))], check=True, timeout=20)
    shutil.copyfile(OUT/'build/uno/UNOQ_MOTOR.ino.elf-zsk.bin', ELF.parent/'UNOQ-LSO_CAPTURE.elf-zsk.bin')


def main():
    stage_images()
    with ProcessPoolExecutor(max_workers=4) as pool:
        cases = {case:pool.submit(model,case) for case in ('0.0','10.9','vf','recorded_2324')}
        rejected = bad_windows()
        vf.NEW, vf.ELF, vf.OUT = NEW, ELF, OUT
        protocol = vf.wire_checks()
        trip = vf.scalar_overcurrent()
        simulated_cycles,_ = adc.Firmware(ELF).off_dwt_fixture()
        assert len(simulated_cycles)==64 and max(simulated_cycles)<4000
        models = {case: task.result() for case, task in cases.items()}
    adc.test_ccm_startup(ELF)
    for name in ('Inc/air56_st_lso_limits.h', 'Inc/air56_lso_capture.h', 'Inc/air56_lso_field_guard.h',
                 'Inc/air56_adc_pair.h','Inc/drive_parameters.h','Src/stm32g4xx_mc_it.c','Src/pwm_common.c'):
        assert (OUT/name).read_bytes()==(NATIVE/name).read_bytes(), name
    hmi_path = OUT/'web_hmi/server.py'
    hmi = adc.load('foc_current_window_hmi',hmi_path)
    assert hmi.AppState.trial_command_check(None,'LSO PAGE 266')[0]
    assert not hmi.AppState.trial_command_check(None,'LSO PAGE 267')[0]
    saved = json.loads((OUT/'preserved_inputs_sha256.json').read_text())
    for name,digest in saved.items():
        assert sha256((ROOT/name).read_bytes()).hexdigest()==digest, name
    result = dict(passed=True, pair=NEW, hardware_commands=0, installed=False,
        DWT_limit=4000, ADC_age_limit_us=2000, off_emulated_cases=len(simulated_cycles),
        off_emulated_max_instructions=max(simulated_cycles), actual_target_DWT_pending=True,
        replay_scope='stored last current vector per 10 ms window, no reconstructed ADC transients',
        models=models, invalid_windows=rejected, protocol=protocol, raw_overcurrent=trip,
        preserved_files=len(saved), web_hmi_sha256=sha256(hmi_path.read_bytes()).hexdigest(),
        images_sha256={p.name:sha256(p.read_bytes()).hexdigest() for p in ELF.parent.iterdir()})
    (OUT/'verification.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')
    print(json.dumps({k:result[k] for k in ('passed','pair','models','invalid_windows','off_emulated_max_instructions','preserved_files')}))


if __name__ == '__main__':
    main()
