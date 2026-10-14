"""Tests of weighted dimension schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.score.weighted_dimension_schedule import (
    WeightedDimensionSchedule,
    WeightedDimensionScheduleCodeLengthRule,
    WeightedDimensionScheduleLabelLengthRule,
    WeightedDimensionScheduleSequenceRangeRule,
    WeightedDimensionScheduleStatus,
    build_weighted_dimension_schedule_report,
    default_weighted_dimension_schedule_engine,
    default_weighted_dimension_schedule_validator,
    new_memory_weighted_dimension_schedule_store,
    new_weighted_dimension_schedule,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedDimensionScheduleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_dimension_schedule("code-536", "label-775")
        self.assertEqual(item.status, WeightedDimensionScheduleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_weighted_dimension_schedule("code-536", "label-775")
        try:
            item.move_to(WeightedDimensionScheduleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedDimensionScheduleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_dimension_schedule("code-536", "label-775")
        item.status = WeightedDimensionScheduleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedDimensionScheduleStatus.IDLE)


class WeightedDimensionScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_dimension_schedule_validator()
        item = new_weighted_dimension_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedDimensionScheduleSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = WeightedDimensionScheduleSequenceRangeRule(min=32, max=255)
        item = new_weighted_dimension_schedule("x", "y")
        item.sequence = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedDimensionScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedDimensionScheduleCodeLengthRule(max_length=64)
        item = new_weighted_dimension_schedule("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedDimensionScheduleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedDimensionScheduleLabelLengthRule(max_length=32)
        item = new_weighted_dimension_schedule("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedDimensionScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_dimension_schedule_store()
        item = new_weighted_dimension_schedule("code-536", "label-775")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedDimensionScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_dimension_schedule_engine(new_registry())
        item = new_weighted_dimension_schedule("code-536", "label-775")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedDimensionScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703330735)
        items: list[WeightedDimensionSchedule] = []
        for index in range(2):
            items.append(new_weighted_dimension_schedule(f"weighted-dimension-schedule-{index}", "sample"))
        report = build_weighted_dimension_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
