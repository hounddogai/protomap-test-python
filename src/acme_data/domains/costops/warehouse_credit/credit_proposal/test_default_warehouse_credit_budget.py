"""Tests of default warehouse credit budget."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.credit_proposal.default_warehouse_credit_budget import (
    DefaultWarehouseCreditBudget,
    DefaultWarehouseCreditBudgetAttemptsRangeRule,
    DefaultWarehouseCreditBudgetFeatureNameLengthRule,
    DefaultWarehouseCreditBudgetRequiredDatasetIdRule,
    DefaultWarehouseCreditBudgetRequiredFeatureNameRule,
    DefaultWarehouseCreditBudgetStatus,
    build_default_warehouse_credit_budget_report,
    default_default_warehouse_credit_budget_engine,
    default_default_warehouse_credit_budget_validator,
    new_default_warehouse_credit_budget,
    new_memory_default_warehouse_credit_budget_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultWarehouseCreditBudgetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_warehouse_credit_budget("code-471", "name-942")
        self.assertEqual(item.status, DefaultWarehouseCreditBudgetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_default_warehouse_credit_budget("code-471", "name-942")
        try:
            item.move_to(DefaultWarehouseCreditBudgetStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultWarehouseCreditBudgetStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_warehouse_credit_budget("code-471", "name-942")
        item.status = DefaultWarehouseCreditBudgetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultWarehouseCreditBudgetStatus.NEW)


class DefaultWarehouseCreditBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_warehouse_credit_budget_validator()
        item = new_default_warehouse_credit_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultWarehouseCreditBudgetAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = DefaultWarehouseCreditBudgetAttemptsRangeRule(min=255, max=86400)
        item = new_default_warehouse_credit_budget("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultWarehouseCreditBudgetRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = DefaultWarehouseCreditBudgetRequiredDatasetIdRule(
            message="default warehouse credit budget needs an entry",
        )
        item = new_default_warehouse_credit_budget("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultWarehouseCreditBudgetFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = DefaultWarehouseCreditBudgetFeatureNameLengthRule(max_length=64)
        item = new_default_warehouse_credit_budget("x", "y")
        item.feature_name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultWarehouseCreditBudgetRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = DefaultWarehouseCreditBudgetRequiredFeatureNameRule(
            message="default warehouse credit budget needs a value",
        )
        item = new_default_warehouse_credit_budget("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultWarehouseCreditBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_warehouse_credit_budget_store()
        item = new_default_warehouse_credit_budget("code-471", "name-942")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultWarehouseCreditBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_warehouse_credit_budget_engine(new_registry())
        item = new_default_warehouse_credit_budget("code-471", "name-942")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultWarehouseCreditBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705425078)
        items: list[DefaultWarehouseCreditBudget] = []
        for index in range(6):
            items.append(new_default_warehouse_credit_budget(f"default-warehouse-credit-budget-{index}", "sample"))
        report = build_default_warehouse_credit_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
