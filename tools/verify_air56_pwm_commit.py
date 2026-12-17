"""Run the old and new Nucleo ELFs against expired PWM frames on a PC."""
import json

from unicorn import UC_HOOK_MEM_WRITE

import verify_air56_break_history as history
import verify_air56_timing_pair as timing
from prepare_air56_pwm_commit import BASE, ELF, OUT, PWM_COMMIT_PAIR
from prepare_air56_scalar_ramp50 import digest
from verify_air56_lso_timing_aspep import Firmware, TIM1

FRAME = (2300, 2500, 2600)
OLD_CCR = (1400, 1500, 1600, 4900)
CCR1 = TIM1 + 0x34
DURATION = 1


def exercise(elf, cause, *, abort_during_write=False):
    fw = Firmware(elf)
    handle = fw.sym["PWM_Handle_M1"]
    fw.put(TIM1 + 0x2c, 5312)
    for index, value in enumerate(FRAME):
        fw.put(handle + 80 + 2*index, value, "H")
    for index, value in enumerate(OLD_CCR):
        fw.put(CCR1 + 4*index, value)
    fw.put(TIM1 + 4, 0x70 if cause == "trgo" else 0)
    fw.put(TIM1 + 0x10, int(cause in ("pending", "idle_pending")))
    if "air56_adc_frame_busy" in fw.sym:
        fw.put(fw.sym["air56_adc_frame_busy"], int(cause != "idle_pending"), "B")
        fw.put(fw.sym["air56_adc_frame_aborted"], int(cause == "aborted"), "B")
    writes = []

    def observe(cpu, access, addr, size, value, data):
        writes.append((addr - CCR1, size, value))
        if abort_during_write and addr == CCR1:
            fw.put(fw.sym["air56_adc_frame_aborted"], 1, "B")

    fw.cpu.hook_add(UC_HOOK_MEM_WRITE, observe, begin=CCR1, end=CCR1 + 15)
    status = fw.call("R3_2_SetADCSampPointSectX", handle)
    return dict(result=status, ccr=fw.words(CCR1, 4), writes=writes)


def verify():
    assert __debug__
    original = BASE / "image" / ELF.name
    before = {}
    after = {}
    for cause in ("normal", "idle_pending", "trgo", "aborted", "pending"):
        before[cause] = exercise(original, cause)
        after[cause] = exercise(ELF, cause)
    for cause in ("normal", "idle_pending"):
        assert after[cause] == before[cause] and after[cause]["result"] == 0
        assert after[cause]["ccr"][:3] == FRAME
    for cause in ("trgo", "aborted", "pending"):
        assert len(before[cause]["writes"]) == 4
        assert after[cause] == dict(result=DURATION, ccr=OLD_CCR, writes=[])
    assert before["trgo"]["result"] == DURATION  # Earlier image reported the error after writing.
    assert exercise(ELF, "normal", abort_during_write=True)["result"] == DURATION

    timing.ELF, timing.PAIR = ELF, PWM_COMMIT_PAIR
    replays = timing.replay_all()
    assert len(replays) == 7 and all(row["outputs_off"] and row["stop_frame"] == 16 for row in replays.values())
    history.timeline.ELF, history.timeline.PAIR = ELF, PWM_COMMIT_PAIR
    break_only = history.break_only()
    assert break_only["preceding_frames"] == 16
    for name in ("Inc/air56_st_lso_limits.h", "Inc/air56_break_adc_timeline.inc", "Src/main.c", "Src/mc_config.c"):
        assert digest(BASE/name) == digest(OUT/name)
    report = dict(pair=PWM_COMMIT_PAIR, baseline_sha256=digest(original), elf_sha256=digest(ELF),
                  before=before, after=after, software_trips=replays, break_history=break_only,
                  overlapping_compare_write_detection=True, hardware_commands=0,
                  archived_incident_caused_by_late_writes=None)
    (OUT / "pc_verification.json").write_text(json.dumps(report, indent=2))
    print("Verified late-frame rejection and unchanged behavior of all seven recorded software trips")


if __name__ == "__main__":
    verify()
