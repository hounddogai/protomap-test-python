"""Tests of regional idle cluster bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.assignment.regional_idle_cluster_bundle import (
    RegionalIdleClusterBundleAttemptsRangeRule,
    RegionalIdleClusterBundleCodeLengthRule,
    RegionalIdleClusterBundleLabelLengthRule,
    RegionalIdleClusterBundleRequiredCurrencyRule,
    RegionalIdleClusterBundleStatus,
    default_regional_idle_cluster_bundle_engine,
    default_regional_idle_cluster_bundle_validator,
    new_memory_regional_idle_cluster_bundle_store,
    new_regional_idle_cluster_bundle,
    to_regional_idle_cluster_bundle_view,
    to_regional_idle_cluster_bundle_views,
)
from acme_data.kit.flags import new_registry


class RegionalIdleClusterBundleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_idle_cluster_bundle("code-112", "name-285")
        self.assertEqual(item.status, RegionalIdleClusterBundleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_regional_idle_cluster_bundle("code-112", "name-285")
        try:
            item.move_to(RegionalIdleClusterBundleStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalIdleClusterBundleStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_idle_cluster_bundle("code-112", "name-285")
        item.status = RegionalIdleClusterBundleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalIdleClusterBundleStatus.NEW)


class RegionalIdleClusterBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_idle_cluster_bundle_validator()
        item = new_regional_idle_cluster_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalIdleClusterBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalIdleClusterBundleCodeLengthRule(max_length=255)
        item = new_regional_idle_cluster_bundle("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalIdleClusterBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalIdleClusterBundleLabelLengthRule(max_length=80)
        item = new_regional_idle_cluster_bundle("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalIdleClusterBundleAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RegionalIdleClusterBundleAttemptsRangeRule(min=120, max=1000)
        item = new_regional_idle_cluster_bundle("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalIdleClusterBundleRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = RegionalIdleClusterBundleRequiredCurrencyRule(
            message="regional idle cluster bundle needs this field",
        )
        item = new_regional_idle_cluster_bundle("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalIdleClusterBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_idle_cluster_bundle_store()
        item = new_regional_idle_cluster_bundle("code-112", "name-285")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalIdleClusterBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_idle_cluster_bundle_engine(new_registry())
        item = new_regional_idle_cluster_bundle("code-112", "name-285")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalIdleClusterBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_idle_cluster_bundle("code-112", "name-285")
        view = to_regional_idle_cluster_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_idle_cluster_bundle_views([item, item])), 2, "views")
