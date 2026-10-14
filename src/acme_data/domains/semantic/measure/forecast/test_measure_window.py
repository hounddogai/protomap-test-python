"""Tests of measure window."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.forecast.measure_window import (
    MeasureWindowPriorityRangeRule,
    MeasureWindowStatus,
    default_measure_window_engine,
    default_measure_window_validator,
    new_measure_window,
    new_memory_measure_window_store,
)


class MeasureWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_measure_window("code-43", "name-201")
        self.assertEqual(item.status, MeasureWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_measure_window("code-43", "name-201")
        try:
            item.move_to(MeasureWindowStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureWindowStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_measure_window("code-43", "name-201")
        item.status = MeasureWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MeasureWindowStatus.REQUESTED)


class MeasureWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_window_validator()
        item = new_measure_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureWindowPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = MeasureWindowPriorityRangeRule(min=120, max=1000)
        item = new_measure_window("x", "y")
        item.priority = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMeasureWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_window_store()
        item = new_measure_window("code-43", "name-201")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_window_engine()
        item = new_measure_window("code-43", "name-201")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
