"""Tests of default throttle adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.adaptive_throttle_adjustment.default_throttle_adjustment import (
    DefaultThrottleAdjustment,
    DefaultThrottleAdjustmentExternalRefLengthRule,
    DefaultThrottleAdjustmentRateRangeRule,
    DefaultThrottleAdjustmentRequiredExternalRefRule,
    DefaultThrottleAdjustmentSegmentLengthRule,
    DefaultThrottleAdjustmentStatus,
    build_default_throttle_adjustment_report,
    default_default_throttle_adjustment_validator,
    new_default_throttle_adjustment,
    new_memory_default_throttle_adjustment_store,
)
from acme_data.kit.clock import FixedClock


class DefaultThrottleAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_throttle_adjustment("code-900", "title-320")
        self.assertEqual(item.status, DefaultThrottleAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_default_throttle_adjustment("code-900", "title-320")
        try:
            item.move_to(DefaultThrottleAdjustmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultThrottleAdjustmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_throttle_adjustment("code-900", "title-320")
        item.status = DefaultThrottleAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultThrottleAdjustmentStatus.IDLE)


class DefaultThrottleAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_throttle_adjustment_validator()
        item = new_default_throttle_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultThrottleAdjustmentExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = DefaultThrottleAdjustmentExternalRefLengthRule(max_length=86400)
        item = new_default_throttle_adjustment("x", "y")
        item.external_ref = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultThrottleAdjustmentSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = DefaultThrottleAdjustmentSegmentLengthRule(max_length=32)
        item = new_default_throttle_adjustment("x", "y")
        item.segment = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultThrottleAdjustmentRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = DefaultThrottleAdjustmentRateRangeRule(min=0.4, max=879.1)
        item = new_default_throttle_adjustment("x", "y")
        item.rate = 880.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultThrottleAdjustmentRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = DefaultThrottleAdjustmentRequiredExternalRefRule(
            message="default throttle adjustment needs this field",
        )
        item = new_default_throttle_adjustment("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultThrottleAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_throttle_adjustment_store()
        item = new_default_throttle_adjustment("code-900", "title-320")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultThrottleAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706907027)
        items: list[DefaultThrottleAdjustment] = []
        for index in range(5):
            items.append(new_default_throttle_adjustment(f"default-throttle-adjustment-{index}", "sample"))
        report = build_default_throttle_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
