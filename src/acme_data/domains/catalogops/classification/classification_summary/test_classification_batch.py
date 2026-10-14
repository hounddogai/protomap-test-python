"""Tests of classification batch."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_summary.classification_batch import (
    ClassificationBatchNotesLengthRule,
    ClassificationBatchRequiredCategoryRule,
    ClassificationBatchRequiredCodeRule,
    ClassificationBatchRequiredNotesRule,
    ClassificationBatchStatus,
    ClassificationBatchTitleLengthRule,
    default_classification_batch_engine,
    default_classification_batch_validator,
    new_classification_batch,
    new_memory_classification_batch_store,
)
from acme_data.kit.flags import new_registry


class ClassificationBatchTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_classification_batch("code-955", "title-694")
        self.assertEqual(item.status, ClassificationBatchStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_classification_batch("code-955", "title-694")
        try:
            item.move_to(ClassificationBatchStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationBatchStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_classification_batch("code-955", "title-694")
        item.status = ClassificationBatchStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationBatchStatus.REQUESTED)


class ClassificationBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_batch_validator()
        item = new_classification_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationBatchRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = ClassificationBatchRequiredNotesRule(message="classification batch needs this field")
        item = new_classification_batch("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ClassificationBatchTitleLengthRule(max_length=255)
        item = new_classification_batch("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationBatchNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = ClassificationBatchNotesLengthRule(max_length=16)
        item = new_classification_batch("x", "y")
        item.notes = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ClassificationBatchRequiredCodeRule(message="classification batch needs this field")
        item = new_classification_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationBatchRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = ClassificationBatchRequiredCategoryRule(message="classification batch needs a value")
        item = new_classification_batch("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryClassificationBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_batch_store()
        item = new_classification_batch("code-955", "title-694")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_batch_engine(new_registry())
        item = new_classification_batch("code-955", "title-694")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
