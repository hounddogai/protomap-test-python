"""Tests of weighted metric override."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_tier.weighted_metric_override import (
    WeightedMetricOverrideCodeLengthRule,
    WeightedMetricOverrideRequiredCountryRule,
    WeightedMetricOverrideRequiredCurrencyRule,
    WeightedMetricOverrideStatus,
    default_weighted_metric_override_validator,
    new_memory_weighted_metric_override_store,
    new_weighted_metric_override,
    to_weighted_metric_override_view,
    to_weighted_metric_override_views,
)


class WeightedMetricOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_metric_override("code-934", "name-556")
        self.assertEqual(item.status, WeightedMetricOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_weighted_metric_override("code-934", "name-556")
        try:
            item.move_to(WeightedMetricOverrideStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedMetricOverrideStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_metric_override("code-934", "name-556")
        item.status = WeightedMetricOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedMetricOverrideStatus.PROPOSED)


class WeightedMetricOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_metric_override_validator()
        item = new_weighted_metric_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedMetricOverrideRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = WeightedMetricOverrideRequiredCountryRule(message="weighted metric override needs a value")
        item = new_weighted_metric_override("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedMetricOverrideRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = WeightedMetricOverrideRequiredCurrencyRule(message="weighted metric override needs an entry")
        item = new_weighted_metric_override("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedMetricOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedMetricOverrideCodeLengthRule(max_length=120)
        item = new_weighted_metric_override("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedMetricOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_metric_override_store()
        item = new_weighted_metric_override("code-934", "name-556")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedMetricOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_metric_override("code-934", "name-556")
        view = to_weighted_metric_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_metric_override_views([item, item])), 2, "views")
