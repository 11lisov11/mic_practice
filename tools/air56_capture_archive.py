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


def save_trip_history(out, packets, pages, start):
    from read_air56_lso_capture import decode_trip, AMP
    trip = decode_trip(b"".join(packets[f"page_{i:03}.bin"][7:39] for i in (257, 258)), start)
    if sorted(pages) != list(range(293, 293 + len(pages))) or not 1 <= len(pages) <= 16:
        raise ValueError("Incomplete ADC history page sequence")
    pairs = ("VW", "UW", "UW", "UV", "UV", "VW")
    rows = []
    for data in pages.values():
        seq, cycles, raw, timer, u, v, w, trigger, ia, ib, sector, bootstrap, reserved = struct.unpack("<4I4H2h2BH", data)
        if not seq or not 1 <= sector <= 6 or bootstrap > 1 or reserved:
            raise ValueError("Invalid ADC history sample")
        if rows and (seq != rows[-1]["sequence"] + 1 or cycles <= rows[-1]["cycles"]):
            raise ValueError("Duplicate, missing or unordered ADC history sample")
        rows.append(dict(sequence=seq, cycles=cycles, sector=sector, adc1_phase=pairs[sector-1][0],
                         adc2_phase=pairs[sector-1][1], adc1=raw & 65535, adc2=raw >> 16,
                         cnt=timer & 65535, down=bool(timer & (16 << 16)), bootstrap=bootstrap,
                         ccr_u=u, ccr_v=v, ccr_w=w, ccr_sample=trigger, ia=ia, ib=ib,
                         iu_A=ia*AMP, iv_A=ib*AMP, iw_A=(-ia-ib)*AMP))
    last = rows[-1]
    if (len(rows) != min(16, last["sequence"]) or last["sector"] != trip["sampling_sector"]
            or [last["adc1"], last["adc2"]] != list(trip["jdr1"])
            or [last["ia"], last["ib"]] != list(trip["phase_counts"][:2])
            or last["cnt"] != trip["timer_at_adc_read"]["cnt"] or last["down"] != trip["timer_at_adc_read"]["counting_down"]):
        raise ValueError("ADC history does not end at the frozen first trip")
    with (out / "adc_trip_history.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def archive_capture(rpc, out, decode_page, decode_trace, *, resume=False, pair=(2026120101, 2026120102)):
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
    history_supported = pair == (2026120105, 2026120106)
    allowed_upper = (13 | (0xffff << 4)) if history_supported else (13 if pair == (2026120103, 2026120104) else 5)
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
    if history_supported and bool(upper >> 4) != bool(lower & 3):
        raise ValueError("ADC history and first-trip record must be present together")
    for i in range(52 if history_supported else 36):
        if extra_mask & (1 << i):
            extra = retained(257+i)
            if i >= 36:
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
    if history:
        save_trip_history(out, packets, history, start)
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
