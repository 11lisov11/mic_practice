"""Short scalar TIM1 snapshots. Input consists only of CRC-checked 32-byte pages."""

import csv
import json
import struct

from read_air56_lso_capture import AMP

PAGES = (262, 263, 264, 266, 267, 268, 269, 271, 272, 273, *range(309, 316))
MAGIC = b"TIM1"
MARKS = (800, 17600, 33600, 49600)
MINI = tuple(1927 + i * 4013 for i in range(16))
REGISTERS = "CR1 CR2 SMCR DIER SR CCMR1 CCMR2 CCER CNT PSC ARR RCR CCR1 CCR2 CCR3 CCR4 BDTR CCR5 CCR6 CCMR3 DTR2 ECR TISEL AF1 AF2 OR DCR".split()


def decode_pin_evidence(data, start):
    """Only software observations of MCU pads. Never infer inverter output."""
    if len(data) != 32:
        raise ValueError("Invalid GPIO page length")
    magic, epoch, *words = struct.unpack("<4s7I", data)
    if magic != b"PIN1" or epoch != start:
        raise ValueError("Wrong pin capture or epoch")
    result = dict(start_ms=start, external_output_measured=False)
    for i, name in enumerate(("bottom", "apex")):
        count, levels, last = words[i], words[2+i], words[4+i]
        lo, hi = levels & 255, levels >> 8
        if (hi > 255 or last & 0xFE00 or last >> 16 > 5312 or
                (not count and levels != 255) or (count and lo & ~hi)):
            raise ValueError("Inconsistent GPIO evidence")
        observed = {}
        if count:
            for n, label in enumerate("UH VH WH UL VL WL SD BIF".split()):
                bit = 1 << n
                observed[label] = "high" if lo & bit else "mixed" if hi & bit else "low"
        result[name] = dict(samples=count, levels=observed, last_raw=last,
                            last_cnt=last >> 16 if last else None)
    return result


def halves(word):
    return word & 65535, word >> 16


def unpack_row(n, cycles, raw, zeros, tag, regs, kind):
    sector = tag & 7
    if not 1 <= sector <= 6 or tag & 0xE0 or tag >> 8 > 5000:
        raise ValueError("Invalid sector or frequency in TIM1 trace")
    adc1, adc2 = halves(raw)
    z1, z2 = halves(zeros)
    if (adc1 | adc2) & 15:
        raise ValueError("Expected 12-bit left-aligned readings")
    names = ("VW", "UW", "UW", "UV", "UV", "VW")[sector - 1]
    measured = {names[0]: z1 - adc1, names[1]: z2 - adc2}
    other = next(c for c in "UVW" if c not in measured)
    measured[other] = -sum(measured.values())
    return dict(
        kind=kind,
        carrier=n,
        cycles=cycles,
        ms_from_capture=cycles / 170000,
        reference_Hz=(tag >> 8) / 1000,
        sector=sector,
        adc1_phase=names[0],
        adc2_phase=names[1],
        adc1_jdr1=adc1,
        adc2_jdr1=adc2,
        zero1=z1,
        zero2=z2,
        reconstructed=other,
        **{"I" + c + "_A": measured[c] * AMP for c in "UVW"},
        sd_high=bool(tag & 8),
        adc_down=bool(tag & 16),
        moe=bool(regs["BDTR"] & 0x8000),
        six_outputs=(regs["CCER"] & 0xFFF) == 0x555,
        **regs,
    )


def parse(pages, start, trip=False):
    if not set(PAGES) <= pages.keys():
        raise ValueError("Missing full TIM1 pages")
    blob = b"".join(pages[i] for i in PAGES)
    if len(blob) != 544:
        raise ValueError("Wrong length for TIM1 records")
    magic, epoch, count, moe, ccer, first, full, compact = struct.unpack_from(
        "<4s7I", blob
    )
    if (
        magic != MAGIC
        or epoch != start
        or full != sum(n <= count for n in MARKS)
        or compact != sum(n <= count for n in MINI)
        or max(moe, ccer, first) > count
        or bool(moe or ccer) != bool(first)
    ):
        raise ValueError("Invalid TIM1 capture header")
    if set(pages) != set(PAGES).union(range(293, 293 + (0 if trip else compact))):
        raise ValueError("Missing or unexpected short V/f telemetry")
    rows = []
    for i in range(full):
        n, cycles, raw, zeros, tag, *words = struct.unpack_from(
            "<32I", blob, 32 + i * 128
        )
        if n != MARKS[i]:
            raise ValueError("Unexpected TIM1 frame index")
        rows.append(
            unpack_row(
                n,
                cycles,
                raw,
                zeros,
                tag,
                dict(zip(REGISTERS, words, strict=True)),
                "full",
            )
        )
    if not trip:
        for i in range(compact):
            epoch, cycles, raw, zeros, uv, wt, enable, tag = struct.unpack(
                "<8I", pages[293 + i]
            )
            if epoch != start:
                raise ValueError("Mixed TIM1 runs")
            u, v = halves(uv)
            w, t = halves(wt)
            channels, drive = halves(enable)
            regs = dict(CCR1=u, CCR2=v, CCR3=w, CCR4=t, CCER=channels, BDTR=drive)
            row = unpack_row(MINI[i], cycles, raw, zeros, tag, regs, "compact")
            for reg in ("BDTR", "CCER"):
                row[reg + "_low16"] = row.pop(reg)
            rows.append(row)
    rows.sort(key=lambda r: r["carrier"])
    if any(x["cycles"] >= y["cycles"] for x, y in zip(rows, rows[1:])):
        raise ValueError("Unordered TIM1 timestamps")
    return dict(
        start_ms=start,
        observed_frames=count,
        missing_moe=moe,
        unexpected_ccer=ccer,
        first_bad_carrier=first or None,
        compact_replaced_by_trip=bool(trip),
        note="JDR1 from the last completed conversion. CR2 after trigger reset. CCR preloads before next command. No physical pin feedback.",
        rows=rows,
    )


def correlate(result, observations):
    """Compare preloads against the last computed alpha/beta on that ADC frame."""
    from math import hypot, sqrt

    by_n = {r[1]: r for r in observations}
    for row in result["rows"]:
        n = row["carrier"]
        if n not in by_n or row["kind"] != "full":
            continue
        _, _, ia, ib, a, b, _, bus, *_ = by_n[n]
        row["same_current_counts"] = (ia, ib) == (
            round(row["IU_A"] / AMP),
            round(row["IV_A"] / AMP),
        )
        row["bus_V"] = bus
        row["command_peak_V"] = hypot(a, b) * bus / (32767 * sqrt(3))
        arr = row["ARR"]
        if arr:
            u, v, w = [row[f"CCR{i}"] for i in range(1, 4)]
            ca = (2 * u - v - w) * bus / (3 * arr)
            cb = (w - v) * bus / (sqrt(3) * arr)
            row["ccr_peak_V"] = hypot(ca, cb)
            row["vector_error_V"] = hypot(
                ca - a * bus / (32767 * sqrt(3)), cb - b * bus / (32767 * sqrt(3))
            )


def save(out, pages, start, trip, observations):
    result = parse(pages, start, trip)
    correlate(result, observations)
    rows = result["rows"]
    (out / "tim1_adc.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    if rows:
        with (out / "tim1_adc.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(
                stream, fieldnames=list(dict.fromkeys(k for r in rows for k in r))
            )
            writer.writeheader()
            writer.writerows(rows)
