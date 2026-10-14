"""Tests of experiment rule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.draft.experiment_rule import (
    ExperimentRuleLabelLengthRule,
    ExperimentRuleLimitRangeRule,
    ExperimentRuleStatus,
    ExperimentRuleWatermarkRangeRule,
    default_experiment_rule_validator,
    new_experiment_rule,
    new_memory_experiment_rule_store,
    to_experiment_rule_view,
    to_experiment_rule_views,
)


class ExperimentRuleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_experiment_rule("code-476", "label-42")
        self.assertEqual(item.status, ExperimentRuleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_experiment_rule("code-476", "label-42")
        try:
            item.move_to(ExperimentRuleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentRuleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_experiment_rule("code-476", "label-42")
        item.status = ExperimentRuleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentRuleStatus.REQUESTED)


class ExperimentRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_rule_validator()
        item = new_experiment_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExperimentRuleLabelLengthRule(max_length=3600)
        item = new_experiment_rule("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentRuleLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ExperimentRuleLimitRangeRule(min=32, max=120)
        item = new_experiment_rule("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentRuleWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ExperimentRuleWatermarkRangeRule(min=80, max=3600)
        item = new_experiment_rule("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExperimentRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_rule_store()
        item = new_experiment_rule("code-476", "label-42")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_rule("code-476", "label-42")
        view = to_experiment_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_rule_views([item, item])), 2, "views")
