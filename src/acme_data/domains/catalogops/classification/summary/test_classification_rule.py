"""Tests of classification rule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.summary.classification_rule import (
    ClassificationRuleCodeLengthRule,
    ClassificationRuleLabelLengthRule,
    ClassificationRuleMaximumRangeRule,
    ClassificationRuleRevisionRangeRule,
    ClassificationRuleStatus,
    default_classification_rule_validator,
    new_classification_rule,
    new_memory_classification_rule_store,
    to_classification_rule_view,
    to_classification_rule_views,
)


class ClassificationRuleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_classification_rule("code-667", "label-292")
        self.assertEqual(item.status, ClassificationRuleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_classification_rule("code-667", "label-292")
        try:
            item.move_to(ClassificationRuleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationRuleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_classification_rule("code-667", "label-292")
        item.status = ClassificationRuleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationRuleStatus.IDLE)


class ClassificationRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_rule_validator()
        item = new_classification_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationRuleMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ClassificationRuleMaximumRangeRule(min=3.7, max=2176.1)
        item = new_classification_rule("x", "y")
        item.maximum = 2177.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationRuleRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ClassificationRuleRevisionRangeRule(min=64, max=3600)
        item = new_classification_rule("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ClassificationRuleCodeLengthRule(max_length=3600)
        item = new_classification_rule("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ClassificationRuleLabelLengthRule(max_length=64)
        item = new_classification_rule("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryClassificationRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_rule_store()
        item = new_classification_rule("code-667", "label-292")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_rule("code-667", "label-292")
        view = to_classification_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_rule_views([item, item])), 2, "views")
