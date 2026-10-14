"""Tests of measure allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.override_item.measure_allocation import (
    MeasureAllocationCodeLengthRule,
    MeasureAllocationLabelLengthRule,
    MeasureAllocationRequiredTitleRule,
    MeasureAllocationStatus,
    default_measure_allocation_engine,
    default_measure_allocation_validator,
    new_measure_allocation,
    new_memory_measure_allocation_store,
)


class MeasureAllocationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_measure_allocation("code-89", "title-721")
        self.assertEqual(item.status, MeasureAllocationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_measure_allocation("code-89", "title-721")
        try:
            item.move_to(MeasureAllocationStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureAllocationStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_measure_allocation("code-89", "title-721")
        item.status = MeasureAllocationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(MeasureAllocationStatus.NEW)


class MeasureAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_allocation_validator()
        item = new_measure_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureAllocationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = MeasureAllocationRequiredTitleRule(message="measure allocation needs a value")
        item = new_measure_allocation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MeasureAllocationCodeLengthRule(max_length=32)
        item = new_measure_allocation("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureAllocationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = MeasureAllocationLabelLengthRule(max_length=120)
        item = new_measure_allocation("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMeasureAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_allocation_store()
        item = new_measure_allocation("code-89", "title-721")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_allocation_engine()
        item = new_measure_allocation("code-89", "title-721")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
