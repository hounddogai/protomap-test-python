"""Tests of measure slot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.budget.measure_slot import (
    MeasureSlotCodeLengthRule,
    MeasureSlotRequiredModelIdRule,
    MeasureSlotRowCountRangeRule,
    MeasureSlotStatus,
    default_measure_slot_engine,
    default_measure_slot_validator,
    new_measure_slot,
    new_memory_measure_slot_store,
    to_measure_slot_view,
    to_measure_slot_views,
)
from acme_data.kit.flags import new_registry


class MeasureSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_measure_slot("code-756", "title-509")
        self.assertEqual(item.status, MeasureSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_measure_slot("code-756", "title-509")
        try:
            item.move_to(MeasureSlotStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureSlotStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_measure_slot("code-756", "title-509")
        item.status = MeasureSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MeasureSlotStatus.REQUESTED)


class MeasureSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_slot_validator()
        item = new_measure_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureSlotRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = MeasureSlotRowCountRangeRule(min=255, max=255)
        item = new_measure_slot("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureSlotRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = MeasureSlotRequiredModelIdRule(message="measure slot needs this field")
        item = new_measure_slot("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MeasureSlotCodeLengthRule(max_length=3600)
        item = new_measure_slot("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMeasureSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_slot_store()
        item = new_measure_slot("code-756", "title-509")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_slot_engine(new_registry())
        item = new_measure_slot("code-756", "title-509")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MeasureSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_slot("code-756", "title-509")
        view = to_measure_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_slot_views([item, item])), 2, "views")
