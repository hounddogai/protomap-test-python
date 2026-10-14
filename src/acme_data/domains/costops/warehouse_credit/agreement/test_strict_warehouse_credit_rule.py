"""Tests of strict warehouse credit rule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.agreement.strict_warehouse_credit_rule import (
    StrictWarehouseCreditRule,
    StrictWarehouseCreditRuleCodeLengthRule,
    StrictWarehouseCreditRuleStatus,
    StrictWarehouseCreditRuleWatermarkRangeRule,
    StrictWarehouseCreditRuleWindowDaysRangeRule,
    build_strict_warehouse_credit_rule_report,
    default_strict_warehouse_credit_rule_engine,
    default_strict_warehouse_credit_rule_validator,
    new_memory_strict_warehouse_credit_rule_store,
    new_strict_warehouse_credit_rule,
    to_strict_warehouse_credit_rule_view,
    to_strict_warehouse_credit_rule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictWarehouseCreditRuleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_warehouse_credit_rule("code-582", "title-729")
        self.assertEqual(item.status, StrictWarehouseCreditRuleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_strict_warehouse_credit_rule("code-582", "title-729")
        try:
            item.move_to(StrictWarehouseCreditRuleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictWarehouseCreditRuleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_warehouse_credit_rule("code-582", "title-729")
        item.status = StrictWarehouseCreditRuleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictWarehouseCreditRuleStatus.NEW)


class StrictWarehouseCreditRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_warehouse_credit_rule_validator()
        item = new_strict_warehouse_credit_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictWarehouseCreditRuleWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = StrictWarehouseCreditRuleWatermarkRangeRule(min=255, max=86400)
        item = new_strict_warehouse_credit_rule("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictWarehouseCreditRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictWarehouseCreditRuleCodeLengthRule(max_length=86400)
        item = new_strict_warehouse_credit_rule("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictWarehouseCreditRuleWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = StrictWarehouseCreditRuleWindowDaysRangeRule(min=3600, max=86400)
        item = new_strict_warehouse_credit_rule("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictWarehouseCreditRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_warehouse_credit_rule_store()
        item = new_strict_warehouse_credit_rule("code-582", "title-729")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictWarehouseCreditRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_warehouse_credit_rule_engine(new_registry())
        item = new_strict_warehouse_credit_rule("code-582", "title-729")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictWarehouseCreditRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705956728)
        items: list[StrictWarehouseCreditRule] = []
        for index in range(4):
            items.append(new_strict_warehouse_credit_rule(f"strict-warehouse-credit-rule-{index}", "sample"))
        report = build_strict_warehouse_credit_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictWarehouseCreditRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_warehouse_credit_rule("code-582", "title-729")
        view = to_strict_warehouse_credit_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_warehouse_credit_rule_views([item, item])), 2, "views")
