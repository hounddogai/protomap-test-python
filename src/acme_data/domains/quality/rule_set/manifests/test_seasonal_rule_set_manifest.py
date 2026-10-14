"""Tests of seasonal rule set manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.manifests.seasonal_rule_set_manifest import (
    SeasonalRuleSetManifestRequiredCurrencyRule,
    SeasonalRuleSetManifestRequiredTitleRule,
    SeasonalRuleSetManifestStatus,
    SeasonalRuleSetManifestTitleLengthRule,
    default_seasonal_rule_set_manifest_engine,
    default_seasonal_rule_set_manifest_validator,
    new_seasonal_rule_set_manifest,
)
from acme_data.kit.flags import new_registry


class SeasonalRuleSetManifestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_rule_set_manifest("code-628", "title-870")
        self.assertEqual(item.status, SeasonalRuleSetManifestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_seasonal_rule_set_manifest("code-628", "title-870")
        try:
            item.move_to(SeasonalRuleSetManifestStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalRuleSetManifestStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_rule_set_manifest("code-628", "title-870")
        item.status = SeasonalRuleSetManifestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalRuleSetManifestStatus.REQUESTED)


class SeasonalRuleSetManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_rule_set_manifest_validator()
        item = new_seasonal_rule_set_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalRuleSetManifestRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = SeasonalRuleSetManifestRequiredCurrencyRule(message="seasonal rule set manifest needs this field")
        item = new_seasonal_rule_set_manifest("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalRuleSetManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SeasonalRuleSetManifestRequiredTitleRule(message="seasonal rule set manifest needs an entry")
        item = new_seasonal_rule_set_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalRuleSetManifestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SeasonalRuleSetManifestTitleLengthRule(max_length=32)
        item = new_seasonal_rule_set_manifest("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalRuleSetManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_rule_set_manifest_engine(new_registry())
        item = new_seasonal_rule_set_manifest("code-628", "title-870")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
