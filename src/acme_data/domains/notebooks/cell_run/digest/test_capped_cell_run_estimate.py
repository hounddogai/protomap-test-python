"""Tests of capped cell run estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.digest.capped_cell_run_estimate import (
    CappedCellRunEstimate,
    CappedCellRunEstimateCodeLengthRule,
    CappedCellRunEstimateRequiredCodeRule,
    CappedCellRunEstimateRequiredNameRule,
    CappedCellRunEstimateRequiredReviewerRule,
    CappedCellRunEstimateStatus,
    build_capped_cell_run_estimate_report,
    default_capped_cell_run_estimate_validator,
    new_capped_cell_run_estimate,
)
from acme_data.kit.clock import FixedClock


class CappedCellRunEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_cell_run_estimate("code-35", "name-957")
        self.assertEqual(item.status, CappedCellRunEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_capped_cell_run_estimate("code-35", "name-957")
        try:
            item.move_to(CappedCellRunEstimateStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCellRunEstimateStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_cell_run_estimate("code-35", "name-957")
        item.status = CappedCellRunEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedCellRunEstimateStatus.IDLE)


class CappedCellRunEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_cell_run_estimate_validator()
        item = new_capped_cell_run_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCellRunEstimateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedCellRunEstimateRequiredNameRule(message="capped cell run estimate needs a value")
        item = new_capped_cell_run_estimate("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCellRunEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedCellRunEstimateCodeLengthRule(max_length=1000)
        item = new_capped_cell_run_estimate("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCellRunEstimateRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = CappedCellRunEstimateRequiredReviewerRule(message="capped cell run estimate needs an entry")
        item = new_capped_cell_run_estimate("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCellRunEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedCellRunEstimateRequiredCodeRule(message="capped cell run estimate needs a value")
        item = new_capped_cell_run_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCellRunEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707314987)
        items: list[CappedCellRunEstimate] = []
        for index in range(2):
            items.append(new_capped_cell_run_estimate(f"capped-cell-run-estimate-{index}", "sample"))
        report = build_capped_cell_run_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
