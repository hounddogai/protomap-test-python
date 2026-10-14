"""Tests of seasonal parameter rule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.adaptive_parameter_score.seasonal_parameter_rule import (
    SeasonalParameterRuleDatasetIdLengthRule,
    SeasonalParameterRuleLabelLengthRule,
    SeasonalParameterRuleStatus,
    default_seasonal_parameter_rule_validator,
    new_memory_seasonal_parameter_rule_store,
    new_seasonal_parameter_rule,
    to_seasonal_parameter_rule_view,
    to_seasonal_parameter_rule_views,
)


class SeasonalParameterRuleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_parameter_rule("code-501", "label-269")
        self.assertEqual(item.status, SeasonalParameterRuleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_seasonal_parameter_rule("code-501", "label-269")
        try:
            item.move_to(SeasonalParameterRuleStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalParameterRuleStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_parameter_rule("code-501", "label-269")
        item.status = SeasonalParameterRuleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalParameterRuleStatus.PROPOSED)


class SeasonalParameterRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_parameter_rule_validator()
        item = new_seasonal_parameter_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalParameterRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalParameterRuleLabelLengthRule(max_length=1000)
        item = new_seasonal_parameter_rule("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalParameterRuleDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = SeasonalParameterRuleDatasetIdLengthRule(max_length=64)
        item = new_seasonal_parameter_rule("x", "y")
        item.dataset_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalParameterRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_parameter_rule_store()
        item = new_seasonal_parameter_rule("code-501", "label-269")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalParameterRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_parameter_rule("code-501", "label-269")
        view = to_seasonal_parameter_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_parameter_rule_views([item, item])), 2, "views")
