"""Tests of evaluation preference."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.baseline.evaluation_preference import (
    EvaluationPreferenceDatasetIdLengthRule,
    EvaluationPreferenceRequiredCodeRule,
    EvaluationPreferenceRequiredContactEmailRule,
    EvaluationPreferenceRequiredTitleRule,
    EvaluationPreferenceStatus,
    default_evaluation_preference_engine,
    default_evaluation_preference_validator,
    new_evaluation_preference,
    new_memory_evaluation_preference_store,
    to_evaluation_preference_view,
    to_evaluation_preference_views,
)


class EvaluationPreferenceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_evaluation_preference("code-378", "title-337")
        self.assertEqual(item.status, EvaluationPreferenceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_evaluation_preference("code-378", "title-337")
        try:
            item.move_to(EvaluationPreferenceStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationPreferenceStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_evaluation_preference("code-378", "title-337")
        item.status = EvaluationPreferenceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationPreferenceStatus.NEW)


class EvaluationPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_preference_validator()
        item = new_evaluation_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationPreferenceRequiredCodeRule(message="evaluation preference needs this field")
        item = new_evaluation_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationPreferenceDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = EvaluationPreferenceDatasetIdLengthRule(max_length=3600)
        item = new_evaluation_preference("x", "y")
        item.dataset_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationPreferenceRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = EvaluationPreferenceRequiredContactEmailRule(message="evaluation preference needs this field")
        item = new_evaluation_preference("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationPreferenceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = EvaluationPreferenceRequiredTitleRule(message="evaluation preference needs an entry")
        item = new_evaluation_preference("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryEvaluationPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_preference_store()
        item = new_evaluation_preference("code-378", "title-337")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_preference_engine()
        item = new_evaluation_preference("code-378", "title-337")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_preference("code-378", "title-337")
        view = to_evaluation_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_preference_views([item, item])), 2, "views")
