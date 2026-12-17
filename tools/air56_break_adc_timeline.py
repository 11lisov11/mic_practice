"""Decode the V/f SD and ADC timeline without guessing at asynchronous latency."""
import struct

PAIR = (2026121219, 2026121220)
PAGES = (311, 312, 313)
BREAK_DMA_PAIR = (2026121221, 2026121222)
ADC_ADVANCE_PAIR = (2026121223, 2026121224)
SD_EDGES_PAIR = (2026121501, 2026121502)
LIVE_FAULT_PAIR = (2026121503, 2026121502)
TIMING_PAIR = (2026121505, 2026121506)
BREAK_HISTORY_PAIR = (2026121507, 2026121508)
PWM_COMMIT_PAIR = (2026121509, 2026121510)
START_GUARD_PAIR = (2026121511, 2026121512)
SMOOTH_VF_PAIR = (2026121601, 2026121602)
COLD_DWT_PAIR = (2026121603, 2026121604)
TIM1_DIAG_PAIR = (2026121605, 2026121606)
ADC_WINDOW_PAIR = (2026121607, 2026121608)
TIM1_PAIRS = (TIM1_DIAG_PAIR, ADC_WINDOW_PAIR)
BREAK_HISTORY_PAIRS = (BREAK_HISTORY_PAIR, PWM_COMMIT_PAIR, START_GUARD_PAIR, SMOOTH_VF_PAIR, COLD_DWT_PAIR, *TIM1_PAIRS)
SD_EDGES_PAIRS = (SD_EDGES_PAIR, LIVE_FAULT_PAIR, TIMING_PAIR, *BREAK_HISTORY_PAIRS)
SD_EDGES_PAGE = 315
BREAK_ENTRY_PAIRS = (BREAK_DMA_PAIR, ADC_ADVANCE_PAIR, *SD_EDGES_PAIRS)
BREAK_ENTRY_PAGE = 314
TIM2_HZ = 170_000_000
HOLD_FROM_RANK_START = 98  # 24.5 ADC clocks at 42.5 MHz
RANK_PERIOD = 148  # 37 ADC clocks at 42.5 MHz
FIRST_PHASES = ("VW", "UW", "UW", "UV", "UV", "VW")
SECOND_PHASES = ("UV", "UW", "UW", "VW", "VW", "UV")


def delta(tick, origin):
    return ((tick - origin + (1 << 31)) & 0xFFFFFFFF) - (1 << 31)


def decode_adc(raw, epoch):
    if raw is None:
        return None
    magic, start, trigger, begin, first, second, end, flags = struct.unpack("<8I", raw)
    sector = (flags >> 16) & 7
    if magic != 0x31544441 or start != epoch or not 1 <= sector <= 6 or flags & ~0x700FF:
        raise ValueError("Invalid ADC timeline page")
    valid_trigger = bool(flags & 1)
    two = bool(flags & 2)
    if (valid_trigger and (not two or flags & 128 or delta(begin, trigger) < 0)
            or delta(end, begin) < 0 or (not two and second)):
        raise ValueError("Inconsistent ADC timeline flags or timestamps")

    def rank(phases, codes, offset):
        return dict(phases=phases, jdr=[codes & 65535, codes >> 16],
                    nominal_hold_tick=(trigger + offset) & 0xFFFFFFFF if valid_trigger else None)

    return dict(sector=sector, trgo_tick=trigger if valid_trigger else None,
                observation_start_tick=begin, observation_end_tick=end,
                rank1=rank(FIRST_PHASES[sector-1], first, HOLD_FROM_RANK_START),
                rank2=rank(SECOND_PHASES[sector-1], second, HOLD_FROM_RANK_START + RANK_PERIOD) if two else None,
                overcurrent=bool(flags & 4), sd_high_observed=bool(flags & 8),
                exti_pending_observed=bool(flags & 16), bif_observed=bool(flags & 32),
                moe_observed=bool(flags & 64), trgo_overcapture=bool(flags & 128))


def decode_break_entry(raw, epoch, irq, frozen, dma_tick, dma_error):
    magic, start, begin, end, exti_before, exti_after, remaining, isr = struct.unpack("<8I", raw)
    if (magic != 0x31454244 or start != epoch or begin != irq
            or delta(end, begin) < 0 or delta(frozen, end) < 0
            or exti_before not in (0, 64) or exti_after not in (0, 64)):
        raise ValueError("Invalid first Break DMA entry page")
    before, after = remaining & 65535, remaining >> 16
    complete = bool(isr & (1 << 9))  # TCIF3
    error = bool(isr & (1 << 11))  # TEIF3
    if (before not in (0, 1) or after not in (0, 1) or after > before
            or exti_after < exti_before or (complete and after)):
        state = "inconsistent_registers"
    elif error:
        state = "dma_error_at_break"
    elif before != after or exti_before != exti_after:
        state = "changed_during_snapshot"
    elif not before:
        state = "dma_complete_at_break" if complete else "dma_count_zero_without_tcif"
    elif exti_before:
        state = "exti_pending_dma_remaining_at_break"
    elif dma_tick is not None and not dma_error and delta(dma_tick, end) > 0:
        state = "exti_not_pending_at_break_dma_read_later"
    else:
        state = "exti_not_pending_at_break"
    return dict(begin_tick=begin, end_tick=end, duration_ticks=delta(end, begin),
                exti6_pending_before=bool(exti_before), exti6_pending_after=bool(exti_after),
                dma_cndtr_before=before, dma_cndtr_after=after, dma1_isr=isr,
                dma_tcif3=complete, dma_teif3=error, observation=state)


def decode_sd_edges(raw, event):
    """DMA reads CNT after a pin transition. Retain the raw data even for an unpaired edge."""
    magic, start, fall, rise, isr, rg, counts, level = struct.unpack("<8I", raw)
    remaining = [counts & 65535, counts >> 16]
    if (magic != 0x31454453 or start != event["start_ms"] or isr & ~0xff00 or rg & ~3
            or level not in (0, 64) or max(remaining) > 1):
        raise ValueError("Invalid SD edge page")
    falling = fall if isr & (1 << 9) else None
    rising = rise if isr & (1 << 13) else None
    error = bool(isr & 0x8800 or rg)
    if (falling != event["sd_dma_raw_tick"]
            or bool(isr & 0x800 or rg & 1) != event["sd_dma_error"]):
        raise ValueError("SD edge page disagrees with event page")
    delay = None
    if error:
        state = "dma_error_or_overrun"
    elif remaining != [int(falling is None), int(rising is None)]:
        state = "inconsistent_dma_counts"
    elif not event["sd_initial_high"]:
        state = "initial_level_unconfirmed"
    elif falling is None:
        state = "no_edges" if rising is None else "rise_only"
    elif falling > event["frozen_tick"]:
        state = "ambiguous_order"
    elif rising is None:
        state = "fall_only"
    elif not (0 <= falling < rising <= event["frozen_tick"]):
        # TIM2 starts at zero. The bounded 22 s run ends before the 25.26 s wrap.
        state = "ambiguous_order"
    else:
        state = "ordered_dma_reads"
        delay = (rising - falling) * 1e6 / TIM2_HZ
    return dict(state=state, falling_dma_tick=falling, rising_dma_tick=rising,
                dma_read_separation_us=delay, final_high=bool(level),
                dma_isr=isr, rg_status=rg, dma_remaining=remaining,
                electrical_width_measured=False)


def decode_timeline(pages, epoch, *, require_break_entry=False, require_sd_edges=False):
    if not pages:
        return None
    if 311 not in pages or (313 in pages and 312 not in pages):
        raise ValueError("Incomplete ADC/Break timeline")
    if require_sd_edges and SD_EDGES_PAGE not in pages:
        raise ValueError("Missing paired SD edge page")
    magic, start, sd, irq, sr, level, frozen, flags = struct.unpack("<8I", pages[311])
    if magic != 0x31545645 or epoch != start or flags & ~15 or level not in (0, 64):
        raise ValueError("Invalid SD/Break timeline page")
    edge_seen, break_seen, dma_error, start_high = (bool(flags & bit) for bit in (1, 2, 4, 8))
    if break_seen and not (sr & 0x80):
        raise ValueError("Break IRQ timestamp without BIF evidence")
    entry = pages.get(BREAK_ENTRY_PAGE)
    if (entry is not None and not break_seen) or (require_break_entry and break_seen and entry is None):
        raise ValueError("First Break and its DMA entry page disagree")
    last = decode_adc(pages.get(312), epoch)
    previous = decode_adc(pages.get(313), epoch)
    # Older CH3 configurations selected the opposite polarity. Page 311
    # alone cannot certify a falling edge, including in partial downloads.
    raw_tick = sd if edge_seen else None
    evidence = dict(start_ms=start, sd_initial_high=start_high, sd_dma_raw_tick=raw_tick,
                    sd_dma_error=dma_error, frozen_tick=frozen)
    edges = decode_sd_edges(pages[SD_EDGES_PAGE], evidence) if SD_EDGES_PAGE in pages else None
    verified_fall = edges is not None and edges["state"] in ("fall_only", "ordered_dma_reads")
    break_order = sd_order = "unresolved"
    relative = None
    if last is not None and last["trgo_tick"] is not None:
        trigger = last["trgo_tick"]
        end = last["observation_end_tick"]
        relative = dict(sd_dma_us=(sd - trigger) * 1e6 / TIM2_HZ if verified_fall else None,
                        break_irq_us=delta(irq, trigger) * 1e6 / TIM2_HZ if break_seen else None,
                        adc_observed_by_us=delta(end, trigger) * 1e6 / TIM2_HZ)
        if break_seen and delta(irq, trigger) < 0:
            break_order = "break_before_captured_trigger"
        elif break_seen and not last["bif_observed"] and delta(irq, end) > 0:
            break_order = "adc_complete_before_bif_assertion"
        if verified_fall:
            # TIM2 starts at zero and the bounded capture ends before wrap.
            # Signed modular deltas would reverse events >12.63 s apart.
            if sd < trigger:
                sd_order = "sd_low_before_captured_trigger"
            elif not last["exti_pending_observed"] and sd > end:
                sd_order = "adc_complete_before_exti_latched"
    result = dict(**evidence, timer_hz=TIM2_HZ, raw_timebase="TIM2",
                sd_first_falling_dma_tick=sd if verified_fall else None,
                break_first_irq_tick=irq if break_seen else None,
                break_irq_tim1_sr=sr if break_seen else None, break_irq_sd_high=bool(level) if break_seen else None,
                last_adc=last, previous_adc=previous, relative_to_trgo=relative,
                break_order=break_order, sd_order=sd_order,
                rank_spacing_us=1e6 * RANK_PERIOD / TIM2_HZ,
                rank_time_nominal=True, sd_dma_timestamp_is_upper_bound=verified_fall)
    if entry is not None:
        result["break_entry"] = decode_break_entry(entry, epoch, irq, frozen, sd if edge_seen else None, dma_error)
    if edges is not None:
        result["sd_edges"] = edges
    return result


def check_legacy_snapshot(decoded, saved):
    """Compare old archive data while discarding only obsolete SD interpretations."""
    expected = dict(saved)
    expected["sd_dma_raw_tick"] = expected["sd_first_falling_dma_tick"]
    expected.update(sd_first_falling_dma_tick=None, sd_dma_timestamp_is_upper_bound=False,
                    sd_order="unresolved")
    if expected["relative_to_trgo"] is not None:
        expected["relative_to_trgo"] = dict(expected["relative_to_trgo"], sd_dma_us=None)
    if expected != decoded:
        raise ValueError("Timeline differs from the original capture")
