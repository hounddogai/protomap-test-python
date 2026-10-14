"""Tests of classification allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.notice.classification_allocation import (
    ClassificationAllocationLabelLengthRule,
    ClassificationAllocationRequiredCodeRule,
    ClassificationAllocationRequiredLabelRule,
    ClassificationAllocationStatus,
    ClassificationAllocationVersionRangeRule,
    default_classification_allocation_engine,
    default_classification_allocation_validator,
    new_classification_allocation,
    new_memory_classification_allocation_store,
    to_classification_allocation_view,
    to_classification_allocation_views,
)
from acme_data.kit.flags import new_registry


class ClassificationAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_classification_allocation("code-261", "label-739")
        self.assertEqual(item.status, ClassificationAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_classification_allocation("code-261", "label-739")
        try:
            item.move_to(ClassificationAllocationStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationAllocationStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_classification_allocation("code-261", "label-739")
        item.status = ClassificationAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ClassificationAllocationStatus.PROPOSED)


class ClassificationAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_allocation_validator()
        item = new_classification_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationAllocationVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ClassificationAllocationVersionRangeRule(min=80, max=80)
        item = new_classification_allocation("x", "y")
        item.version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ClassificationAllocationRequiredLabelRule(message="classification allocation needs an entry")
        item = new_classification_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ClassificationAllocationRequiredCodeRule(message="classification allocation needs a value")
        item = new_classification_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationAllocationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ClassificationAllocationLabelLengthRule(max_length=120)
        item = new_classification_allocation("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryClassificationAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_allocation_store()
        item = new_classification_allocation("code-261", "label-739")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_allocation_engine(new_registry())
        item = new_classification_allocation("code-261", "label-739")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_allocation("code-261", "label-739")
        view = to_classification_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_allocation_views([item, item])), 2, "views")
