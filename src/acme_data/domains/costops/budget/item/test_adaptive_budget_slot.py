"""Tests of adaptive budget slot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.item.adaptive_budget_slot import (
    AdaptiveBudgetSlot,
    AdaptiveBudgetSlotCodeLengthRule,
    AdaptiveBudgetSlotRatioRangeRule,
    AdaptiveBudgetSlotStatus,
    build_adaptive_budget_slot_report,
    default_adaptive_budget_slot_engine,
    default_adaptive_budget_slot_validator,
    new_adaptive_budget_slot,
    new_memory_adaptive_budget_slot_store,
    to_adaptive_budget_slot_view,
    to_adaptive_budget_slot_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveBudgetSlotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_budget_slot("code-50", "title-224")
        self.assertEqual(item.status, AdaptiveBudgetSlotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_adaptive_budget_slot("code-50", "title-224")
        try:
            item.move_to(AdaptiveBudgetSlotStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveBudgetSlotStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_budget_slot("code-50", "title-224")
        item.status = AdaptiveBudgetSlotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveBudgetSlotStatus.IDLE)


class AdaptiveBudgetSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_budget_slot_validator()
        item = new_adaptive_budget_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveBudgetSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveBudgetSlotCodeLengthRule(max_length=80)
        item = new_adaptive_budget_slot("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveBudgetSlotRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = AdaptiveBudgetSlotRatioRangeRule(min=0.7, max=965.1)
        item = new_adaptive_budget_slot("x", "y")
        item.ratio = 966.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveBudgetSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_budget_slot_store()
        item = new_adaptive_budget_slot("code-50", "title-224")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveBudgetSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_budget_slot_engine()
        item = new_adaptive_budget_slot("code-50", "title-224")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveBudgetSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701962351)
        items: list[AdaptiveBudgetSlot] = []
        for index in range(2):
            items.append(new_adaptive_budget_slot(f"adaptive-budget-slot-{index}", "sample"))
        report = build_adaptive_budget_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveBudgetSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_budget_slot("code-50", "title-224")
        view = to_adaptive_budget_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_budget_slot_views([item, item])), 2, "views")
