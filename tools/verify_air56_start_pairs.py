"""PC-only reconstruction of the 2336 recording and tests of the compiled successor."""
import json
import math
import shutil
import subprocess
from concurrent.futures import ProcessPoolExecutor

import verify_air56_bootstrap as boot
import verify_air56_lso_adc_window as adc
import verify_air56_vf_comparison as vf
from prepare_air56_start_pairs import BASE, NEW, OUT, ROOT, RUN, digest
from read_air56_lso_capture import (
    AMP, ROW, decode, decode_axis_sample, decode_flux_voltage, decode_start,
    decode_start_pairs, decode_start_windows, page_data,
)
from verify_air56_adc_zero import polarize
from verify_air56_lso_step_window import page
from verify_air56_lso_timing_aspep import Firmware, TIM1
from verify_air56_st_lso_reference import BIN, NAME

CAP = RUN / "capture"
ELF = OUT / "image" / (NAME + ".elf")


def capture():
    epoch, header = page_data((CAP / "page_000.bin").read_bytes(), 0)

    def payload(n):
        return page_data((CAP / f"page_{n:03}.bin").read_bytes(), n, epoch)[1]

    raw = (CAP / "capture.bin").read_bytes()
    meta, rows = decode(raw)
    assert meta["sha256"] == "7148a71f583e03f3873e49bfa1126259006c7aa8375333b702d26802bd899f87"
    assert header + b"".join(payload(i) for i in range(1, (len(rows)+1)//2+1))[:len(rows)*ROW.size] == raw
    start = meta["start_ms"]
    assert start & 65535 == epoch
    record = decode_start(payload(259)+payload(260), start, meta["end_ms"], meta["stop_reason"])
    windows = decode_start_windows(payload(266), start)
    uv, vw = (decode_axis_sample(payload(i), start) for i in (268, 269))
    assert (uv["sector"], vw["sector"]) == (5, 1)
    assert uv["programmed_ccr"] == vw["programmed_ccr"] and all(s["moe"] and s["six_outputs_enabled"] for s in (uv,vw))
    assert windows["accepted"] == 200 and record["magnetization"]["in_band"] == 0
    u, v2 = (uv["measured_A"][k] for k in ("U","V"))
    v1, w = (vw["measured_A"][k] for k in ("V","W"))
    reconstructed, direct = (-u-2*v2)/math.sqrt(3), (w-v1)/math.sqrt(3)
    bus = json.loads((RUN / "trial.json").read_text())["samples"][0]["bp_vdc"]
    ccr = uv["programmed_ccr"]
    return dict(report=meta, windows=windows, levels=decode_flux_voltage(payload(263), start),
                bus_V=bus, programmed_ccr=ccr, ideal_W_minus_V_command_V=bus*(ccr[2]-ccr[1])/adc.TIMER_HALF,
                uv=uv, vw=vw, reconstructed_Id_A=reconstructed, direct_Id_next_period_A=direct,
                measured_V_difference_A=v2-v1)


def model(case):
    adc.startup.NEW = NEW
    diagnostics = {}

    def frozen(link):
        start = link.fw.get(link.trace+12)
        diagnostics.update(decode_start_pairs(page(link,271,start),start))

    args = dict(caps=3, use_adc_irq=True, prepare_feedback=polarize, startup_limit_V=26,
                settled_from_s=3, report_speed_deviation=True, output=frozen)
    if case in ("no_current", "archive_rows", "only_direct_qualifies", "only_reconstructed_qualifies", "sparse_vw"):
        args.update(duration_ms=500, expected_fault=0x10, expect_run=False)
        if case == "archive_rows":
            _, rows = decode((CAP / "capture.bin").read_bytes())
            frames = [(a*AMP, b*AMP, (-a-b)*AMP) for _,a,b,*_ in rows]
            args["sample_currents"] = lambda tick: frames[min((tick-1)//160,len(frames)-1)]
        elif case == "no_current":
            args["sample_currents"] = lambda _: (0,0,0)
        else:
            # Bind to the actual selected sector, independent of wall-clock parity.
            # A false reading in one measurement path alone must never qualify RUN.
            tracker = {}
            def prepare(fw,pwm):
                tracker.update(fw=fw,pwm=pwm)
                return polarize(fw,pwm)
            def samples(tick):
                if case == "sparse_vw":
                    # Emulate valid UV fallback on three of every four periods.
                    tracker["fw"].put(tracker["pwm"]+boot.SECTOR, 0 if tick % 4 == 0 else 4, "B")
                    return (0,-.505*math.sqrt(3)/2,.505*math.sqrt(3)/2)
                direct = tracker["fw"].get(tracker["pwm"]+boot.SECTOR,"B") == 0
                if direct == (case == "only_direct_qualifies"):
                    return (0,-.505*math.sqrt(3)/2,.505*math.sqrt(3)/2)
                return (0,0,0)
            args.update(prepare_feedback=prepare,sample_currents=samples)
    elif case == "nominal_with_loss":
        args["pole_loss"] = 10.9
    else:
        assert case == "nominal"

    result = adc.model_from_timer(ELF, OUT, 326, **args)
    if case == "sparse_vw":
        assert diagnostics["complete_windows"] == 0 and diagnostics["rejected_windows"] == 200
        assert diagnostics["vw_samples"] == 1600 and diagnostics["uv_samples"] == 4800
    else:
        assert diagnostics["complete_windows"] > 0 and diagnostics["rejected_windows"] == 0
    assert min(diagnostics["uv_samples"],diagnostics["vw_samples"]) >= 12*diagnostics["complete_windows"]
    if args.get("expected_fault"):
        assert result["first_run_ms"] is None and 398 <= result["stop_ms"] <= 402
    else:
        assert result["speed_band_pass"] and result["stop_ms"] == 5000 and result["first_fault"] == 0
    return dict(simulation=result, measured_pairs=diagnostics)


def check_exact_frames(evidence):
    uv, vw = evidence["uv"], evidence["vw"]
    zeros = (*uv["used_offsets"], vw["used_offsets"][1], vw["used_offsets"][0])
    boot.NEW = NEW
    link, pwm = boot.bench(ELF, zeros)
    fw = link.fw
    fw.call("R3_2_SwitchOnPWM",pwm)
    fw.put(link.mc+25,4,"B")
    fw.put(fw.sym["air56_stationary_vd"],2918,"h")
    fw.put(pwm+boot.SECTOR,4,"B")
    result = []
    for frame in [uv,vw]*16:
        def inputs(channels):
            assert channels == ((1,7) if frame is uv else (7,6))
            return frame["raw_jdr"]
        boot.conversion(link,pwm,inputs)
        result.append(fw.get(fw.sym["FOCVars"]+10,"h"))
        assert fw.get(TIM1+0x44) & 0x8000 and fw.words(TIM1+0x34,4) == tuple(uv["programmed_ccr"])
    expected = (evidence["reconstructed_Id_A"], evidence["direct_Id_next_period_A"])
    assert all(abs(n*AMP-expected[i%2]) < 2*AMP for i,n in enumerate(result))
    return dict(repetitions_per_frame=16, compiled_Id_counts_UV_VW=result[:2],
                compiled_Id_A_UV_VW=[x*AMP for x in result[:2]])


def apertures():
    fw = Firmware(ELF)
    pwm = fw.sym["PWM_Handle_M1"]
    request = pwm + boot.member(ELF, "StartPairRequest")
    cases = []
    for duties in ((2656,2420,2892),(2656,2420,5000),(5000,2420,2656),(4800,4900,5000)):
        for preference in (0,1,3):
            for i,duty in enumerate(duties):
                fw.put(pwm+80+2*i,duty,"H")
            fw.put(request,preference,"B")
            status = fw.call("R3_2_SetADCSampPointSectX",pwm)
            assert not fw.get(request,"B")
            compares = fw.words(TIM1+0x34,4)
            if preference == 0:
                default_status, default_ccr, default_sector = status, compares, fw.get(pwm+boot.SECTOR,"B")
            assert (status,compares) == (default_status,default_ccr)
            if status == 0:
                sector = fw.get(pwm+boot.SECTOR,"B")
                assert compares[:3] == duties and adc.legal_window(duties,compares[3],sector)
                desired = {0:default_sector,1:4,3:0}[preference]
                assert sector == (desired if adc.legal_window(duties,compares[3],desired) else default_sector)
            cases.append(dict(duties=duties,request=preference,status=status))
    assert any(s["status"] for s in cases)
    return cases


def main():
    ELF.parent.mkdir(exist_ok=True)
    shutil.copyfile(OUT / "STM32CubeIDE/Debug" / ELF.name, ELF)
    for fmt, ext in (("binary",".bin"),("ihex",".hex")):
        subprocess.run([str(BIN/"arm-none-eabi-objcopy"),"-O",fmt,ELF,ELF.with_suffix(ext)],check=True)
    shutil.copyfile(OUT/"build/uno/UNOQ_MOTOR.ino.elf-zsk.bin",ELF.parent/"UNOQ-LSO_CAPTURE.elf-zsk.bin")
    archived = capture()
    frames = check_exact_frames(archived)
    planner = apertures()
    with ProcessPoolExecutor(max_workers=4) as pool:
        cases = {k:pool.submit(model,k) for k in ("nominal","nominal_with_loss","archive_rows","no_current",
                                                  "only_direct_qualifies","only_reconstructed_qualifies","sparse_vw")}
        dwt,_ = Firmware(ELF).off_dwt_fixture()
        assert len(dwt) == 64 and max(dwt) < 4000
        adc.test_ccm_startup(ELF)
        event,before,zeros = boot.evidence()
        for bootstrap in (False,True):
            assert list(boot.replay(ELF,zeros,event,before,bootstrap)) == list(event["phase_counts"])
        models = {k:future.result() for k,future in cases.items()}
    vf.ELF, vf.NEW = ELF, NEW
    commands = vf.wire_checks()
    hmi = adc.load("start_pairs_hmi", OUT/"web_hmi/server.py")
    assert hmi.AppState.trial_command_check(None,"LSO PAGE 271")[0]
    assert not hmi.AppState.trial_command_check(None,"LSO PAGE 272")[0]
    for name in ("air56_st_lso_limits.h","drive_parameters.h","air56_lso_field_guard.h","air56_adc_pair.h"):
        assert digest(OUT/"Inc"/name) == digest(BASE/"Inc"/name)
    archive = json.loads((OUT/"preserved_inputs_sha256.json").read_text())
    for name,expected in archive.items():
        assert digest(ROOT/name) == expected, name
    result = dict(pair=NEW, recorded=archived, exact_ADC_replay=frames, aperture_tests=planner, wire_checks=commands,
                  models=models, previous_overcurrent_still_trips=True, current_limit_A=1.35,
                  off_emulator_cases=len(dwt),off_emulator_max_instructions=max(dwt),
                  hardware_DWT_pending=True, hardware_commands=0, archive_files_verified=len(archive),
                  images_sha256={f.name:digest(f) for f in ELF.parent.iterdir()},passed=True)
    (OUT/"verification.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf8")
    print(json.dumps({k:result[k] for k in ("pair","exact_ADC_replay","off_emulator_cases","archive_files_verified","passed")}))


if __name__ == "__main__":
    main()
