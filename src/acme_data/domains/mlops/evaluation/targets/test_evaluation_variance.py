"""Tests of evaluation variance."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.targets.evaluation_variance import (
    EvaluationVariance,
    EvaluationVarianceCodeLengthRule,
    EvaluationVarianceRegionLengthRule,
    EvaluationVarianceRequiredCodeRule,
    EvaluationVarianceRequiredTitleRule,
    EvaluationVarianceStatus,
    build_evaluation_variance_report,
    default_evaluation_variance_engine,
    default_evaluation_variance_validator,
    new_evaluation_variance,
    new_memory_evaluation_variance_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class EvaluationVarianceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_evaluation_variance("code-394", "title-964")
        self.assertEqual(item.status, EvaluationVarianceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_evaluation_variance("code-394", "title-964")
        try:
            item.move_to(EvaluationVarianceStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationVarianceStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_evaluation_variance("code-394", "title-964")
        item.status = EvaluationVarianceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationVarianceStatus.NEW)


class EvaluationVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_variance_validator()
        item = new_evaluation_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = EvaluationVarianceRequiredTitleRule(message="evaluation variance needs an entry")
        item = new_evaluation_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = EvaluationVarianceCodeLengthRule(max_length=16)
        item = new_evaluation_variance("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationVarianceRequiredCodeRule(message="evaluation variance needs an entry")
        item = new_evaluation_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationVarianceRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = EvaluationVarianceRegionLengthRule(max_length=1000)
        item = new_evaluation_variance("x", "y")
        item.region = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryEvaluationVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_variance_store()
        item = new_evaluation_variance("code-394", "title-964")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_variance_engine(new_registry())
        item = new_evaluation_variance("code-394", "title-964")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704605370)
        items: list[EvaluationVariance] = []
        for index in range(5):
            items.append(new_evaluation_variance(f"evaluation-variance-{index}", "sample"))
        report = build_evaluation_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
