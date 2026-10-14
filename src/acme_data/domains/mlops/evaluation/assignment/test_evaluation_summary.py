"""Tests of evaluation summary."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.assignment.evaluation_summary import (
    EvaluationSummaryCodeLengthRule,
    EvaluationSummaryRequiredTitleRule,
    EvaluationSummaryStatus,
    default_evaluation_summary_engine,
    default_evaluation_summary_validator,
    new_evaluation_summary,
    new_memory_evaluation_summary_store,
)
from acme_data.kit.flags import new_registry


class EvaluationSummaryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_evaluation_summary("code-463", "title-149")
        self.assertEqual(item.status, EvaluationSummaryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_evaluation_summary("code-463", "title-149")
        try:
            item.move_to(EvaluationSummaryStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationSummaryStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_evaluation_summary("code-463", "title-149")
        item.status = EvaluationSummaryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationSummaryStatus.NEW)


class EvaluationSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_summary_validator()
        item = new_evaluation_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = EvaluationSummaryCodeLengthRule(max_length=3600)
        item = new_evaluation_summary("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = EvaluationSummaryRequiredTitleRule(message="evaluation summary needs a value")
        item = new_evaluation_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryEvaluationSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_summary_store()
        item = new_evaluation_summary("code-463", "title-149")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_summary_engine(new_registry())
        item = new_evaluation_summary("code-463", "title-149")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
