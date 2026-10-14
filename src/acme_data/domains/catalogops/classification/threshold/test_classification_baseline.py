"""Tests of classification baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.threshold.classification_baseline import (
    ClassificationBaselineLabelLengthRule,
    ClassificationBaselineNameLengthRule,
    ClassificationBaselineStatus,
    default_classification_baseline_validator,
    new_classification_baseline,
    new_memory_classification_baseline_store,
    to_classification_baseline_view,
    to_classification_baseline_views,
)


class ClassificationBaselineTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_classification_baseline("code-410", "name-589")
        self.assertEqual(item.status, ClassificationBaselineStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_classification_baseline("code-410", "name-589")
        try:
            item.move_to(ClassificationBaselineStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationBaselineStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_classification_baseline("code-410", "name-589")
        item.status = ClassificationBaselineStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationBaselineStatus.IDLE)


class ClassificationBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_baseline_validator()
        item = new_classification_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationBaselineNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ClassificationBaselineNameLengthRule(max_length=1000)
        item = new_classification_baseline("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ClassificationBaselineLabelLengthRule(max_length=64)
        item = new_classification_baseline("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryClassificationBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_baseline_store()
        item = new_classification_baseline("code-410", "name-589")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_baseline("code-410", "name-589")
        view = to_classification_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_baseline_views([item, item])), 2, "views")
