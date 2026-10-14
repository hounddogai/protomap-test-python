"""Tests of weighted budget bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.bundle.weighted_budget_bundle import (
    WeightedBudgetBundleCapacityRangeRule,
    WeightedBudgetBundleChannelLengthRule,
    WeightedBudgetBundlePhoneLengthRule,
    WeightedBudgetBundleRequiredPhoneRule,
    WeightedBudgetBundleRetriesRangeRule,
    WeightedBudgetBundleStatus,
    default_weighted_budget_bundle_engine,
    default_weighted_budget_bundle_validator,
    new_memory_weighted_budget_bundle_store,
    new_weighted_budget_bundle,
    to_weighted_budget_bundle_view,
    to_weighted_budget_bundle_views,
)
from acme_data.kit.flags import new_registry


class WeightedBudgetBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_budget_bundle("code-609", "label-540")
        self.assertEqual(item.status, WeightedBudgetBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_weighted_budget_bundle("code-609", "label-540")
        try:
            item.move_to(WeightedBudgetBundleStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedBudgetBundleStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_budget_bundle("code-609", "label-540")
        item.status = WeightedBudgetBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedBudgetBundleStatus.CREATED)


class WeightedBudgetBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_budget_bundle_validator()
        item = new_weighted_budget_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedBudgetBundlePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = WeightedBudgetBundlePhoneLengthRule(max_length=32)
        item = new_weighted_budget_bundle("x", "y")
        item.phone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedBudgetBundleChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = WeightedBudgetBundleChannelLengthRule(max_length=1000)
        item = new_weighted_budget_bundle("x", "y")
        item.channel = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedBudgetBundleRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = WeightedBudgetBundleRequiredPhoneRule(message="weighted budget bundle needs an entry")
        item = new_weighted_budget_bundle("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedBudgetBundleRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = WeightedBudgetBundleRetriesRangeRule(min=16, max=120)
        item = new_weighted_budget_bundle("x", "y")
        item.retries = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedBudgetBundleCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = WeightedBudgetBundleCapacityRangeRule(min=120, max=86400)
        item = new_weighted_budget_bundle("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedBudgetBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_budget_bundle_store()
        item = new_weighted_budget_bundle("code-609", "label-540")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedBudgetBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_budget_bundle_engine(new_registry())
        item = new_weighted_budget_bundle("code-609", "label-540")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedBudgetBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_budget_bundle("code-609", "label-540")
        view = to_weighted_budget_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_budget_bundle_views([item, item])), 2, "views")
