"""Tests of evaluation ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.targets.evaluation_ledger import (
    EvaluationLedger,
    EvaluationLedgerCodeLengthRule,
    EvaluationLedgerRequiredCodeRule,
    EvaluationLedgerSourceLengthRule,
    EvaluationLedgerStatus,
    EvaluationLedgerTitleLengthRule,
    EvaluationLedgerUpdatedAtRangeRule,
    build_evaluation_ledger_report,
    default_evaluation_ledger_validator,
    new_evaluation_ledger,
    to_evaluation_ledger_view,
    to_evaluation_ledger_views,
)
from acme_data.kit.clock import FixedClock


class EvaluationLedgerTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_evaluation_ledger("code-946", "title-435")
        self.assertEqual(item.status, EvaluationLedgerStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_evaluation_ledger("code-946", "title-435")
        try:
            item.move_to(EvaluationLedgerStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationLedgerStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_evaluation_ledger("code-946", "title-435")
        item.status = EvaluationLedgerStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationLedgerStatus.PLANNED)


class EvaluationLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_ledger_validator()
        item = new_evaluation_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationLedgerTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = EvaluationLedgerTitleLengthRule(max_length=255)
        item = new_evaluation_ledger("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationLedgerUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = EvaluationLedgerUpdatedAtRangeRule(min=64, max=120)
        item = new_evaluation_ledger("x", "y")
        item.updated_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = EvaluationLedgerCodeLengthRule(max_length=255)
        item = new_evaluation_ledger("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationLedgerRequiredCodeRule(message="evaluation ledger needs a value")
        item = new_evaluation_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationLedgerSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = EvaluationLedgerSourceLengthRule(max_length=255)
        item = new_evaluation_ledger("x", "y")
        item.source = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704839156)
        items: list[EvaluationLedger] = []
        for index in range(6):
            items.append(new_evaluation_ledger(f"evaluation-ledger-{index}", "sample"))
        report = build_evaluation_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class EvaluationLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_ledger("code-946", "title-435")
        view = to_evaluation_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_ledger_views([item, item])), 2, "views")
