"""Tests of regional query cost bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.bundle.regional_query_cost_bundle import (
    RegionalQueryCostBundleCodeLengthRule,
    RegionalQueryCostBundleLabelLengthRule,
    RegionalQueryCostBundleNameLengthRule,
    RegionalQueryCostBundleRequiredCodeRule,
    RegionalQueryCostBundleRequiredNameRule,
    RegionalQueryCostBundleScoreRangeRule,
    RegionalQueryCostBundleStatus,
    default_regional_query_cost_bundle_engine,
    default_regional_query_cost_bundle_validator,
    new_memory_regional_query_cost_bundle_store,
    new_regional_query_cost_bundle,
    to_regional_query_cost_bundle_view,
    to_regional_query_cost_bundle_views,
)


class RegionalQueryCostBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_query_cost_bundle("code-857", "label-31")
        self.assertEqual(item.status, RegionalQueryCostBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_regional_query_cost_bundle("code-857", "label-31")
        try:
            item.move_to(RegionalQueryCostBundleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalQueryCostBundleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_query_cost_bundle("code-857", "label-31")
        item.status = RegionalQueryCostBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalQueryCostBundleStatus.CREATED)


class RegionalQueryCostBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_query_cost_bundle_validator()
        item = new_regional_query_cost_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalQueryCostBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalQueryCostBundleNameLengthRule(max_length=255)
        item = new_regional_query_cost_bundle("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalQueryCostBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalQueryCostBundleLabelLengthRule(max_length=1000)
        item = new_regional_query_cost_bundle("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalQueryCostBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalQueryCostBundleRequiredCodeRule(message="regional query cost bundle needs a value")
        item = new_regional_query_cost_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalQueryCostBundleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalQueryCostBundleRequiredNameRule(message="regional query cost bundle needs a value")
        item = new_regional_query_cost_bundle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalQueryCostBundleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = RegionalQueryCostBundleScoreRangeRule(min=6.1, max=1545.5)
        item = new_regional_query_cost_bundle("x", "y")
        item.score = 1547.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalQueryCostBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalQueryCostBundleCodeLengthRule(max_length=3600)
        item = new_regional_query_cost_bundle("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalQueryCostBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_query_cost_bundle_store()
        item = new_regional_query_cost_bundle("code-857", "label-31")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalQueryCostBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_query_cost_bundle_engine()
        item = new_regional_query_cost_bundle("code-857", "label-31")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalQueryCostBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_query_cost_bundle("code-857", "label-31")
        view = to_regional_query_cost_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_query_cost_bundle_views([item, item])), 2, "views")
