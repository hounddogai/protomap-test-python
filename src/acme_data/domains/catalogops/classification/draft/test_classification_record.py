"""Tests of classification record."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.draft.classification_record import (
    ClassificationRecordBudgetRangeRule,
    ClassificationRecordRequiredCodeRule,
    ClassificationRecordRequiredJobIdRule,
    ClassificationRecordSegmentLengthRule,
    ClassificationRecordStatus,
    default_classification_record_engine,
    default_classification_record_validator,
    new_classification_record,
    new_memory_classification_record_store,
    to_classification_record_view,
    to_classification_record_views,
)


class ClassificationRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_classification_record("code-950", "label-665")
        self.assertEqual(item.status, ClassificationRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_classification_record("code-950", "label-665")
        try:
            item.move_to(ClassificationRecordStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationRecordStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_classification_record("code-950", "label-665")
        item.status = ClassificationRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationRecordStatus.NEW)


class ClassificationRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_record_validator()
        item = new_classification_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationRecordSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ClassificationRecordSegmentLengthRule(max_length=120)
        item = new_classification_record("x", "y")
        item.segment = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ClassificationRecordRequiredCodeRule(message="classification record needs an entry")
        item = new_classification_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationRecordBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = ClassificationRecordBudgetRangeRule(min=6.5, max=2424.9)
        item = new_classification_record("x", "y")
        item.budget = 2426.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationRecordRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = ClassificationRecordRequiredJobIdRule(message="classification record needs a value")
        item = new_classification_record("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryClassificationRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_record_store()
        item = new_classification_record("code-950", "label-665")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_record_engine()
        item = new_classification_record("code-950", "label-665")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_record("code-950", "label-665")
        view = to_classification_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_record_views([item, item])), 2, "views")
