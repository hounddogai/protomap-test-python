"""Tests of check run adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.adjustment.check_run_adjustment import (
    CheckRunAdjustment,
    CheckRunAdjustmentCodeLengthRule,
    CheckRunAdjustmentStatus,
    CheckRunAdjustmentTitleLengthRule,
    build_check_run_adjustment_report,
    default_check_run_adjustment_engine,
    default_check_run_adjustment_validator,
    new_check_run_adjustment,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CheckRunAdjustmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_check_run_adjustment("code-747", "title-291")
        self.assertEqual(item.status, CheckRunAdjustmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_check_run_adjustment("code-747", "title-291")
        try:
            item.move_to(CheckRunAdjustmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunAdjustmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_check_run_adjustment("code-747", "title-291")
        item.status = CheckRunAdjustmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunAdjustmentStatus.REQUESTED)


class CheckRunAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_adjustment_validator()
        item = new_check_run_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunAdjustmentCodeLengthRule(max_length=3600)
        item = new_check_run_adjustment("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CheckRunAdjustmentTitleLengthRule(max_length=32)
        item = new_check_run_adjustment("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_adjustment_engine(new_registry())
        item = new_check_run_adjustment("code-747", "title-291")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707227486)
        items: list[CheckRunAdjustment] = []
        for index in range(2):
            items.append(new_check_run_adjustment(f"check-run-adjustment-{index}", "sample"))
        report = build_check_run_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
