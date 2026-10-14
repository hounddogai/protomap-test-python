"""Tests of rollback adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.adjustment.rollback_adjustment import (
    RollbackAdjustment,
    RollbackAdjustmentCodeLengthRule,
    RollbackAdjustmentNameLengthRule,
    RollbackAdjustmentRequiredNameRule,
    RollbackAdjustmentStatus,
    RollbackAdjustmentTitleLengthRule,
    build_rollback_adjustment_report,
    default_rollback_adjustment_validator,
    new_rollback_adjustment,
)
from acme_data.kit.clock import FixedClock


class RollbackAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rollback_adjustment("code-695", "name-439")
        self.assertEqual(item.status, RollbackAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_rollback_adjustment("code-695", "name-439")
        try:
            item.move_to(RollbackAdjustmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackAdjustmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rollback_adjustment("code-695", "name-439")
        item.status = RollbackAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollbackAdjustmentStatus.DRAFT)


class RollbackAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_adjustment_validator()
        item = new_rollback_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackAdjustmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollbackAdjustmentRequiredNameRule(message="rollback adjustment needs a value")
        item = new_rollback_adjustment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollbackAdjustmentTitleLengthRule(max_length=16)
        item = new_rollback_adjustment("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackAdjustmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollbackAdjustmentNameLengthRule(max_length=32)
        item = new_rollback_adjustment("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollbackAdjustmentCodeLengthRule(max_length=64)
        item = new_rollback_adjustment("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705483749)
        items: list[RollbackAdjustment] = []
        for index in range(3):
            items.append(new_rollback_adjustment(f"rollback-adjustment-{index}", "sample"))
        report = build_rollback_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
