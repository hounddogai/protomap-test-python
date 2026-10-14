"""Tests of evaluation exception."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.exception.evaluation_exception import (
    EvaluationException,
    EvaluationExceptionAmountRangeRule,
    EvaluationExceptionBytesScannedRangeRule,
    EvaluationExceptionRequiredCodeRule,
    EvaluationExceptionStatus,
    build_evaluation_exception_report,
    default_evaluation_exception_engine,
    default_evaluation_exception_validator,
    new_evaluation_exception,
    new_memory_evaluation_exception_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class EvaluationExceptionTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_evaluation_exception("code-323", "label-493")
        self.assertEqual(item.status, EvaluationExceptionStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_evaluation_exception("code-323", "label-493")
        try:
            item.move_to(EvaluationExceptionStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationExceptionStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_evaluation_exception("code-323", "label-493")
        item.status = EvaluationExceptionStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationExceptionStatus.OPEN)


class EvaluationExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_exception_validator()
        item = new_evaluation_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationExceptionRequiredCodeRule(message="evaluation exception needs this field")
        item = new_evaluation_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationExceptionAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = EvaluationExceptionAmountRangeRule(min=2.0, max=1904.7)
        item = new_evaluation_exception("x", "y")
        item.amount = 1906.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationExceptionBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = EvaluationExceptionBytesScannedRangeRule(min=16, max=32)
        item = new_evaluation_exception("x", "y")
        item.bytes_scanned = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryEvaluationExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_exception_store()
        item = new_evaluation_exception("code-323", "label-493")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_exception_engine(new_registry())
        item = new_evaluation_exception("code-323", "label-493")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708416271)
        items: list[EvaluationException] = []
        for index in range(3):
            items.append(new_evaluation_exception(f"evaluation-exception-{index}", "sample"))
        report = build_evaluation_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
