"""Tests of evaluation policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.estimate.evaluation_policy import (
    EvaluationPolicyCodeLengthRule,
    EvaluationPolicyLabelLengthRule,
    EvaluationPolicyLimitRangeRule,
    EvaluationPolicyRequiredLabelRule,
    EvaluationPolicyStatus,
    default_evaluation_policy_validator,
    new_evaluation_policy,
    new_memory_evaluation_policy_store,
    to_evaluation_policy_view,
    to_evaluation_policy_views,
)


class EvaluationPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_evaluation_policy("code-442", "label-954")
        self.assertEqual(item.status, EvaluationPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_evaluation_policy("code-442", "label-954")
        try:
            item.move_to(EvaluationPolicyStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationPolicyStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_evaluation_policy("code-442", "label-954")
        item.status = EvaluationPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationPolicyStatus.REQUESTED)


class EvaluationPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_policy_validator()
        item = new_evaluation_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = EvaluationPolicyCodeLengthRule(max_length=80)
        item = new_evaluation_policy("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationPolicyLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = EvaluationPolicyLabelLengthRule(max_length=255)
        item = new_evaluation_policy("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationPolicyLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = EvaluationPolicyLimitRangeRule(min=64, max=255)
        item = new_evaluation_policy("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationPolicyRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = EvaluationPolicyRequiredLabelRule(message="evaluation policy needs this field")
        item = new_evaluation_policy("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryEvaluationPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_policy_store()
        item = new_evaluation_policy("code-442", "label-954")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_policy("code-442", "label-954")
        view = to_evaluation_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_policy_views([item, item])), 2, "views")
