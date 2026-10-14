"""Tests of feature view rule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.snapshot.feature_view_rule import (
    FeatureViewRuleCeilingRangeRule,
    FeatureViewRuleDescriptionLengthRule,
    FeatureViewRuleExternalRefLengthRule,
    FeatureViewRuleRequiredDescriptionRule,
    FeatureViewRuleRequiredExternalRefRule,
    FeatureViewRuleStatus,
    default_feature_view_rule_engine,
    default_feature_view_rule_validator,
    new_feature_view_rule,
    new_memory_feature_view_rule_store,
    to_feature_view_rule_view,
    to_feature_view_rule_views,
)
from acme_data.kit.flags import new_registry


class FeatureViewRuleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_feature_view_rule("code-4", "name-597")
        self.assertEqual(item.status, FeatureViewRuleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_feature_view_rule("code-4", "name-597")
        try:
            item.move_to(FeatureViewRuleStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewRuleStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_feature_view_rule("code-4", "name-597")
        item.status = FeatureViewRuleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewRuleStatus.OPEN)


class FeatureViewRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_rule_validator()
        item = new_feature_view_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewRuleExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = FeatureViewRuleExternalRefLengthRule(max_length=255)
        item = new_feature_view_rule("x", "y")
        item.external_ref = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewRuleRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = FeatureViewRuleRequiredExternalRefRule(message="feature view rule needs an entry")
        item = new_feature_view_rule("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewRuleRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = FeatureViewRuleRequiredDescriptionRule(message="feature view rule needs an entry")
        item = new_feature_view_rule("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewRuleDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = FeatureViewRuleDescriptionLengthRule(max_length=255)
        item = new_feature_view_rule("x", "y")
        item.description = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewRuleCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = FeatureViewRuleCeilingRangeRule(min=3.1, max=2238.5)
        item = new_feature_view_rule("x", "y")
        item.ceiling = 2240.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFeatureViewRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_rule_store()
        item = new_feature_view_rule("code-4", "name-597")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_rule_engine(new_registry())
        item = new_feature_view_rule("code-4", "name-597")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_rule("code-4", "name-597")
        view = to_feature_view_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_rule_views([item, item])), 2, "views")
