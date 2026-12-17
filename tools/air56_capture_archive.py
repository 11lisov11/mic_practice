"""Archive a complete frozen capture before acknowledging its receipt to Nucleo."""
import csv
import hashlib
import json
import math
import os
import struct
import tempfile
import time
import zipfile


def publish_bytes(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = tmp.name
    try:
        with open(name, "wb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(name, path)
    finally:
        os.unlink(name)


def decode_adc_history(pages, *, pair=None):
    from air56_break_adc_timeline import BREAK_HISTORY_PAIRS, TIMING_PAIR
    from read_air56_lso_capture import AMP
    tagged = pair in (TIMING_PAIR, *BREAK_HISTORY_PAIRS)
    if sorted(pages) != list(range(293, 293 + len(pages))) or not 1 <= len(pages) <= 16:
        raise ValueError("Incomplete ADC history page sequence")
    pairs = ("VW", "UW", "UW", "UV", "UV", "VW")
    rows = []
    for index in sorted(pages):
        data = pages[index]
        seq, cycles, raw, timer, u, v, w, trigger, ia, ib, sector, bootstrap, reserved = struct.unpack("<4I4H2h2BH", data)
        if not seq or not 1 <= sector <= 6 or bootstrap > 1:
            raise ValueError("Invalid ADC history sample")
        if tagged:
            if not reserved & 0x8000 or (reserved & 0x3fff) > 84999 // 8:
                raise ValueError("Missing or invalid SysTick history tag")
        elif reserved:
            raise ValueError("Unsupported history format for this firmware")
        if rows and (seq != rows[-1]["sequence"] + 1 or cycles <= rows[-1]["cycles"]):
            raise ValueError("Duplicate, missing or unordered ADC history sample")
        rows.append(dict(sequence=seq, cycles=cycles, sector=sector, adc1_phase=pairs[sector-1][0],
                         adc2_phase=pairs[sector-1][1], adc1=raw & 65535, adc2=raw >> 16,
                         cnt=timer & 65535, down=bool(timer & (16 << 16)), bootstrap=bootstrap,
                         ccr_u=u, ccr_v=v, ccr_w=w, ccr_sample=trigger, ia=ia, ib=ib,
                         iu_A=ia*AMP, iv_A=ib*AMP, iw_A=(-ia-ib)*AMP))
        if tagged:
            rows[-1].update(regular_waiting=bool(reserved & 0x4000),
                            systick_remaining_min_ticks=(reserved & 0x3fff)*8)
    if len(rows) != min(16, rows[-1]["sequence"]):
        raise ValueError("ADC history is shorter than its sequence")
    return rows


def decode_trip_history(packets, pages, start, *, pair=None):
    from read_air56_lso_capture import decode_trip
    trip = decode_trip(b"".join(packets[f"page_{i:03}.bin"][7:39] for i in (257, 258)), start)
    rows = decode_adc_history(pages, pair=pair)
    last = rows[-1]
    if (last["sector"] != trip["sampling_sector"]
            or [last["adc1"], last["adc2"]] != list(trip["jdr1"])
            or [last["ia"], last["ib"]] != list(trip["phase_counts"][:2])
            or last["cnt"] != trip["timer_at_adc_read"]["cnt"] or last["down"] != trip["timer_at_adc_read"]["counting_down"]):
        raise ValueError("ADC history does not end at the frozen first trip")
    return trip, rows


def save_trip_history(out, packets, pages, start, *, pair=None):
    from air56_trip_timing import analyze_history
    trip, rows = decode_trip_history(packets, pages, start, pair=pair)
    save_adc_history(out / "adc_trip_history.csv", rows)
    result = analyze_history(rows, trip["timer_at_fault_handler"]["arr"])
    (out / "adc_trip_timing.json").write_text(json.dumps(dict(start_ms=start, **result), indent=2))


def save_adc_history(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def decode_v_probe(data, start):
    (magic, epoch, cycles, raw, v1, v2, prev1, prev2,
     zero1, zero2, trigger, sector, flags) = struct.unpack("<4I7H2B", data)
    if (magic != 0x31564D44 or epoch != start or sector not in (1, 4, 5, 6)
            or flags & ~3 or (not flags & 1 and (prev1 or prev2))):
        raise ValueError("Invalid same-phase ADC comparison")
    adc1, adc2 = raw & 65535, raw >> 16
    adc1_first = sector in (1, 6)
    if (v1 if adc1_first else v2) != (adc1 if adc1_first else adc2):
        raise ValueError("Same-phase ADC comparison disagrees with the primary sample")
    return dict(start_ms=epoch, cycles=cycles, sector=sector, trigger=trigger,
                original_pair=("V/W" if adc1_first else "U/V"),
                rank1=[adc1, adc2], v_by_adc=[v1, v2], zero_v=[zero1, zero2],
                v_first_adc=(1 if adc1_first else 2),
                previous_eligible_v=([prev1, prev2] if flags & 1 else None),
                v_adc2_minus_adc1_lsb12=((v2-zero2)-(v1-zero1))/16,
                same_frame_overcurrent=bool(flags & 2))


def decode_uw_probe(data, start):
    (magic, epoch, cycles, raw, u_repeat, w_repeat, u_previous, w_previous,
     zero_u, zero_w, trigger, sector, flags) = struct.unpack("<4I7H2B", data)
    if (magic != 0x31575544 or epoch != start or sector not in (2, 3)
            or flags & ~3 or (not flags & 1 and (u_previous or w_previous))):
        raise ValueError("Invalid repeated U/W comparison")
    u, w = raw & 65535, raw >> 16
    return dict(start_ms=epoch, cycles=cycles, sector=sector, trigger=trigger,
                adc1_phase="U", adc2_phase="W", rank1=[u, w], rank2=[u_repeat, w_repeat],
                zero=[zero_u, zero_w],
                previous_eligible_rank2=([u_previous, w_previous] if flags & 1 else None),
                rank2_minus_rank1_lsb12=[(u_repeat-u)/16, (w_repeat-w)/16],
                same_frame_overcurrent=bool(flags & 2))


def archive_capture(rpc, out, decode_page, decode_trace, *, resume=False,
                    pair=(2026120101, 2026120102), acknowledge=True):
    from air56_break_adc_timeline import BREAK_ENTRY_PAIRS, BREAK_ENTRY_PAGE, PAIR as TIMELINE_PAIR, PAGES, decode_timeline
    from air56_break_adc_timeline import BREAK_HISTORY_PAIRS, SD_EDGES_PAIRS, SD_EDGES_PAGE

    def status():
        s = rpc("/api/status")
        if ((s.get("fw_build"), s.get("mc_fw_build")) != pair
                or s.get("state") != "SAFE" or s.get("pwm") != 0
                or s.get("bp_status", 0x62) & 0x62 or not 0 <= s.get("mc_age_ms", 9999) < 300):
            raise RuntimeError("Fresh idle evidence from the intended boards is required")
        return s

    def fetch(index, epoch=None):
        rpc("/api/cmd", {"cmd": f"LSO PAGE {index}"})
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = status()
            try:
                packet = bytes.fromhex(state["mc_lso_page_hex"])
                decode_page(packet, index, epoch)
                return packet
            except ValueError:
                time.sleep(.035)
        raise TimeoutError(f"Capture page {index} did not arrive")

    status()
    manifest = fetch(290)
    epoch, descriptor = decode_page(manifest, 290)
    magic, start, cycles, end, lower, upper, key, confirmed = struct.unpack("<8I", descriptor)
    break_entry_supported = pair in BREAK_ENTRY_PAIRS
    timeline_supported = break_entry_supported or pair == TIMELINE_PAIR
    timeline_pages = (*PAGES, BREAK_ENTRY_PAGE) if break_entry_supported else PAGES
    if pair in SD_EDGES_PAIRS:
        timeline_pages = (*timeline_pages, SD_EDGES_PAGE)
    uw_probe_supported = timeline_supported or pair in ((2026121213, 2026121214), (2026121215, 2026121216),
                                                         (2026121217, 2026121218))
    v_probe_supported = uw_probe_supported or pair in ((2026121209, 2026121210), (2026121211, 2026121212))
    history_supported = v_probe_supported or pair in ((2026120105, 2026120106), (2026121201, 2026121202),
                                 (2026121203, 2026121204), (2026121205, 2026121206), (2026121207, 2026121208))
    allowed_upper = (13 | (0xffff << 4)) if history_supported else (13 if pair == (2026120103, 2026120104) else 5)
    if v_probe_supported:
        allowed_upper |= 1 << 20
    if uw_probe_supported:
        allowed_upper |= 1 << 21
    if timeline_supported:
        allowed_upper |= ((1 << len(timeline_pages)) - 1) << 22
    if magic != 0x314B4341 or start & 0xffff != epoch or upper & ~allowed_upper or not key or confirmed > 1:
        raise ValueError("Invalid archive descriptor")
    identity = descriptor[:28]
    stamp = out / "capture_identity.bin"
    if stamp.exists():
        if not resume or stamp.read_bytes() != identity:
            raise ValueError("Directory belongs to an existing or different capture")
    else:
        if any(out.iterdir()):
            raise ValueError("Capture directory is not empty")
        publish_bytes(stamp, identity)
    packets = {}
    def retained(index):
        path = out / f"page_{index:03}.bin"
        if path.exists():
            packet = path.read_bytes()
            decode_page(packet, index, epoch)
        else:
            packet = fetch(index, epoch)
            publish_bytes(path, packet)
        packets[path.name] = packet
        return packet[7:39]

    header = retained(0)
    _, trace_start, trace_end, rows, *_ = struct.unpack("<8I", header)
    if trace_start != start or trace_end != end or rows > 512:
        raise ValueError("Capture header and descriptor disagree")
    payload = b"".join(retained(i) for i in range(1, (rows + 1)//2 + 1))
    raw = header + payload[:rows * 16]
    decode_trace(raw)
    extra_mask = lower | upper << 32
    observations = []
    history = {}
    trip_pages = lower & 3
    has_history = bool(upper & (0xffff << 4))
    if history_supported and (trip_pages not in (0, 3) or
            (not has_history and trip_pages) or (has_history and not trip_pages and pair not in BREAK_HISTORY_PAIRS)):
        raise ValueError("ADC history and first-trip record must be present together")
    extra_pages = 36 + (16 if history_supported else 0) + v_probe_supported + uw_probe_supported
    if timeline_supported:
        extra_pages += len(timeline_pages)
    uw_probe = None
    timeline_parts = {}
    from air56_break_adc_timeline import ADC_WINDOW_PAIR, TIM1_PAIRS
    import air56_tim1_capture as t1
    short_tim1 = False
    diagnostic = {}
    for i in range(extra_pages):
        if extra_mask & (1 << i):
            extra = retained(257+i)
            if pair in TIM1_PAIRS and 257+i == 262:
                short_tim1 = extra[:4] == t1.MAGIC
            if short_tim1 and (257+i in t1.PAGES or (not trip_pages and 293 <= 257+i <= 308)):
                diagnostic[257+i] = extra
            elif 257+i in timeline_pages:
                timeline_parts[257+i] = extra
            elif i == 53:
                uw_probe = decode_uw_probe(extra, start)
            elif i == 52:
                v_probe = decode_v_probe(extra, start)
                (out / "v_adc_comparison.json").write_text(json.dumps(v_probe, indent=2))
            elif i >= 36:
                history[257+i] = extra
            elif i == 35:
                lease = dict(zip(("start_ms","end_ms","live_tick","last_packet_ms",
                                  "end_cycles","last_packet_cycles","msp","ipsr"), struct.unpack("<8I", extra)))
                if lease["start_ms"] != start or lease["end_ms"] != end:
                    raise ValueError("Wrong link failure capture epoch")
                lease["gap_hal_ms"] = (end - lease["last_packet_ms"]) & 0xffffffff
                lease["gap_dwt_ms_modulo_wrap"] = ((lease["end_cycles"] - lease["last_packet_cycles"]) & 0xffffffff) / 170000
                (out / "lease.json").write_text(json.dumps(lease, indent=2))
            elif i == 34:
                gate = dict(zip(("start_ms","samples","last_streak","longest_streak","flux_fail",
                                 "id_fail","field_fail","slip_fail"), struct.unpack("<8I", extra)))
                if gate["start_ms"] != start or not gate["samples"] or max(
                    list(gate.values())[2:]) > gate["samples"]:
                    raise ValueError("Invalid shadow gate counters")
                gate["longest_ms"] = 2 * gate["longest_streak"]
                (out / "shadow_gate.json").write_text(json.dumps(gate, indent=2))
            elif i >= 17:
                record = struct.unpack("<II5hH3f", extra)
                if record[0] != start:
                    raise ValueError("Wrong shadow observation epoch")
                observations.append(record)
    if short_tim1:
        if pair == ADC_WINDOW_PAIR:
            pins = t1.decode_pin_evidence(packets["page_261.bin"][7:39], start)
            (out / "pin_evidence.json").write_text(json.dumps(pins, indent=2))
        t1.save(out, diagnostic, start, bool(trip_pages), observations)
    if history and trip_pages:
        save_trip_history(out, packets, history, start, pair=pair)
    timeline = decode_timeline(timeline_parts, start, require_break_entry=break_entry_supported,
                               require_sd_edges=pair in SD_EDGES_PAIRS)
    if history and not trip_pages:
        if timeline is None or timeline["break_first_irq_tick"] is None:
            raise ValueError("ADC history without a software trip or a captured Break")
        save_adc_history(out / "adc_break_history.csv", decode_adc_history(history, pair=pair))
    if timeline is not None:
        from air56_event_review import review

        adc = timeline["last_adc"]
        if adc and adc["overcurrent"] and history:
            _, _, last_pair, _, _, _, _, _, _, _, sector, _, _ = struct.unpack(
                "<4I4H2h2BH", history[max(history)])
            timeline["primary_matches_trip_history"] = (
                adc["sector"] == sector and adc["rank1"]["jdr"] == [last_pair & 65535, last_pair >> 16])
            if not timeline["primary_matches_trip_history"]:
                raise ValueError("ADC timeline does not match the first-trip history")
        report = review(timeline, {i: packets[f"page_{i:03}.bin"][7:39] for i in (257, 258, 309, 310)
                                   if f"page_{i:03}.bin" in packets})
        (out / "break_adc_review.json").write_text(json.dumps(report, indent=2) + "\n")
        (out / "break_adc_timeline.json").write_text(json.dumps(timeline, indent=2) + "\n")
    if uw_probe is not None:
        if uw_probe["same_frame_overcurrent"]:
            if not history:
                raise ValueError("Repeated U/W trip missing original ADC history")
            _, last_cycles, last_pair, _, _, _, _, trigger, _, _, sector, _, _ = struct.unpack(
                "<4I4H2h2BH", history[max(history)])
            if (uw_probe["rank1"] != [last_pair & 65535, last_pair >> 16]
                    or uw_probe["trigger"] != trigger or uw_probe["sector"] != sector
                    or last_cycles < uw_probe["cycles"]):
                raise ValueError("Repeated U/W samples do not match the first-trip frame")
        (out / "uw_adc_comparison.json").write_text(json.dumps(uw_probe, indent=2))
    if observations:
        with (out / "shadow_lso.csv").open("w", newline="") as h:
            w = csv.writer(h)
            w.writerow(("start_ms","carrier","ia_counts","ib_counts","valpha_counts","vbeta_counts",
                        "observer_angle","bus_V","flux_A","field_rad_s","rotor_rad_s","time_s","rotor_electrical_Hz"))
            for row in observations:
                w.writerow((*row, row[1]/16000, row[-1]/math.tau))
    packets.update({"capture.bin": raw, "capture_identity.bin": identity})
    archive = out / "capture_pages.zip"
    if not archive.exists():
        with tempfile.NamedTemporaryFile(dir=out, delete=False) as tmp:
            try:
                with zipfile.ZipFile(tmp, "w") as z:
                    for name, blob in packets.items():
                        z.writestr(name, blob)
                tmp.flush()
                os.fsync(tmp.fileno())
            finally:
                tmp.close()
        try:
            os.link(tmp.name, archive)
        finally:
            os.unlink(tmp.name)
    with zipfile.ZipFile(archive) as z:
        if set(z.namelist()) != packets.keys() or any(z.read(name) != blob for name, blob in packets.items()):
            raise ValueError("Disk readback differs; capture remains frozen")
    # Confirmation may be retried after a network interruption. Reading the
    # manifest also restores the Uno's volatile drive cookie after a reboot.
    last = fetch(290, epoch)[7:39]
    if last[:28] != identity:
        raise ValueError("Capture changed before acknowledgment")
    if not acknowledge:
        confirmed_now, = struct.unpack_from("<I", last, 28)
        if confirmed_now not in (0, 1):
            raise ValueError("Invalid archive confirmation state")
        (out / "archive_check.json").write_text(json.dumps(dict(
            start_ms=start, pages=len(packets)-2,
            archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
            native_ack_sent=False, native_confirmed=bool(confirmed_now)), indent=2))
        return raw
    if last[28:] != b"\x01\x00\x00\x00":
        rpc("/api/cmd", {"cmd": f"LSO SAVED {key:08X}"})
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                packet = bytes.fromhex(status().get("mc_lso_page_hex", "-"))
                _, proof = decode_page(packet, 290, epoch)
            except ValueError:
                proof = b""
            if proof == identity + struct.pack("<I", 1):
                break
            time.sleep(.035)
        else:
            raise RuntimeError("Capture is on disk; MCU has not confirmed the receipt")
    (out/"archive_receipt.json").write_text(json.dumps(dict(start_ms=start, pages=len(packets)-2,
        archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(), native_confirmed=True), indent=2))
    return raw
