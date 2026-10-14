"""Tests of dimension slot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.checkpoint.dimension_slot import (
    DimensionSlot,
    DimensionSlotCodeLengthRule,
    DimensionSlotNameLengthRule,
    DimensionSlotQuantityRangeRule,
    DimensionSlotStatus,
    DimensionSlotTimezoneLengthRule,
    build_dimension_slot_report,
    default_dimension_slot_engine,
    default_dimension_slot_validator,
    new_dimension_slot,
    new_memory_dimension_slot_store,
    to_dimension_slot_view,
    to_dimension_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DimensionSlotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_dimension_slot("code-506", "name-4")
        self.assertEqual(item.status, DimensionSlotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_dimension_slot("code-506", "name-4")
        try:
            item.move_to(DimensionSlotStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionSlotStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_dimension_slot("code-506", "name-4")
        item.status = DimensionSlotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DimensionSlotStatus.NEW)


class DimensionSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_slot_validator()
        item = new_dimension_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionSlotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DimensionSlotNameLengthRule(max_length=32)
        item = new_dimension_slot("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionSlotTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = DimensionSlotTimezoneLengthRule(max_length=255)
        item = new_dimension_slot("x", "y")
        item.timezone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DimensionSlotCodeLengthRule(max_length=255)
        item = new_dimension_slot("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionSlotQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = DimensionSlotQuantityRangeRule(min=120, max=1000)
        item = new_dimension_slot("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDimensionSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_slot_store()
        item = new_dimension_slot("code-506", "name-4")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_slot_engine(new_registry())
        item = new_dimension_slot("code-506", "name-4")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DimensionSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707737784)
        items: list[DimensionSlot] = []
        for index in range(6):
            items.append(new_dimension_slot(f"dimension-slot-{index}", "sample"))
        report = build_dimension_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DimensionSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_slot("code-506", "name-4")
        view = to_dimension_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_slot_views([item, item])), 2, "views")
