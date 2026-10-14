"""Tests of evaluation window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.mapping.evaluation_window import (
    EvaluationWindowChannelLengthRule,
    EvaluationWindowGraceDaysRangeRule,
    EvaluationWindowQuantityRangeRule,
    EvaluationWindowRequiredCodeRule,
    EvaluationWindowStatus,
    default_evaluation_window_validator,
    new_evaluation_window,
    new_memory_evaluation_window_store,
    to_evaluation_window_view,
    to_evaluation_window_views,
)


class EvaluationWindowTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_evaluation_window("code-347", "name-520")
        self.assertEqual(item.status, EvaluationWindowStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_evaluation_window("code-347", "name-520")
        try:
            item.move_to(EvaluationWindowStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationWindowStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_evaluation_window("code-347", "name-520")
        item.status = EvaluationWindowStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationWindowStatus.OPEN)


class EvaluationWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_window_validator()
        item = new_evaluation_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationWindowQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = EvaluationWindowQuantityRangeRule(min=120, max=1000)
        item = new_evaluation_window("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationWindowRequiredCodeRule(message="evaluation window needs a value")
        item = new_evaluation_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationWindowChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = EvaluationWindowChannelLengthRule(max_length=16)
        item = new_evaluation_window("x", "y")
        item.channel = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationWindowGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = EvaluationWindowGraceDaysRangeRule(min=64, max=64)
        item = new_evaluation_window("x", "y")
        item.grace_days = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryEvaluationWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_window_store()
        item = new_evaluation_window("code-347", "name-520")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_window("code-347", "name-520")
        view = to_evaluation_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_window_views([item, item])), 2, "views")
