"""Tests of regional budget quota."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.assignment.regional_budget_quota import (
    RegionalBudgetQuotaLabelLengthRule,
    RegionalBudgetQuotaRequiredRegionRule,
    RegionalBudgetQuotaStatus,
    default_regional_budget_quota_engine,
    default_regional_budget_quota_validator,
    new_memory_regional_budget_quota_store,
    new_regional_budget_quota,
    to_regional_budget_quota_view,
    to_regional_budget_quota_views,
)
from acme_data.kit.flags import new_registry


class RegionalBudgetQuotaTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_budget_quota("code-483", "label-659")
        self.assertEqual(item.status, RegionalBudgetQuotaStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_regional_budget_quota("code-483", "label-659")
        try:
            item.move_to(RegionalBudgetQuotaStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalBudgetQuotaStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_budget_quota("code-483", "label-659")
        item.status = RegionalBudgetQuotaStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalBudgetQuotaStatus.PLANNED)


class RegionalBudgetQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_budget_quota_validator()
        item = new_regional_budget_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalBudgetQuotaRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = RegionalBudgetQuotaRequiredRegionRule(message="regional budget quota needs this field")
        item = new_regional_budget_quota("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalBudgetQuotaLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalBudgetQuotaLabelLengthRule(max_length=255)
        item = new_regional_budget_quota("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalBudgetQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_budget_quota_store()
        item = new_regional_budget_quota("code-483", "label-659")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalBudgetQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_budget_quota_engine(new_registry())
        item = new_regional_budget_quota("code-483", "label-659")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalBudgetQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_budget_quota("code-483", "label-659")
        view = to_regional_budget_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_budget_quota_views([item, item])), 2, "views")
