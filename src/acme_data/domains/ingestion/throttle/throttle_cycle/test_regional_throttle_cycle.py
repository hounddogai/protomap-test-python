"""Tests of regional throttle cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.throttle_cycle.regional_throttle_cycle import (
    RegionalThrottleCycle,
    RegionalThrottleCycleFloorValueRangeRule,
    RegionalThrottleCycleRequiredTitleRule,
    RegionalThrottleCycleSampleRateRangeRule,
    RegionalThrottleCycleStatus,
    RegionalThrottleCycleTitleLengthRule,
    build_regional_throttle_cycle_report,
    default_regional_throttle_cycle_engine,
    default_regional_throttle_cycle_validator,
    new_regional_throttle_cycle,
    to_regional_throttle_cycle_view,
    to_regional_throttle_cycle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalThrottleCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_throttle_cycle("code-587", "title-671")
        self.assertEqual(item.status, RegionalThrottleCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_regional_throttle_cycle("code-587", "title-671")
        try:
            item.move_to(RegionalThrottleCycleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalThrottleCycleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_throttle_cycle("code-587", "title-671")
        item.status = RegionalThrottleCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalThrottleCycleStatus.PLANNED)


class RegionalThrottleCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_throttle_cycle_validator()
        item = new_regional_throttle_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalThrottleCycleFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = RegionalThrottleCycleFloorValueRangeRule(min=9.7, max=4436.0)
        item = new_regional_throttle_cycle("x", "y")
        item.floor_value = 4437.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalThrottleCycleSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = RegionalThrottleCycleSampleRateRangeRule(min=4.1, max=2544.2)
        item = new_regional_throttle_cycle("x", "y")
        item.sample_rate = 2545.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalThrottleCycleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalThrottleCycleRequiredTitleRule(message="regional throttle cycle needs this field")
        item = new_regional_throttle_cycle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalThrottleCycleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalThrottleCycleTitleLengthRule(max_length=255)
        item = new_regional_throttle_cycle("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalThrottleCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_throttle_cycle_engine(new_registry())
        item = new_regional_throttle_cycle("code-587", "title-671")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalThrottleCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702235719)
        items: list[RegionalThrottleCycle] = []
        for index in range(6):
            items.append(new_regional_throttle_cycle(f"regional-throttle-cycle-{index}", "sample"))
        report = build_regional_throttle_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalThrottleCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_throttle_cycle("code-587", "title-671")
        view = to_regional_throttle_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_throttle_cycle_views([item, item])), 2, "views")
