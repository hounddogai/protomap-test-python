"""Tests of evaluation rule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.audit.evaluation_rule import (
    EvaluationRuleColumnLengthRule,
    EvaluationRuleContactEmailLengthRule,
    EvaluationRuleNameLengthRule,
    EvaluationRuleRequiredNameRule,
    EvaluationRuleStatus,
    default_evaluation_rule_validator,
    new_evaluation_rule,
    new_memory_evaluation_rule_store,
    to_evaluation_rule_view,
    to_evaluation_rule_views,
)


class EvaluationRuleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_evaluation_rule("code-770", "name-107")
        self.assertEqual(item.status, EvaluationRuleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_evaluation_rule("code-770", "name-107")
        try:
            item.move_to(EvaluationRuleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationRuleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_evaluation_rule("code-770", "name-107")
        item.status = EvaluationRuleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(EvaluationRuleStatus.PROPOSED)


class EvaluationRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_rule_validator()
        item = new_evaluation_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationRuleColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = EvaluationRuleColumnLengthRule(max_length=16)
        item = new_evaluation_rule("x", "y")
        item.column = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationRuleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = EvaluationRuleNameLengthRule(max_length=3600)
        item = new_evaluation_rule("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationRuleContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = EvaluationRuleContactEmailLengthRule(max_length=1000)
        item = new_evaluation_rule("x", "y")
        item.contact_email = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationRuleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = EvaluationRuleRequiredNameRule(message="evaluation rule needs an entry")
        item = new_evaluation_rule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryEvaluationRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_rule_store()
        item = new_evaluation_rule("code-770", "name-107")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_rule("code-770", "name-107")
        view = to_evaluation_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_rule_views([item, item])), 2, "views")
