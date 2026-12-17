"""Replay PC2 and the recorded first trip on the actual ARM image using Unicorn."""
import json
from pathlib import Path
import tempfile
import textwrap
import subprocess
from unittest.mock import patch
from prepare_air56_temperature import OUT, BASE, PAIR, SKETCH, files, digest
from install_air56_temperature_panel import TEST, verify_ui
import verify_air56_adc_window as v

ELF = OUT/"image"/v.ELF.name


def packets(samples):
    link = v.fixture.UnoExchange(ELF, PAIR[1], caps=3)
    fw = link.fw
    records = []
    def check(raw, flags):
        frame = link.send()[0]
        assert int.from_bytes(frame[19:21],"little") == raw and frame[21] == flags, frame.hex()
        records.append([link.now,raw,flags])
    check(65535,156)
    for row in samples:
        raw = row["hAvTemp_d"]
        fw.put(link.s["air56_pc2_filtered"], raw, "H")
        fw.put(link.s["air56_pc2_tick"], link.now)
        check(raw,156)
    fw.call("MCI_FaultProcessing",link.mc,8,0)
    for _ in range(8):
        check(raw,158)
    check(65535,158)
    return records


def uno():
    # Compile the actual decoder branch, including the compatibility path.
    src = (OUT/SKETCH).read_text(encoding="utf-8")
    a = src.index("  g_bp_temp_raw = (uint16_t)rx[19]")
    b = src.index("  } else {\n    if (g_bp_temp_raw > 4095U)",a)
    constants = "\n".join(line for line in src.splitlines() if line.startswith(
        ("static const float BP_TEMP_TSO_", "static const float BP_TEMP_VREF ")))
    code = constants + r"""
#include <stdint.h>
#include <assert.h>
#include <stdbool.h>
#include <math.h>
int main(void) {
  const int BP_TEMP_FLAG_VALID = 1;
  bool g_bp_mcsdk_telemetry = true;
  uint8_t rx[43]={0}, g_bp_temp_flags;
  uint16_t g_bp_temp_raw;
  float g_bp_temp_v, g_bp_temp_c;
  for (uint32_t i=0;i<65536;i++) {
   for (unsigned j=0;j<2;j++) {
    uint32_t g_bp_fw_build=j?2026121610U:2026121608U;
    rx[19]=i; rx[20]=i>>8; rx[21]=159;
""" + src[a:b] + r"""
    }
    assert(g_bp_temp_raw==i && g_bp_temp_flags==(j?158:159));
    if (!j) { assert(g_bp_temp_v==0 && g_bp_temp_c==((int16_t)i)*0.1f); continue; }
    if (i==65535) { assert(g_bp_temp_v==0 && g_bp_temp_c==0); continue; }
    assert(fabs(g_bp_temp_v - i*3.3/65536)<0.000001);
    double expected = 25.0 + (i*3.3/65536 - 1.16)/0.018;
    if (expected < 0 || expected > 125) expected = 0;
    assert(fabs(g_bp_temp_c-expected)<0.00005);
   }
  }
  return 0;
}
"""
    with tempfile.TemporaryDirectory() as work:
        path = Path(work)/"decode.c"
        path.write_text(code,encoding="utf-8")
        exe = path.with_suffix(".exe")
        subprocess.run(["gcc","-O2","-Wall","-Werror",path,"-o",exe,"-lm"],check=True)
        subprocess.run([exe],check=True)
    return 131072


def api():
    src = (OUT/"web_hmi/server.py").read_text(encoding="utf-8")
    pos = src.index('        if data.get("mc_fw_build") == 2026121610:',src.index("def _handle_status(self)"))
    code = textwrap.dedent(src[pos:src.index('        data["air56_clear_available"]',pos)])
    for raw,age,transport,reported,fault,expected,tso in [
            (10256,9,0,0,0,10256,None),(65535,9,0,0,0,None,None),
            (23037,300,0,25,0,None,None),(23037,9,1,25,0,None,None),
            (None,9,0,25,0,None,None),(True,0,0,25,0,None,None),
            (23037,9,0,25,0,23037,25.0),(23037,9,0,25,1,23037,None),
            (23037,9,0,55,0,23037,None),(65534,9,0,0,0,65534,None)]:
        data = dict(mc_fw_build=PAIR[1],mc_temp_raw=raw,mc_temp_age_ms=age,
                    mc_mcsdk_telemetry=1,mc_temp_valid=0,mc_transport_fault=transport,
                    mc_temp_c=reported,mc_temp_fault=fault)
        exec(code, {"data":data})
        assert data["mc_temp_sensor_verified"] is False and data["mc_temperature_measured_c"] is None
        assert data["mc_pc2_filtered_d"]==expected
        assert data["mc_tso_estimated_c"]==tso
        assert data["mc_pc2_estimated_v"]==(None if expected is None else expected*3.3/65536)
    assert "bp_vbus_valid=1, bp_temp_valid=1, bp_softstart_ready=1" in src


def main():
    if not __debug__: raise RuntimeError("Enable assertions")
    for folder in (BASE, OUT):
        assert files(folder)==json.loads((folder/"prebuild.json").read_bytes())
    verify_ui(OUT, PAIR)
    api()
    samples = json.loads(TEST.with_name("pc2_readback.json").read_bytes())["samples"]
    proof = dict(pair=PAIR,pc_only=True,installed=False,images={p.name:digest(p) for p in (OUT/"image").iterdir()},
                 tick_adc_flags=packets(samples),decoder_cases=uno(),sw3="1-2 TSO assumed",
                 sensor_verified=False,model="1.16 V at 25 C, 18 mV/C nominal")
    for name in ("Inc/power_stage_parameters.h","Inc/drive_parameters.h","Inc/parameters_conversion.h"):
        assert digest(BASE/name)==digest(OUT/name)
    assert digest(OUT/"image"/ELF.with_suffix(".bin").name)==digest(
        BASE.with_name("air56_temperature_pc")/"image"/ELF.with_suffix(".bin").name)
    with patch.object(v, "PAIR", PAIR):
        proof["fault_replay"] = v.replay(ELF, PAIR)
    assert not v.slot(ELF,5160,True)
    cases = [0,1,4000,4999,5160,5184,5210,5290,5311,5312,5512,5568,6300,9300,9840,9856,10500,10623]
    for pos in cases:
        w=v.slot(ELF,pos)
        assert len(w)==1 and w[0][2:]==[True,0,0] and 720<w[0][1]<=5056
    proof["adc_cases"]=len(cases)+1
    proof["ccm_size"]=v.test_ccm_startup(ELF)
    f=v.Firmware(ELF)
    proof["ccm_remaining"]=0x10002800-f.sym["__air56_cpu_bss_end"]
    proof["sram_after_reserve"]=f.sym["_estack"]-f.sym["_end"]-0x600
    assert min(proof["ccm_remaining"],proof["sram_after_reserve"])>=0
    _,before=v.profile(v.ELF)
    _,after=v.profile(ELF)
    assert before==after
    proof["same_off_vectors"]=len(after)
    (OUT/"verification.json").write_text(json.dumps(proof,indent=2))
    print(proof)


if __name__=="__main__":
    main()
