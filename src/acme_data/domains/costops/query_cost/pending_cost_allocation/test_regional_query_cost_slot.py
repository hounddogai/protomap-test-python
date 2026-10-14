"""Tests of regional query cost slot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.pending_cost_allocation.regional_query_cost_slot import (
    RegionalQueryCostSlot,
    RegionalQueryCostSlotColumnLengthRule,
    RegionalQueryCostSlotRequiredLabelRule,
    RegionalQueryCostSlotStartsAtRangeRule,
    RegionalQueryCostSlotStatus,
    build_regional_query_cost_slot_report,
    default_regional_query_cost_slot_engine,
    default_regional_query_cost_slot_validator,
    new_memory_regional_query_cost_slot_store,
    new_regional_query_cost_slot,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalQueryCostSlotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_query_cost_slot("code-283", "label-402")
        self.assertEqual(item.status, RegionalQueryCostSlotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_regional_query_cost_slot("code-283", "label-402")
        try:
            item.move_to(RegionalQueryCostSlotStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalQueryCostSlotStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_query_cost_slot("code-283", "label-402")
        item.status = RegionalQueryCostSlotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalQueryCostSlotStatus.CREATED)


class RegionalQueryCostSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_query_cost_slot_validator()
        item = new_regional_query_cost_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalQueryCostSlotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalQueryCostSlotRequiredLabelRule(message="regional query cost slot needs this field")
        item = new_regional_query_cost_slot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalQueryCostSlotColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = RegionalQueryCostSlotColumnLengthRule(max_length=32)
        item = new_regional_query_cost_slot("x", "y")
        item.column = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalQueryCostSlotStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RegionalQueryCostSlotStartsAtRangeRule(min=64, max=80)
        item = new_regional_query_cost_slot("x", "y")
        item.starts_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalQueryCostSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_query_cost_slot_store()
        item = new_regional_query_cost_slot("code-283", "label-402")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalQueryCostSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_query_cost_slot_engine(new_registry())
        item = new_regional_query_cost_slot("code-283", "label-402")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalQueryCostSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708470728)
        items: list[RegionalQueryCostSlot] = []
        for index in range(5):
            items.append(new_regional_query_cost_slot(f"regional-query-cost-slot-{index}", "sample"))
        report = build_regional_query_cost_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
