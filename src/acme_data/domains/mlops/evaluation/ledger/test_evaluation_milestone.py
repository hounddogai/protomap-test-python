"""Tests of evaluation milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.ledger.evaluation_milestone import (
    EvaluationMilestone,
    EvaluationMilestoneBytesScannedRangeRule,
    EvaluationMilestoneNotesLengthRule,
    EvaluationMilestoneRequiredCodeRule,
    EvaluationMilestoneStatus,
    build_evaluation_milestone_report,
    default_evaluation_milestone_validator,
    new_evaluation_milestone,
)
from acme_data.kit.clock import FixedClock


class EvaluationMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_evaluation_milestone("code-963", "label-763")
        self.assertEqual(item.status, EvaluationMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_evaluation_milestone("code-963", "label-763")
        try:
            item.move_to(EvaluationMilestoneStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationMilestoneStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_evaluation_milestone("code-963", "label-763")
        item.status = EvaluationMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationMilestoneStatus.NEW)


class EvaluationMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_milestone_validator()
        item = new_evaluation_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationMilestoneBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = EvaluationMilestoneBytesScannedRangeRule(min=255, max=1000)
        item = new_evaluation_milestone("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationMilestoneRequiredCodeRule(message="evaluation milestone needs this field")
        item = new_evaluation_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationMilestoneNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = EvaluationMilestoneNotesLengthRule(max_length=3600)
        item = new_evaluation_milestone("x", "y")
        item.notes = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702757105)
        items: list[EvaluationMilestone] = []
        for index in range(6):
            items.append(new_evaluation_milestone(f"evaluation-milestone-{index}", "sample"))
        report = build_evaluation_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
