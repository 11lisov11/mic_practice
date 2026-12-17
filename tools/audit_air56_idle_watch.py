"""Offline reconciliation of autonomous 1506 idle records and powered V/f archives."""
import argparse
import hashlib
import json
from pathlib import Path
import zipfile

from air56_release_guard import require, passive_frame_progress, diagnostic_blocker
from air56_service_web import service_status
from audit_air56_idle_noise import phases, crosses
from audit_air56_powered_captures import inspect_run
from read_air56_lso_capture import AMP, decode_trip, page_data

ROOT = Path(__file__).resolve().parents[1]/"artifacts"
RELEASE = ROOT/"air56_calibration_service"
ELF = RELEASE/"image/ACIM-AIR56B2-LSO_FOC.elf"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def decode_watch(words):
    require(len(words)==17 and all(type(n) is int and 0<=n<2**32 for n in words),"RAM format")
    seq,steady,count,_,cycle,score,index,before,peak,after,valid,stamp,packet,timer,sd,bif,pending=words
    require(not seq&1 and steady==16000 and 0<index<count<0xffffffff and valid==1 and not pending,
            "Incomplete idle window")
    require(sd in (0,1) and bif in (0,1) and timer&65535<=5312,"Event flags")
    values=[[n&65535,n>>16] for n in (before,peak,after)]
    require(not any(x&15 for row in values for x in row),"ADC alignment")
    steps=[[int((y-x)//16) for x,y in zip(a,b)] for a,b in zip(values,values[1:])]
    require(score==abs(sum(steps[0]))*16 and score>0,"Inconsistent peak")
    # DWT wraps every ~25 seconds. Only use the sample count as elapsed periods
    # when the modular time difference is consistent with that assumption.
    expected=(count-index)*10624
    residual=((cycle-stamp-expected+2**31)%2**32)-2**31
    return dict(compared=count,peak_index=index,raw_pairs=values,delta_codes=steps,
                dwt_residual_ticks=residual,nominal_age_s=expected/170e6 if abs(residual)<512 else None,
                cnt_after_read=timer&65535,down=bool(timer&0x100000),sd_high=bool(sd),
                bif=bool(bif),packet_gap_modulo_cycles=(stamp-packet)&0xffffffff)


def measured(folder):
    from install_air56_lso_timing_aspep import inspect_layout, parse_registers
    from install_air56_scalar_ramp50 import io
    proof=json.loads((RELEASE/"service_verification.json").read_bytes())
    deployment=json.loads((RELEASE/"hardware_install_r1/report.json").read_bytes())
    require(deployment["passed"] and proof["images_sha256"][ELF.name]==sha(ELF)
            and deployment["nucleo_hex_readback_sha256"]==sha(ELF.with_suffix(".bin")), "Release")
    symbols,_=inspect_layout(ELF)
    before,after=[json.loads((folder/(name+".json")).read_bytes()) for name in ("before","after")]
    for state in (before,after):
        service_status(state)
        require(not diagnostic_blocker(state) and state["mc_sd_live"]["level"]=="HIGH"
                and state["mc_sd_live"]["break_irq_enabled"] and state["bp_vdc"]<=2,"Idle telemetry")
    passive_frame_progress(before,after)
    records=[]
    for path in sorted(folder.glob("sample*.log")):
        log=path.read_text(encoding="utf-8")
        require(io.STLINK_SERIAL in log and "Hot Plug" in log,"Probe identity")
        reg=parse_registers(log)
        require(reg[0x40012c44]&0xd000==0x1000 and reg[0x40012c0c]&128
                and not reg[0x40012c10]&128 and reg[0x48000010]&64,"Output or Break state")
        record=decode_watch([reg[symbols["air56_idle_watch"]+4*i] for i in range(17)])
        records.append(dict(record,tick=reg[symbols["uwTick"]],log_sha256=sha(path)))
    require(len(records)>=3,"Need three independent reads")
    for a,b in zip(records,records[1:]):
        require(a["compared"]<b["compared"] and a["tick"]<b["tick"]
                and all(a[k]==b[k] for k in ("peak_index","raw_pairs","sd_high","bif",
                                              "cnt_after_read","packet_gap_modulo_cycles")),
                "Peak changed or stalled during readback")
    return records


def powered():
    from air56_event_review import read_archive
    from air56_capture_archive import decode_trip_history
    from air56_trip_timing import replay_offsets
    results=[]
    for path in sorted(ROOT.glob("*/vf*2026121[23]_*/capture/capture_pages.zip")):
        r=inspect_run(path)
        if r.get("break_irq"):
            check=read_archive(path.parent)
            require(not check["software_overcurrent"] and not check["sd_high_in_irq"]
                    and check["sd_high_at_adc"] and not check["bif_at_adc"],"Reassess Break")
            results.append(dict(native=r["native"],archive_sha256=r["archive_sha256"],
                                hardware_break=True,comparison=check["comparison"]))
        elif r.get("adc_phases")==("V","W") and r["sector"]==1:
            epoch=json.loads((path.parent/"archive_receipt.json").read_bytes())["start_ms"]
            with zipfile.ZipFile(path) as z:
                packets={n:z.read(n) for n in z.namelist() if n.startswith("page_")}
                pages={n:page_data(packets[f"page_{n}.bin"],n,epoch&65535)[1] for n in range(293,309)}
                trip,rows=decode_trip_history(packets,pages,epoch)
            zeros=replay_offsets(r["native"],trip,rows)
            require(phases(trip["jdr1"],zeros[1:])==trip["phase_counts"],"Offset order")
            results.append(dict(native=r["native"],archive_sha256=r["archive_sha256"],
                                offsets=zeros[1:],recorded_offsets=trip["offset_counts"][1:]))
    return sorted(results,key=lambda r:r["native"])


def audit(folder):
    import verify_air56_break_adc_timeline as tl
    from air56_break_adc_timeline import TIMING_PAIR
    records=measured(folder)
    pairs=records[0]["raw_pairs"]
    archives=powered()
    tl.ELF,tl.PAIR=ELF,TIMING_PAIR
    trip,probe=tl.original_capture()
    for r in archives:
        if "offsets" not in r:
            continue
        v,w=r["offsets"]
        currents=[phases(pair,(v,w)) for pair in pairs]
        r["nominal_A"]=[[round(x*AMP,6) for x in row] for row in currents]
        r["model_trips"]=[crosses(c) for c in currents]
        if r["model_trips"][1]:
            # Only the middle pair is injected. Surrounding ranks, timer and running
            # state are emulated. Do not equate reconstruction with actual current.
            frame=dict(trip,jdr1=tuple(pairs[1]),offset_counts=(trip["offset_counts"][0],v,w))
            test_probe=dict(probe,zero_v=[v,probe["zero_v"][1]])
            link,_,event=tl.replay(frame,test_probe,"adc_only")
            frozen=decode_trip(bytes(link.fw.cpu.mem_read(link.s["air56_trip_record"],64)),event["start_ms"])
            require(frozen["phase_counts"]==currents[1] and frozen["jdr1"]==tuple(pairs[1])
                    and event["break_first_irq_tick"] is None and not link.fw.get(tl.TIM1_BDTR)&tl.MOE,
                    "Unexpected emulator result")
            r["elf_trip_phases"]=frozen["phase_threshold_crossings"]
    return dict(installed_elf_sha256=sha(ELF),reads=records,archives=archives,physical_cause_confirmed=False,
                measured_current=False,hardware_commands=0)


if __name__=="__main__":
    require(__debug__,"Enable validation")
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    result=audit(parser.parse_args().folder)
    print(json.dumps(result,indent=2))
