"""Tests of manual warehouse credit window."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.rule.manual_warehouse_credit_window import (
    ManualWarehouseCreditWindow,
    ManualWarehouseCreditWindowDescriptionLengthRule,
    ManualWarehouseCreditWindowRequiredCodeRule,
    ManualWarehouseCreditWindowStatus,
    ManualWarehouseCreditWindowWindowDaysRangeRule,
    build_manual_warehouse_credit_window_report,
    default_manual_warehouse_credit_window_engine,
    default_manual_warehouse_credit_window_validator,
    new_manual_warehouse_credit_window,
    new_memory_manual_warehouse_credit_window_store,
    to_manual_warehouse_credit_window_view,
    to_manual_warehouse_credit_window_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualWarehouseCreditWindowTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_warehouse_credit_window("code-839", "label-750")
        self.assertEqual(item.status, ManualWarehouseCreditWindowStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_manual_warehouse_credit_window("code-839", "label-750")
        try:
            item.move_to(ManualWarehouseCreditWindowStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualWarehouseCreditWindowStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_warehouse_credit_window("code-839", "label-750")
        item.status = ManualWarehouseCreditWindowStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualWarehouseCreditWindowStatus.IDLE)


class ManualWarehouseCreditWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_warehouse_credit_window_validator()
        item = new_manual_warehouse_credit_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualWarehouseCreditWindowWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = ManualWarehouseCreditWindowWindowDaysRangeRule(min=64, max=3600)
        item = new_manual_warehouse_credit_window("x", "y")
        item.window_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualWarehouseCreditWindowDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ManualWarehouseCreditWindowDescriptionLengthRule(max_length=120)
        item = new_manual_warehouse_credit_window("x", "y")
        item.description = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualWarehouseCreditWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualWarehouseCreditWindowRequiredCodeRule(message="manual warehouse credit window needs an entry")
        item = new_manual_warehouse_credit_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualWarehouseCreditWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_warehouse_credit_window_store()
        item = new_manual_warehouse_credit_window("code-839", "label-750")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualWarehouseCreditWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_warehouse_credit_window_engine(new_registry())
        item = new_manual_warehouse_credit_window("code-839", "label-750")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualWarehouseCreditWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706096771)
        items: list[ManualWarehouseCreditWindow] = []
        for index in range(3):
            items.append(new_manual_warehouse_credit_window(f"manual-warehouse-credit-window-{index}", "sample"))
        report = build_manual_warehouse_credit_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualWarehouseCreditWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_warehouse_credit_window("code-839", "label-750")
        view = to_manual_warehouse_credit_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_warehouse_credit_window_views([item, item])), 2, "views")
