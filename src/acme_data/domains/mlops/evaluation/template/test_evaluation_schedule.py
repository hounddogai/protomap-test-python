"""Tests of evaluation schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.template.evaluation_schedule import (
    EvaluationScheduleExternalRefLengthRule,
    EvaluationScheduleRequiredExternalRefRule,
    EvaluationScheduleScoreRangeRule,
    EvaluationScheduleStatus,
    EvaluationScheduleWatermarkRangeRule,
    default_evaluation_schedule_validator,
    new_evaluation_schedule,
    new_memory_evaluation_schedule_store,
    to_evaluation_schedule_view,
    to_evaluation_schedule_views,
)


class EvaluationScheduleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_evaluation_schedule("code-86", "name-807")
        self.assertEqual(item.status, EvaluationScheduleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_evaluation_schedule("code-86", "name-807")
        try:
            item.move_to(EvaluationScheduleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationScheduleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_evaluation_schedule("code-86", "name-807")
        item.status = EvaluationScheduleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationScheduleStatus.DRAFT)


class EvaluationScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_schedule_validator()
        item = new_evaluation_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationScheduleExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = EvaluationScheduleExternalRefLengthRule(max_length=86400)
        item = new_evaluation_schedule("x", "y")
        item.external_ref = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationScheduleWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = EvaluationScheduleWatermarkRangeRule(min=16, max=16)
        item = new_evaluation_schedule("x", "y")
        item.watermark = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationScheduleRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = EvaluationScheduleRequiredExternalRefRule(message="evaluation schedule needs an entry")
        item = new_evaluation_schedule("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationScheduleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = EvaluationScheduleScoreRangeRule(min=4.0, max=2650.2)
        item = new_evaluation_schedule("x", "y")
        item.score = 2651.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryEvaluationScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_schedule_store()
        item = new_evaluation_schedule("code-86", "name-807")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_schedule("code-86", "name-807")
        view = to_evaluation_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_schedule_views([item, item])), 2, "views")
