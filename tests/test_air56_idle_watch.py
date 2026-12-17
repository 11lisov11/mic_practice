import sys
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from air56_release_guard import passive_frame_progress
from air56_trip_timing import replay_offsets
from audit_air56_idle_watch import decode_watch


def snapshot(seq,good=65535):
    return dict(bp_seq=seq,mc_seq=seq,mc_live_reply_sequence=seq,mc_good=good,
                mc_age_ms=10,bp_age_ms=10,mc_rsp_age_ms=10,bp_rsp_age_ms=10)


def test_saturation_is_not_a_lost_connection():
    assert passive_frame_progress(snapshot(10,31),snapshot(12,33))==2
    assert passive_frame_progress(snapshot(255),snapshot(0)) is None
    assert passive_frame_progress(snapshot(32,65534),snapshot(32)) is None
    for bad in [snapshot(9), snapshot(10,1), dict(snapshot(10),bp_seq=9),
                dict(snapshot(10),mc_age_ms=300), dict(snapshot(10),mc_seq=True)]:
        with pytest.raises(RuntimeError):
            passive_frame_progress(snapshot(9),bad)
    with pytest.raises(RuntimeError):
        passive_frame_progress(snapshot(9,12),snapshot(10,12))


def test_idle_peak_rejects_incomplete_transfers():
    sample = [201014794,16000,100491398,2180022768,2638714976,2560,96584095,
              2174779792,2090892432,2158002352,1,4077200861,4075301067,19992992,1,0,0]
    event=decode_watch(sample)
    assert event["delta_codes"]==[[-80,-80],[66,64]]
    assert event["dwt_residual_ticks"]==3 and event["nominal_age_s"]>244
    assert event["down"] and event["cnt_after_read"]==4512
    for idx,value in ((0,3),(1,100),(5,0),(6,0),(7,1),(10,0),(14,2),(16,1)):
        changed=sample.copy()
        changed[idx]=value
        with pytest.raises(RuntimeError):
            decode_watch(changed)
    sample[4]+=1000
    assert decode_watch(sample)["nominal_age_s"] is None


def test_replay_legacy_offset_requires_consensus_and_build():
    trip=dict(sampling_sector=1,adc_phases=("V","W"),offset_counts=(33090,33044,33124))
    rows=[dict(sector=1,adc1_phase="V",adc2_phase="W",adc1=33664,adc2=34848,
               ia=2341,ib=-617) for _ in range(16)]
    assert replay_offsets(2026121202,trip,rows)==(33090,33047,33124)
    assert trip["offset_counts"][1]==33044
    for native,history in [(2026121204,rows),(2026121202,rows[:-1]),
                           (2026121202,[dict(rows[0],ib=-616)]+rows[1:])]:
        with pytest.raises(ValueError):
            replay_offsets(native,trip,history)
