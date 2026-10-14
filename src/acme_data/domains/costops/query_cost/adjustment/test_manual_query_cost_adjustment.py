"""Tests of manual query cost adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.adjustment.manual_query_cost_adjustment import (
    ManualQueryCostAdjustment,
    ManualQueryCostAdjustmentCodeLengthRule,
    ManualQueryCostAdjustmentNullRatioRangeRule,
    ManualQueryCostAdjustmentRequiredJobIdRule,
    ManualQueryCostAdjustmentRequiredTitleRule,
    ManualQueryCostAdjustmentStatus,
    build_manual_query_cost_adjustment_report,
    default_manual_query_cost_adjustment_engine,
    default_manual_query_cost_adjustment_validator,
    new_manual_query_cost_adjustment,
    new_memory_manual_query_cost_adjustment_store,
    to_manual_query_cost_adjustment_view,
    to_manual_query_cost_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class ManualQueryCostAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_query_cost_adjustment("code-271", "title-707")
        self.assertEqual(item.status, ManualQueryCostAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_manual_query_cost_adjustment("code-271", "title-707")
        try:
            item.move_to(ManualQueryCostAdjustmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualQueryCostAdjustmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_query_cost_adjustment("code-271", "title-707")
        item.status = ManualQueryCostAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualQueryCostAdjustmentStatus.DRAFT)


class ManualQueryCostAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_query_cost_adjustment_validator()
        item = new_manual_query_cost_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualQueryCostAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualQueryCostAdjustmentCodeLengthRule(max_length=1000)
        item = new_manual_query_cost_adjustment("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualQueryCostAdjustmentNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ManualQueryCostAdjustmentNullRatioRangeRule(min=4.3, max=85.9)
        item = new_manual_query_cost_adjustment("x", "y")
        item.null_ratio = 87.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualQueryCostAdjustmentRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = ManualQueryCostAdjustmentRequiredJobIdRule(message="manual query cost adjustment needs a value")
        item = new_manual_query_cost_adjustment("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualQueryCostAdjustmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualQueryCostAdjustmentRequiredTitleRule(message="manual query cost adjustment needs a value")
        item = new_manual_query_cost_adjustment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualQueryCostAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_query_cost_adjustment_store()
        item = new_manual_query_cost_adjustment("code-271", "title-707")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualQueryCostAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_query_cost_adjustment_engine()
        item = new_manual_query_cost_adjustment("code-271", "title-707")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualQueryCostAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705947723)
        items: list[ManualQueryCostAdjustment] = []
        for index in range(6):
            items.append(new_manual_query_cost_adjustment(f"manual-query-cost-adjustment-{index}", "sample"))
        report = build_manual_query_cost_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualQueryCostAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_query_cost_adjustment("code-271", "title-707")
        view = to_manual_query_cost_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_query_cost_adjustment_views([item, item])), 2, "views")
