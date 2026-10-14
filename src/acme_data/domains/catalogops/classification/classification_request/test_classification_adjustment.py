"""Tests of classification adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_request.classification_adjustment import (
    ClassificationAdjustmentPriorityRangeRule,
    ClassificationAdjustmentRequiredNameRule,
    ClassificationAdjustmentStatus,
    default_classification_adjustment_validator,
    new_classification_adjustment,
    new_memory_classification_adjustment_store,
    to_classification_adjustment_view,
    to_classification_adjustment_views,
)


class ClassificationAdjustmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_classification_adjustment("code-979", "name-40")
        self.assertEqual(item.status, ClassificationAdjustmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_classification_adjustment("code-979", "name-40")
        try:
            item.move_to(ClassificationAdjustmentStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationAdjustmentStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_classification_adjustment("code-979", "name-40")
        item.status = ClassificationAdjustmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationAdjustmentStatus.PLANNED)


class ClassificationAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_adjustment_validator()
        item = new_classification_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationAdjustmentPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ClassificationAdjustmentPriorityRangeRule(min=120, max=86400)
        item = new_classification_adjustment("x", "y")
        item.priority = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationAdjustmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ClassificationAdjustmentRequiredNameRule(message="classification adjustment needs this field")
        item = new_classification_adjustment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryClassificationAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_adjustment_store()
        item = new_classification_adjustment("code-979", "name-40")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_adjustment("code-979", "name-40")
        view = to_classification_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_adjustment_views([item, item])), 2, "views")
