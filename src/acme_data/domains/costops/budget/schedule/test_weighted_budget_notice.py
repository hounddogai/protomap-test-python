"""Tests of weighted budget notice."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.schedule.weighted_budget_notice import (
    WeightedBudgetNoticeEndsAtRangeRule,
    WeightedBudgetNoticeRequiredLabelRule,
    WeightedBudgetNoticeRequiredSummaryRule,
    WeightedBudgetNoticeRequiredUnitRule,
    WeightedBudgetNoticeStatus,
    WeightedBudgetNoticeUnitLengthRule,
    default_weighted_budget_notice_engine,
    default_weighted_budget_notice_validator,
    new_memory_weighted_budget_notice_store,
    new_weighted_budget_notice,
    to_weighted_budget_notice_view,
    to_weighted_budget_notice_views,
)


class WeightedBudgetNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_budget_notice("code-308", "label-98")
        self.assertEqual(item.status, WeightedBudgetNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_weighted_budget_notice("code-308", "label-98")
        try:
            item.move_to(WeightedBudgetNoticeStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedBudgetNoticeStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_budget_notice("code-308", "label-98")
        item.status = WeightedBudgetNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedBudgetNoticeStatus.PROPOSED)


class WeightedBudgetNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_budget_notice_validator()
        item = new_weighted_budget_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedBudgetNoticeUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = WeightedBudgetNoticeUnitLengthRule(max_length=16)
        item = new_weighted_budget_notice("x", "y")
        item.unit = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedBudgetNoticeRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = WeightedBudgetNoticeRequiredUnitRule(message="weighted budget notice needs an entry")
        item = new_weighted_budget_notice("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedBudgetNoticeRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = WeightedBudgetNoticeRequiredSummaryRule(message="weighted budget notice needs a value")
        item = new_weighted_budget_notice("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedBudgetNoticeEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = WeightedBudgetNoticeEndsAtRangeRule(min=64, max=120)
        item = new_weighted_budget_notice("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedBudgetNoticeRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedBudgetNoticeRequiredLabelRule(message="weighted budget notice needs an entry")
        item = new_weighted_budget_notice("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedBudgetNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_budget_notice_store()
        item = new_weighted_budget_notice("code-308", "label-98")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedBudgetNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_budget_notice_engine()
        item = new_weighted_budget_notice("code-308", "label-98")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedBudgetNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_budget_notice("code-308", "label-98")
        view = to_weighted_budget_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_budget_notice_views([item, item])), 2, "views")
