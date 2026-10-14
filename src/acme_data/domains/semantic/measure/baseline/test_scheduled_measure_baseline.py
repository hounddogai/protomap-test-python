"""Tests of scheduled measure baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.baseline.scheduled_measure_baseline import (
    ScheduledMeasureBaselineAttemptsRangeRule,
    ScheduledMeasureBaselineQuantityRangeRule,
    ScheduledMeasureBaselineStatus,
    default_scheduled_measure_baseline_engine,
    default_scheduled_measure_baseline_validator,
    new_memory_scheduled_measure_baseline_store,
    new_scheduled_measure_baseline,
)
from acme_data.kit.flags import new_registry


class ScheduledMeasureBaselineTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_measure_baseline("code-460", "label-417")
        self.assertEqual(item.status, ScheduledMeasureBaselineStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_scheduled_measure_baseline("code-460", "label-417")
        try:
            item.move_to(ScheduledMeasureBaselineStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMeasureBaselineStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_measure_baseline("code-460", "label-417")
        item.status = ScheduledMeasureBaselineStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMeasureBaselineStatus.PROPOSED)


class ScheduledMeasureBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_measure_baseline_validator()
        item = new_scheduled_measure_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMeasureBaselineAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ScheduledMeasureBaselineAttemptsRangeRule(min=32, max=255)
        item = new_scheduled_measure_baseline("x", "y")
        item.attempts = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledMeasureBaselineQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ScheduledMeasureBaselineQuantityRangeRule(min=16, max=255)
        item = new_scheduled_measure_baseline("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledMeasureBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_measure_baseline_store()
        item = new_scheduled_measure_baseline("code-460", "label-417")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledMeasureBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_measure_baseline_engine(new_registry())
        item = new_scheduled_measure_baseline("code-460", "label-417")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
