"""Build the 1603/1604 candidate from the verified offline 1601/1602 snapshot."""
import json
import shutil

from air56_break_adc_timeline import COLD_DWT_PAIR as PAIR
from prepare_air56_break_history import copy_sources, replace_builds, version_peers, build_images
from prepare_air56_vf_scurve import (PAIR as OLD, OUT as BASE, ELF as PRIOR_ELF, ROOT, WIRE,
                                     UNO, once, digest, fingerprint as source_hashes)

OUT = BASE.with_name("air56_cold_dwt_pc")
ELF = OUT / "image" / PRIOR_ELF.name
LINK = "STM32CubeIDE/STM32G431RBTX_FLASH.ld"
LSO = "MCSDK_v6.4.2-Full/MotorControl/MCSDK/MCLibACIM/Any/Src/acim_lso_foc.c"
GUARD = "Inc/air56_lso_field_guard.h"
TASKS = "Src/mc_tasks.c"
RX = "UNOQ_MOTOR/research_wire.h"
SKETCH = "UNOQ_MOTOR/UNOQ_MOTOR.ino"
SERVER = "web_hmi/server.py"


def fingerprint(directory):
    return {**source_hashes(directory), LINK: digest(directory / LINK)}


def field(text):
    # The nano-library memset loop clears 32 bytes before overwriting 24.
    # Spell out all members including the two words reserved for publication.
    text = once(text, """    *fault = (air56_field_fault){ .reason = AIR56_FIELD_NONFINITE, .samples = guard->frames + 1U,
      .field_hz = field_rad_s / AIR56_FIELD_RAD_PER_TURN,
      .rotor_hz = rotor_rad_s / AIR56_FIELD_RAD_PER_TURN,
      .reference_hz = speed_ref_hz, .flux_counts = guard->flux_counts };""",
    """    fault->magic = 0U;
    fault->start_ms = 0U;
    fault->reason = AIR56_FIELD_NONFINITE;
    fault->samples = guard->frames + 1U;
    fault->field_hz = field_rad_s / AIR56_FIELD_RAD_PER_TURN;
    fault->rotor_hz = rotor_rad_s / AIR56_FIELD_RAD_PER_TURN;
    fault->reference_hz = speed_ref_hz;
    fault->measured_slip_hz = 0.0f;
    fault->flux_counts = guard->flux_counts;""")
    return once(text, """    *fault = (air56_field_fault){ .reason = reason, .samples = AIR56_FIELD_WINDOW,
      .field_hz = field, .rotor_hz = rotor, .reference_hz = reference,
      .measured_slip_hz = slip, .flux_counts = flux };""",
    """    fault->magic = 0U;
    fault->start_ms = 0U;
    fault->reason = reason;
    fault->samples = AIR56_FIELD_WINDOW;
    fault->field_hz = field;
    fault->rotor_hz = rotor;
    fault->reference_hz = reference;
    fault->measured_slip_hz = slip;
    fault->flux_counts = flux;""")


def tasks(text):
    text = once(text, "bool AIR56_OffDwtReady(void)", """/* Published only after a full case. No writes in any timed interval. */
static volatile uint32_t air56_off_peak_detail;

bool AIR56_OffDwtReady(void)""")
    return once(text, "  if (worst > air56_off_dwt.max_cycles) { air56_off_dwt.max_cycles = worst; }",
    """  if (worst > air56_off_dwt.max_cycles)
  {
    air56_off_peak_detail = 0x56000000U | index | (irq_case.iteration << 6) |
        (irq_case.path << 9) | ((irq_case.systick != 0U) << 11) |
        ((irq_case.systick > 4095U ? 4095U : irq_case.systick) << 12);
    air56_off_dwt.max_cycles = worst;
  }""")


def wire(text):
    text = replace_builds(text, OLD, PAIR)
    return once(text, "    p[38] = (uint8_t)air56_off_dwt.cases_done;", """    p[38] = (uint8_t)air56_off_dwt.cases_done;
    /* Only a failed OFF test can tag the unused estimate slot. Never an RPM. */
    if (!pwm && !air56_lso_trace.magic && !p[17] && !p[31] &&
        p[38] == AIR56_DWT_CASES && air56_off_dwt.failures &&
        air56_off_dwt.max_cycles > AIR56_LSO_FAST_CYCLES)
    {
        air56_uput(p + 27, air56_off_peak_detail, 4);
    }""")


def receiver(text):
    text = once(text, "observer_cycles,profile_crc;", "observer_cycles,profile_crc,off_peak;")
    return once(text, " r->estimate_valid=p[17];", """ r->estimate_valid=p[17];
 r->off_peak=0;
 if(peer==2026121604U && !p[17] && !p[15] && !p[31] && p[36]==0 &&
    p[37]==1 && p[38]==64 && r->fast_cycles>4000U &&
    (raw>>24)==0x56U && ((raw>>9)&3U)!=0U){
   r->off_peak=raw;
   rpm=0.0f;
 }""")


def sketch(text):
    marker = '    s += " algorithm_observer_cycles=";s += String((unsigned long)g_research_caps.observer_cycles);'
    return once(text, marker, marker + """
    if (g_research_caps.off_peak) {
      s += " off_peak=";s += String((unsigned long)g_research_caps.off_peak);
    }""")


def server(text):
    for old, new in (("Uno 1601 и Nucleo 1602", "Uno 1603 и Nucleo 1604"),
                     ("For the 1601/1602", "For the 1603/1604"),
                     (".1601-1602.json", ".1603-1604.json")):
        text = once(text, old, new)
    text = once(text, "def _vbus_calibration_identity_matches(", """def _off_peak(kv):
    raw = int(kv.get("off_peak", "0"))
    path = (raw >> 9) & 3
    if (raw >> 24 != 0x56 or not path or kv.get("foc_timing_fault") != "1"
            or kv.get("foc_timing_cases") != "64" or int(kv.get("algorithm_fast_cycles", "0")) <= 4000):
        return None
    return dict(case=raw & 63, iteration=(raw >> 6) & 7,
                path=("unknown", "FOC", "VF", "START")[path],
                systick_seen=bool(raw & 2048), systick_cycles_capped=(raw >> 12) & 4095)


def _vbus_calibration_identity_matches(""")
    marker = '                "algorithm_observer_cycles": int(kv.get("algorithm_observer_cycles","0")),'
    return once(text, marker, marker + '\n                "off_peak": _off_peak(kv),')


def linker(text):
    return once(text, "    *(.text.ACIM_LSO_CalcAngle .text.ACIM_LSO_GetElAngle .text.PI_Float_Calc)",
        """    *(.text.AIR56_LsoStep .text.ACIM_LSO_CalcAngleVoltage)
    *(.text.ACIM_LSO_CalcAngle .text.ACIM_LSO_GetElAngle .text.PI_Float_Calc)""")


def observer(text):
    return once(text, "static void AIR56_LsoStep(",
        "static __attribute__((noinline, noclone)) void AIR56_LsoStep(")


def stage(target):
    proof = json.loads((BASE/"regression.json").read_bytes())
    assert proof["pair"] == list(OLD) and proof["result"]["pwm_windows"] == 115712
    assert digest(PRIOR_ELF) == proof["images"][PRIOR_ELF.name]
    assert source_hashes(BASE) == json.loads((BASE/"prebuild.json").read_bytes())
    copy_sources(BASE, target)
    version_peers(target, OLD, PAIR)
    for name, transform in ((GUARD, field), (TASKS, tasks), (LSO, observer), (LINK, linker),
                            (WIRE, wire), (RX, receiver), (SKETCH, sketch), (SERVER, server)):
        p = target/name
        p.write_text(transform(p.read_text(encoding="utf-8")),encoding="utf-8")
    (target/"prebuild.json").write_text(json.dumps(fingerprint(target),indent=2))


if __name__ == "__main__":
    if not __debug__ or OUT.exists():
        raise RuntimeError("Enable assertions and use a new directory")
    stage(OUT)
    build_images(OUT)
    shutil.copyfile(OUT/"build/uno/UNOQ_MOTOR.ino.elf-zsk.bin", OUT/"image"/UNO)
    assert fingerprint(OUT) == json.loads((OUT/"prebuild.json").read_bytes())
    print("Offline build", PAIR, OUT)
