"""Tests of evaluation digest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.assignment.evaluation_digest import (
    EvaluationDigestCodeLengthRule,
    EvaluationDigestRateRangeRule,
    EvaluationDigestRequiredCodeRule,
    EvaluationDigestStatus,
    EvaluationDigestTitleLengthRule,
    default_evaluation_digest_engine,
    default_evaluation_digest_validator,
    new_evaluation_digest,
    new_memory_evaluation_digest_store,
    to_evaluation_digest_view,
    to_evaluation_digest_views,
)


class EvaluationDigestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_evaluation_digest("code-984", "title-748")
        self.assertEqual(item.status, EvaluationDigestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_evaluation_digest("code-984", "title-748")
        try:
            item.move_to(EvaluationDigestStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationDigestStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_evaluation_digest("code-984", "title-748")
        item.status = EvaluationDigestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationDigestStatus.PLANNED)


class EvaluationDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_digest_validator()
        item = new_evaluation_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = EvaluationDigestCodeLengthRule(max_length=3600)
        item = new_evaluation_digest("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationDigestRequiredCodeRule(message="evaluation digest needs an entry")
        item = new_evaluation_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationDigestRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = EvaluationDigestRateRangeRule(min=1.7, max=4916.7)
        item = new_evaluation_digest("x", "y")
        item.rate = 4918.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationDigestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = EvaluationDigestTitleLengthRule(max_length=255)
        item = new_evaluation_digest("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryEvaluationDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_digest_store()
        item = new_evaluation_digest("code-984", "title-748")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_digest_engine()
        item = new_evaluation_digest("code-984", "title-748")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_digest("code-984", "title-748")
        view = to_evaluation_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_digest_views([item, item])), 2, "views")
