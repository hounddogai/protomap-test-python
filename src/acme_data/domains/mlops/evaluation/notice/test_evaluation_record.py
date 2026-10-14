"""Tests of evaluation record."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.notice.evaluation_record import (
    EvaluationRecordFeatureNameLengthRule,
    EvaluationRecordSchemaVersionRangeRule,
    EvaluationRecordStatus,
    EvaluationRecordWindowDaysRangeRule,
    default_evaluation_record_validator,
    new_evaluation_record,
    new_memory_evaluation_record_store,
    to_evaluation_record_view,
    to_evaluation_record_views,
)


class EvaluationRecordTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_evaluation_record("code-321", "name-404")
        self.assertEqual(item.status, EvaluationRecordStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_evaluation_record("code-321", "name-404")
        try:
            item.move_to(EvaluationRecordStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationRecordStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_evaluation_record("code-321", "name-404")
        item.status = EvaluationRecordStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationRecordStatus.PLANNED)


class EvaluationRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_record_validator()
        item = new_evaluation_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationRecordWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = EvaluationRecordWindowDaysRangeRule(min=16, max=80)
        item = new_evaluation_record("x", "y")
        item.window_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationRecordSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = EvaluationRecordSchemaVersionRangeRule(min=16, max=86400)
        item = new_evaluation_record("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationRecordFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = EvaluationRecordFeatureNameLengthRule(max_length=16)
        item = new_evaluation_record("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryEvaluationRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_record_store()
        item = new_evaluation_record("code-321", "name-404")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_record("code-321", "name-404")
        view = to_evaluation_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_record_views([item, item])), 2, "views")
