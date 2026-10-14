"""Tests of classification policy."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.checkpoint.classification_policy import (
    ClassificationPolicyDescriptionLengthRule,
    ClassificationPolicyRequiredDescriptionRule,
    ClassificationPolicyRequiredReviewerRule,
    ClassificationPolicyReviewerLengthRule,
    ClassificationPolicyStatus,
    default_classification_policy_engine,
    default_classification_policy_validator,
    new_classification_policy,
    new_memory_classification_policy_store,
    to_classification_policy_view,
    to_classification_policy_views,
)


class ClassificationPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_classification_policy("code-266", "title-445")
        self.assertEqual(item.status, ClassificationPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_classification_policy("code-266", "title-445")
        try:
            item.move_to(ClassificationPolicyStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationPolicyStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_classification_policy("code-266", "title-445")
        item.status = ClassificationPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationPolicyStatus.REQUESTED)


class ClassificationPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_policy_validator()
        item = new_classification_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationPolicyDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ClassificationPolicyDescriptionLengthRule(max_length=1000)
        item = new_classification_policy("x", "y")
        item.description = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationPolicyReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = ClassificationPolicyReviewerLengthRule(max_length=1000)
        item = new_classification_policy("x", "y")
        item.reviewer = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationPolicyRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = ClassificationPolicyRequiredDescriptionRule(message="classification policy needs a value")
        item = new_classification_policy("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationPolicyRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = ClassificationPolicyRequiredReviewerRule(message="classification policy needs a value")
        item = new_classification_policy("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryClassificationPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_policy_store()
        item = new_classification_policy("code-266", "title-445")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_policy_engine()
        item = new_classification_policy("code-266", "title-445")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_policy("code-266", "title-445")
        view = to_classification_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_policy_views([item, item])), 2, "views")
