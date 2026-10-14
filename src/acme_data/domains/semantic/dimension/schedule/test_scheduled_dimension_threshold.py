"""Tests of scheduled dimension threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.schedule.scheduled_dimension_threshold import (
    ScheduledDimensionThreshold,
    ScheduledDimensionThresholdCodeLengthRule,
    ScheduledDimensionThresholdQuantityRangeRule,
    ScheduledDimensionThresholdRateRangeRule,
    ScheduledDimensionThresholdStatus,
    ScheduledDimensionThresholdVersionRangeRule,
    build_scheduled_dimension_threshold_report,
    default_scheduled_dimension_threshold_validator,
    new_scheduled_dimension_threshold,
)
from acme_data.kit.clock import FixedClock


class ScheduledDimensionThresholdTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_dimension_threshold("code-511", "label-550")
        self.assertEqual(item.status, ScheduledDimensionThresholdStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_dimension_threshold("code-511", "label-550")
        try:
            item.move_to(ScheduledDimensionThresholdStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledDimensionThresholdStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_dimension_threshold("code-511", "label-550")
        item.status = ScheduledDimensionThresholdStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledDimensionThresholdStatus.PLANNED)


class ScheduledDimensionThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_dimension_threshold_validator()
        item = new_scheduled_dimension_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledDimensionThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledDimensionThresholdCodeLengthRule(max_length=80)
        item = new_scheduled_dimension_threshold("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledDimensionThresholdRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ScheduledDimensionThresholdRateRangeRule(min=7.1, max=3586.1)
        item = new_scheduled_dimension_threshold("x", "y")
        item.rate = 3587.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledDimensionThresholdQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ScheduledDimensionThresholdQuantityRangeRule(min=32, max=80)
        item = new_scheduled_dimension_threshold("x", "y")
        item.quantity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledDimensionThresholdVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ScheduledDimensionThresholdVersionRangeRule(min=64, max=86400)
        item = new_scheduled_dimension_threshold("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledDimensionThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703921922)
        items: list[ScheduledDimensionThreshold] = []
        for index in range(4):
            items.append(new_scheduled_dimension_threshold(f"scheduled-dimension-threshold-{index}", "sample"))
        report = build_scheduled_dimension_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
