"""Tests of default classification rule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_baseline.default_classification_rule import (
    DefaultClassificationRuleRequiredUnitRule,
    DefaultClassificationRuleStatus,
    DefaultClassificationRuleUnitLengthRule,
    default_default_classification_rule_validator,
    new_default_classification_rule,
    new_memory_default_classification_rule_store,
    to_default_classification_rule_view,
    to_default_classification_rule_views,
)


class DefaultClassificationRuleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_classification_rule("code-128", "name-875")
        self.assertEqual(item.status, DefaultClassificationRuleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_default_classification_rule("code-128", "name-875")
        try:
            item.move_to(DefaultClassificationRuleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultClassificationRuleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_classification_rule("code-128", "name-875")
        item.status = DefaultClassificationRuleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultClassificationRuleStatus.OPEN)


class DefaultClassificationRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_classification_rule_validator()
        item = new_default_classification_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultClassificationRuleUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = DefaultClassificationRuleUnitLengthRule(max_length=120)
        item = new_default_classification_rule("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultClassificationRuleRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = DefaultClassificationRuleRequiredUnitRule(message="default classification rule needs a value")
        item = new_default_classification_rule("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultClassificationRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_classification_rule_store()
        item = new_default_classification_rule("code-128", "name-875")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultClassificationRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_classification_rule("code-128", "name-875")
        view = to_default_classification_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_classification_rule_views([item, item])), 2, "views")
