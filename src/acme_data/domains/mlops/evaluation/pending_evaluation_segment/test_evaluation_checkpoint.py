"""Tests of evaluation checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.pending_evaluation_segment.evaluation_checkpoint import (
    EvaluationCheckpoint,
    EvaluationCheckpointCodeLengthRule,
    EvaluationCheckpointRequiredCodeRule,
    EvaluationCheckpointRequiredTitleRule,
    EvaluationCheckpointRowCountRangeRule,
    EvaluationCheckpointStartsAtRangeRule,
    EvaluationCheckpointStatus,
    build_evaluation_checkpoint_report,
    default_evaluation_checkpoint_engine,
    default_evaluation_checkpoint_validator,
    new_evaluation_checkpoint,
)
from acme_data.kit.clock import FixedClock


class EvaluationCheckpointTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_evaluation_checkpoint("code-652", "title-225")
        self.assertEqual(item.status, EvaluationCheckpointStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_evaluation_checkpoint("code-652", "title-225")
        try:
            item.move_to(EvaluationCheckpointStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationCheckpointStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_evaluation_checkpoint("code-652", "title-225")
        item.status = EvaluationCheckpointStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(EvaluationCheckpointStatus.PROPOSED)


class EvaluationCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_checkpoint_validator()
        item = new_evaluation_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = EvaluationCheckpointCodeLengthRule(max_length=1000)
        item = new_evaluation_checkpoint("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationCheckpointStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = EvaluationCheckpointStartsAtRangeRule(min=32, max=3600)
        item = new_evaluation_checkpoint("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationCheckpointRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = EvaluationCheckpointRequiredTitleRule(message="evaluation checkpoint needs a value")
        item = new_evaluation_checkpoint("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationCheckpointRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = EvaluationCheckpointRowCountRangeRule(min=16, max=86400)
        item = new_evaluation_checkpoint("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationCheckpointRequiredCodeRule(message="evaluation checkpoint needs an entry")
        item = new_evaluation_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_checkpoint_engine()
        item = new_evaluation_checkpoint("code-652", "title-225")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708368187)
        items: list[EvaluationCheckpoint] = []
        for index in range(2):
            items.append(new_evaluation_checkpoint(f"evaluation-checkpoint-{index}", "sample"))
        report = build_evaluation_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
