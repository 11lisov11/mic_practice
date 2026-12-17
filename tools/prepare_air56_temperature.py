"""Offline temperature diagnostics. Never opens a board or starts an upload."""
import json
from pathlib import Path
import shutil
import subprocess

from prepare_air56_adc_window import (OUT as BASE, PAIR as OLD, WIRE, TASK, UNO, files,
    build_images, copy_sources, replace_builds, version_peers, once, digest)
import air56_hmi_transaction as ui

ROOT = BASE.parents[1]
OUT = BASE.with_name("air56_temperature_tso_pc")
PANEL = BASE.with_name("air56_temperature_1608")
PAIR = (2026121609, 2026121610)
SKETCH = "UNOQ_MOTOR/UNOQ_MOTOR.ino"


def panel(folder):
    script = folder/"static/app.js"
    html = folder/"static/index.html"
    js = script.read_text(encoding="utf-8")
    helper = Path(__file__).with_name("air56_temperature.js").read_text(encoding="utf-8")
    start = js.index("    if (tempVal) {")
    end = js.index("    currVal.textContent", start)
    assert 'tempV.toFixed(3)' in js[start:end] and js[start:end].count("if (") == 1
    js = js[:start] + "    showIpMTemperature(data);\n\n" + js[end:]
    js = once(js, "function setConnection(ok) {", helper +
              "\nfunction setConnection(ok) {\n  if (!ok) showIpMTemperature(null);")
    script.write_text(js, encoding="utf-8")
    html.write_text(once(html.read_text(encoding="utf-8"), "Радиатор IPM", "Канал температуры IPM"), encoding="utf-8")


def panel_only(target):
    source = ui.snapshot(BASE/"web_hmi")
    assert source == ui.snapshot(BASE.with_name("air56_adc_window_service")/"web_hmi")
    for name, blob in source.items():
        dest = target/"web_hmi"/name
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as f:
            f.write(blob)
    panel(target/"web_hmi")
    return ui.hashes(ui.snapshot(target/"web_hmi"))


def tasks(src):
    # Both MCSDK safety paths still process the original ADC conversion and all faults.
    src = once(src, "static uint16_t air56_vf_millihz;",
               "static uint16_t air56_vf_millihz;\n"
               "static volatile uint16_t air56_pc2_filtered = UINT16_MAX;\n"
               "static volatile uint32_t air56_pc2_tick;")
    calc = "    CodeReturn |= rawValueM1 == UINT16_MAX ? MC_SW_ERROR : (errMask[bMotor] & NTC_CalcAvTemp(&TempSensor_M1, rawValueM1));"
    assert src.count(calc) == 2
    return src.replace(calc, calc + """
    air56_pc2_filtered = rawValueM1 == UINT16_MAX ? UINT16_MAX : TempSensor_M1.hAvTemp_d;
    air56_pc2_tick = HAL_GetTick();""")


def wire(src):
    src = replace_builds(src, OLD, PAIR)
    return once(src, """    air56_uput(p + 19, (uint16_t)(NTC_GetAvTemp_C(&TempSensor_M1) * 10), 2);
    p[21] = 1U | ((current & MC_OVER_TEMP) ? 2U : 0U) |""",
        """    /* 1610 diagnostic packet. PC2 is observable even with the cable open.
     * Do not assert sensor validity. Preserve overtemperature and every SD bit. */
    const uint32_t pc2_time = air56_pc2_tick;
    const uint16_t pc2 = air56_pc2_filtered;
    air56_uput(p + 19, (HAL_GetTick() - pc2_time < 10U && pc2_time == air56_pc2_tick)
                        ? pc2 : UINT16_MAX, 2);
    p[21] = ((current & MC_OVER_TEMP) ? 2U : 0U) |""")


def sketch(src):
    return once(src, """    g_bp_temp_v = 0.0f;
    g_bp_temp_c = ((float)(int16_t)g_bp_temp_raw) * 0.1f;""",
        """    if (g_bp_fw_build == 2026121610U) {
      // Filtered ADC in the native 16-bit MCSDK scale. No verified thermometer.
      g_bp_temp_flags &= (uint8_t)~BP_TEMP_FLAG_VALID;
      g_bp_temp_v = (g_bp_temp_raw == UINT16_MAX) ? 0.0f : g_bp_temp_raw * (BP_TEMP_VREF / 65536.0f);
      // SW3 1-2. DS10424 table 9, figure 7. Nominal LVIC estimate only.
      // A detached PC2 also produces a finite signal. Never validate it by amplitude.
      const float estimate = 25.0f + (g_bp_temp_v - BP_TEMP_TSO_V25) * 1000.0f / BP_TEMP_TSO_MV_PER_C;
      // The numeric RPC cannot carry null. Keep out-of-model codes invalid.
      g_bp_temp_c = (estimate >= 0.0f && estimate <= 125.0f) ? estimate : 0.0f;
    } else {
      g_bp_temp_v = 0.0f;
      g_bp_temp_c = ((float)(int16_t)g_bp_temp_raw) * 0.1f;
    }""")


def server(src):
    for a,b in (("Uno 1607 и Nucleo 1608","Uno 1609 и Nucleo 1610"),
                ("For the 1607/1608","For the 1609/1610"),(".1607-1608.json",".1609-1610.json")):
        src = once(src,a,b)
    key = '        data["air56_operator_schema"] = 1'
    src = once(src,key,key+'''
        if data.get("mc_fw_build") == 2026121610:
            raw = data.get("mc_temp_raw")
            age = data.get("mc_temp_age_ms")
            fresh = (type(raw) is int and 0 <= raw < 65535 and type(age) is int and
                     0 <= age < 300 and data.get("mc_transport_fault") == 0 and
                     data.get("mc_mcsdk_telemetry") == 1 and data.get("mc_temp_valid") == 0)
            data["mc_temp_sensor_verified"] = False
            data["mc_temperature_measured_c"] = None
            data["mc_pc2_filtered_d"] = raw if fresh else None
            v = raw * 3.3 / 65536 if fresh else None
            data["mc_pc2_estimated_v"] = v
            data["mc_temp_model"] = "TSO nominal, SW3 1-2"
            estimate = 25 + (v - 1.16) / 0.018 if fresh else None
            reported = data.get("mc_temp_c")
            plausible = (fresh and 0 <= estimate <= 125 and type(reported) in (float, int)
                         and abs(reported - estimate) < 0.11 and data.get("mc_temp_fault") == 0)
            data["mc_tso_estimated_c"] = round(estimate, 1) if plausible else None''')
    compile(src, "server.py", "exec")
    return src


def stage():
    assert files(BASE) == json.loads((BASE/"prebuild.json").read_bytes())
    copy_sources(BASE, OUT)
    version_peers(OUT, OLD, PAIR)
    for name, transform in ((WIRE,wire), (TASK,tasks), (SKETCH,sketch), ("web_hmi/server.py",server)):
        path = OUT/name
        path.write_text(transform(path.read_text(encoding="utf-8")),encoding="utf-8")
    panel(OUT/"web_hmi")
    app = OUT/"web_hmi/static/app.js"
    js = once(app.read_text(encoding="utf-8"), '      return show("Датчик не подтверждён · PC2 ≈ " + volts + " В",',
        '''      const tso = data.mc_tso_estimated_c;
      const note = Number.isFinite(tso) && tso >= 0 && tso <= 125 &&
        data.mc_temp_sensor_verified === false && Number.isFinite(c) && Math.abs(tso-c) < 0.2
        ? " · оценка TSO ≈ " + tso.toFixed(1).replace(".", ",") + " °C" : "";
      return show("Датчик не подтверждён · PC2 ≈ " + volts + " В" + note,''')
    app.write_text(js,encoding="utf-8")
    (OUT/"prebuild.json").write_text(json.dumps(files(OUT), indent=2))


if __name__ == "__main__":
    if not __debug__ or OUT.exists():
        raise RuntimeError("Require assertions and a new output directory")
    stage()
    subprocess.run(["node","--check",OUT/"web_hmi/static/app.js"],check=True)
    build_images(OUT)
    shutil.copyfile(OUT/"build/uno/UNOQ_MOTOR.ino.elf-zsk.bin", OUT/"image"/UNO)
    print(PAIR, {p.name:digest(p) for p in (OUT/"image").glob("*")})
