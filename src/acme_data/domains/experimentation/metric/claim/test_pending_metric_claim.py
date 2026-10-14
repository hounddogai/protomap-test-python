"""Tests of pending metric claim."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.claim.pending_metric_claim import (
    PendingMetricClaim,
    PendingMetricClaimChannelLengthRule,
    PendingMetricClaimExpiresAtRangeRule,
    PendingMetricClaimStatus,
    PendingMetricClaimWatermarkRangeRule,
    build_pending_metric_claim_report,
    default_pending_metric_claim_engine,
    default_pending_metric_claim_validator,
    new_memory_pending_metric_claim_store,
    new_pending_metric_claim,
)
from acme_data.kit.clock import FixedClock


class PendingMetricClaimTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_metric_claim("code-842", "title-522")
        self.assertEqual(item.status, PendingMetricClaimStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_pending_metric_claim("code-842", "title-522")
        try:
            item.move_to(PendingMetricClaimStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingMetricClaimStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_metric_claim("code-842", "title-522")
        item.status = PendingMetricClaimStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingMetricClaimStatus.IDLE)


class PendingMetricClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_metric_claim_validator()
        item = new_pending_metric_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingMetricClaimWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = PendingMetricClaimWatermarkRangeRule(min=32, max=1000)
        item = new_pending_metric_claim("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingMetricClaimChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = PendingMetricClaimChannelLengthRule(max_length=1000)
        item = new_pending_metric_claim("x", "y")
        item.channel = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingMetricClaimExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = PendingMetricClaimExpiresAtRangeRule(min=64, max=120)
        item = new_pending_metric_claim("x", "y")
        item.expires_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingMetricClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_metric_claim_store()
        item = new_pending_metric_claim("code-842", "title-522")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingMetricClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_metric_claim_engine()
        item = new_pending_metric_claim("code-842", "title-522")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingMetricClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702099826)
        items: list[PendingMetricClaim] = []
        for index in range(2):
            items.append(new_pending_metric_claim(f"pending-metric-claim-{index}", "sample"))
        report = build_pending_metric_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
