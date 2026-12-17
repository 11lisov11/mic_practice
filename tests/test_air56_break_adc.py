"""Packet-only tests. No network, USB, or board emulator required."""
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from air56_break_adc_timeline import check_legacy_snapshot, decode_timeline
from air56_event_review import adjacent_ranks, review


def words(*values):
    return struct.pack("<8I", *values)


def event(fall=850, rise=970, flags=9, counts=0, rg=0, isr=0x2200, trigger=900):
    frozen = max(trigger + 900, 2000)
    return {
        311: words(0x31545645, 37, fall, 0, 0, 0, frozen, flags),
        312: words(0x31544441, 37, trigger, trigger+500, 33120 << 16 | 33072,
                   33072 << 16 | 33104, trigger+620, 0x1000b),
        315: words(0x31454453, 37, fall, rise, isr, rg, counts, 64),
    }


class BreakEvidence(unittest.TestCase):
    def test_old_ch3_is_not_a_falling_edge(self):
        pages = event()
        del pages[315]
        t = decode_timeline(pages, 37)
        self.assertEqual(t["sd_dma_raw_tick"], 850)
        self.assertIsNone(t["sd_first_falling_dma_tick"])
        self.assertIsNone(t["relative_to_trgo"]["sd_dma_us"])
        self.assertEqual(t["sd_order"], "unresolved")
        self.assertFalse(t["sd_dma_timestamp_is_upper_bound"])
        with self.assertRaises(ValueError):
            decode_timeline(pages, 37, require_sd_edges=True)
        original = dict(t, sd_first_falling_dma_tick=850, sd_order="sd_low_before_captured_trigger")
        del original["sd_dma_raw_tick"]
        check_legacy_snapshot(t, original)
        with self.assertRaises(ValueError):
            check_legacy_snapshot(t, dict(original, frozen_tick=123))

    def test_dual_capture_requires_consistent_evidence(self):
        for overrides in (dict(flags=1), dict(rg=2), dict(counts=1), dict(rise=700),
                          dict(rise=2050), dict(fall=2050, counts=65536, isr=512)):
            with self.subTest(**overrides):
                t = decode_timeline(event(**overrides), 37)
                self.assertIsNone(t["sd_first_falling_dma_tick"])
                self.assertEqual(t["sd_order"], "unresolved")
                self.assertIsNone(t["sd_edges"]["dma_read_separation_us"])
        for trigger in (900, 3_000_000_000):
            t = decode_timeline(event(trigger=trigger), 37)
            self.assertEqual(t["sd_order"], "sd_low_before_captured_trigger")
            self.assertLess(t["relative_to_trgo"]["sd_dma_us"], 0)
        t = decode_timeline(event(fall=1650, counts=65536, isr=512), 37)
        self.assertEqual(t["sd_order"], "adc_complete_before_exti_latched")
        self.assertIsNone(t["sd_edges"]["dma_read_separation_us"])

    def test_overcapture_cannot_authorize_trigger(self):
        pages = event()
        for flags in (0x10081, 0x10083, 0x10001):
            pages[312] = pages[312][:28] + struct.pack("<I", flags)
            with self.assertRaises(ValueError):
                decode_timeline(pages, 37)


class AdcEvidence(unittest.TestCase):
    def test_adjacent_ranks_require_matching_period_and_channels(self):
        pages = event(trigger=11524)
        pages[313] = event()[312]
        t = decode_timeline(pages, 37)
        self.assertEqual(adjacent_ranks(t)["mixed_rank_sum_step_lsb12"], [0, 0])
        for edit in (dict(sector=6), dict(trgo_tick=899), dict(trgo_tick=None),
                     dict(observation_end_tick=11524), dict(trgo_overcapture=True),
                     dict(rank2=None), dict(rank2=dict(phases="UV", jdr=[33073, 33072])),
                     dict(rank1=dict(phases="UV", jdr=[33072, 33120]))):
            with self.subTest(**edit):
                changed = dict(t, previous_adc=dict(t["previous_adc"], **edit))
                self.assertNotEqual(adjacent_ranks(changed)["state"], "comparable")

    def test_break_projection_only_from_matching_probe(self):
        pages = event(trigger=11524)
        del pages[315]
        pages[312] = pages[312][:28] + struct.pack("<I", 0x1004b)
        pages[313] = event()[312]
        pages[309] = struct.pack("<4I7H2B", 0x31564D44, 37, 12776, 33120 << 16 | 33072,
                                 33072, 33072, 33072, 33072, 33112, 33097, 5014, 1, 1)
        for delay, counter, direction in [(8479, 2869, "up"), (2868, 2742, "down")]:
            pages[311] = words(0x31545645, 37, 0, 11524+delay, 128, 0, 26000, 10)
            t = decode_timeline(pages, 37)
            proj = review(t, pages)["irq_projection"]
            self.assertEqual((proj["counter"], proj["direction"]), (counter, direction))
            self.assertFalse(proj["sd_edge_time_measured"])
        for irq in (11200, 12000, 22148, 26001):
            proj = review(dict(t, break_first_irq_tick=irq), pages)["irq_projection"]
            self.assertNotIn("counter", proj)
        pages[309] = pages[309][:20] + struct.pack("<H", 33056) + pages[309][22:]
        self.assertEqual(review(t, pages)["irq_projection"]["state"], "unmatched_previous")
        pages.pop(309)
        self.assertNotIn("counter", review(t, pages)["irq_projection"])

    def test_recover_v_from_312_when_309_was_overwritten(self):
        pages = event()
        raw = 30688 << 16 | 34144
        pages[312] = words(0x31544441, 37, 900, 1400, raw, 33072 << 16 | 31728, 1520, 0x5000f)
        data = struct.pack("<16I", 0x3150434C, 37, 42, 2000, 5, raw, 33079, 33051, 33120,
                           (2363 << 16) | (-1065 & 65535), 4, 4911, 0, 0, 5184 << 16, 0)
        pages[257], pages[258] = data[:32], data[32:]
        pages[309] = struct.pack("<4I7H2B", 0x31564D44, 37, 3000, 33072 << 16 | 33024,
                                 33040, 33072, 0, 0, 33078, 33051, 5184, 5, 0)
        t = decode_timeline(pages, 37)
        result = review(t, pages)["comparison"]
        self.assertFalse(result["probe_matches_frame"])
        v = result["phases"]["V"]
        self.assertEqual(v["adc_order"], [2, 1])
        self.assertEqual(v["difference_lsb12"], -63.3125)
        self.assertAlmostEqual(v["rank1_nominal_A"], 1.416506, places=5)
        self.assertAlmostEqual(v["rank2_nominal_A"], .809261, places=5)
        earlier = words(0x31544441, 37, 900, 1400, 31760 << 16 | 34272,
                        33056 << 16 | 31792, 1520, 0x5004b)
        later = words(0x31544441, 37, 11524, 12024, raw, 33072 << 16 | 31728, 12144, 0x5000f)
        pair = {311: words(0x31545645, 37, 0, 12700, 128, 0, 14000, 10), 312: later, 313: earlier}
        report = review(decode_timeline(pair, 37), pages)
        self.assertEqual(report["irq_projection"]["state"], "unmatched_compare")
        ranks = report["adjacent_ranks"]
        self.assertEqual(ranks["rank1_step_lsb12"], {"U": 8, "V": 67})
        self.assertEqual(ranks["rank2_step_lsb12"], {"V": 4, "W": -1})
        self.assertEqual(ranks["repeat_minus_first_step_lsb12"], {"V": -63})
        self.assertEqual(ranks["mixed_rank_sum_step_lsb12"], [74, 11])
        for change in ({309: pages[309][:-1] + b"\x02"},
                       {257: data[:20] + words(1, 2, 3, 4, 5, 6, 7, 8)[:12]},
                       {309: pages[309][:26] + struct.pack("<H", 33052) + pages[309][28:]}):
            with self.assertRaises(ValueError):
                review(t, {**pages, **change})

    def test_uw_repeats_are_not_cross_channel(self):
        pages = event()
        raw = 33120 << 16 | 33072
        pages[312] = words(0x31544441, 37, 900, 1400, raw, 33072 << 16 | 33104, 1520, 0x2000b)
        pages[310] = struct.pack("<4I7H2B", 0x31575544, 37, 1000, raw,
                                 33104, 33072, 0, 0, 33092, 33100, 5014, 2, 0)
        result = review(decode_timeline(pages, 37), pages)["comparison"]
        self.assertTrue(result["probe_matches_frame"])
        self.assertEqual(result["phases"]["U"]["difference_lsb12"], -2)
        self.assertEqual(result["phases"]["W"]["difference_lsb12"], 3)
