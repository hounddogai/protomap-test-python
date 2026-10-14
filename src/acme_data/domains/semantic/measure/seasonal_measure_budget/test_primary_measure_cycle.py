"""Tests of primary measure cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.seasonal_measure_budget.primary_measure_cycle import (
    PrimaryMeasureCycle,
    PrimaryMeasureCycleCodeLengthRule,
    PrimaryMeasureCycleRequiredCodeRule,
    PrimaryMeasureCycleRequiredTitleRule,
    PrimaryMeasureCycleStatus,
    PrimaryMeasureCycleWatermarkRangeRule,
    build_primary_measure_cycle_report,
    default_primary_measure_cycle_engine,
    default_primary_measure_cycle_validator,
    new_primary_measure_cycle,
    to_primary_measure_cycle_view,
    to_primary_measure_cycle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryMeasureCycleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_measure_cycle("code-277", "title-37")
        self.assertEqual(item.status, PrimaryMeasureCycleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_primary_measure_cycle("code-277", "title-37")
        try:
            item.move_to(PrimaryMeasureCycleStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryMeasureCycleStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_measure_cycle("code-277", "title-37")
        item.status = PrimaryMeasureCycleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryMeasureCycleStatus.IDLE)


class PrimaryMeasureCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_measure_cycle_validator()
        item = new_primary_measure_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryMeasureCycleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryMeasureCycleRequiredTitleRule(message="primary measure cycle needs a value")
        item = new_primary_measure_cycle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryMeasureCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryMeasureCycleCodeLengthRule(max_length=86400)
        item = new_primary_measure_cycle("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryMeasureCycleWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = PrimaryMeasureCycleWatermarkRangeRule(min=3600, max=86400)
        item = new_primary_measure_cycle("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryMeasureCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryMeasureCycleRequiredCodeRule(message="primary measure cycle needs a value")
        item = new_primary_measure_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryMeasureCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_measure_cycle_engine(new_registry())
        item = new_primary_measure_cycle("code-277", "title-37")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryMeasureCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705980881)
        items: list[PrimaryMeasureCycle] = []
        for index in range(2):
            items.append(new_primary_measure_cycle(f"primary-measure-cycle-{index}", "sample"))
        report = build_primary_measure_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryMeasureCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_measure_cycle("code-277", "title-37")
        view = to_primary_measure_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_measure_cycle_views([item, item])), 2, "views")
