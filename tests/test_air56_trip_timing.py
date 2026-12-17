import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"tools"))
from air56_trip_timing import analyze_history
from air56_capture_archive import save_trip_history
from air56_break_adc_timeline import TIMING_PAIR
from air56_release_guard import require_web_preflight


@pytest.mark.parametrize("bad", [None, {}, {"server_verified": True},
                                 {"server_verified": False, "calibration_valid_for_pair": True},
                                 {"server_verified": True, "calibration_valid_for_pair": False},
                                 {"server_verified": True, "calibration_valid_for_pair": 1}])
def test_programming_requires_valid_calibration(bad):
    with pytest.raises(RuntimeError):
        require_web_preflight(bad)
    require_web_preflight(dict(server_verified=True, calibration_valid_for_pair=True))


def samples():
    return [dict(sector=1, ccr_sample=5184, down=True, cnt=5150, bootstrap=0,
                 sequence=i+1, cycles=i*10624, adc1=33024, adc2=33120,
                 adc1_phase="V", adc2_phase="W") for i in range(16)]


def test_observation_lag_sign_and_ties():
    rows = samples()
    rows[7]["cnt"] -= 15
    rows[8]["cnt"] -= 15
    rows[-1]["cnt"] -= 21
    rows[-1]["adc2"] -= 16*76
    result = analyze_history(rows, 5312)
    assert result["prior_largest_lag_frames_before_trip"] == [8, 7]
    assert result["cpu_read_lag_ticks"][-1] == 21
    assert result["channels"]["adc2"]["final_delta"] == -76
    assert result["physical_cause_confirmed"] is False
    assert analyze_history(rows[1:], 5312)["state"] == "unavailable"
    assert analyze_history(rows, 4999)["state"] == "unavailable"


@pytest.mark.parametrize("change", [dict(ccr_sample=5110), dict(sector=3), dict(down=False),
                                     dict(bootstrap=1), dict(sequence=8), dict(cycles=9),
                                     dict(adc1=33025)])
def test_unlike_frames_not_compared(change):
    rows = samples()
    rows[12].update(change)
    result = analyze_history(rows, 5312)
    assert result["state"] == "unavailable"
    assert "cpu_read_lag_ticks" not in result


def test_timing_export_from_frozen_pages(tmp_path):
    matches = list((ROOT/"artifacts/air56_break_dma_entry").glob("vf_break_dma_*/capture"))
    if not matches:
        pytest.skip("Optional December 13 hardware recording unavailable")
    capture, = matches
    epoch = json.loads((capture/"archive_receipt.json").read_bytes())["start_ms"]
    with zipfile.ZipFile(capture/"capture_pages.zip") as z:
        packets = {n:z.read(n) for n in z.namelist() if n.startswith("page_")}
    history = {i:packets[f"page_{i:03}.bin"][7:39] for i in reversed(range(293,309))}
    save_trip_history(tmp_path, packets, history, epoch)
    report = json.loads((tmp_path/"adc_trip_timing.json").read_bytes())
    assert report["start_ms"] == epoch
    assert report["cpu_read_lag_ticks"][7::8] == [15,30]
    assert report["channels"]["adc2"]["final_delta"] == -67
    assert report["channels"]["adc2"]["prior_max_abs_delta"] == 16
    assert (tmp_path/"adc_trip_history.csv").read_text() == (capture/"adc_trip_history.csv").read_text()
    with pytest.raises(ValueError, match="SysTick"):
        save_trip_history(tmp_path, packets, history, epoch, pair=TIMING_PAIR)
    tagged = {i:blob[:-2]+(0x8000 | ((i % 2) << 14) | i).to_bytes(2,"little")
              for i,blob in history.items()}
    with pytest.raises(ValueError, match="Unsupported"):
        save_trip_history(tmp_path, packets, tagged, epoch, pair=(2026121503, 2026121502))
    save_trip_history(tmp_path, packets, tagged, epoch, pair=TIMING_PAIR)
    meta = json.loads((tmp_path/"adc_trip_timing.json").read_bytes())["history_write"]
    assert meta["regular_waiting"] == [True,False]*8
    assert meta["systick_remaining_min_ticks"] == [8*i for i in range(293,309)]
    tagged[308] = tagged[308][:-2]+b"\xff\xff"
    with pytest.raises(ValueError, match="SysTick"):
        save_trip_history(tmp_path, packets, tagged, epoch, pair=TIMING_PAIR)
