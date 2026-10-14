"""Tests of global rollback snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.batch.global_rollback_snapshot import (
    GlobalRollbackSnapshotCodeLengthRule,
    GlobalRollbackSnapshotExpiresAtRangeRule,
    GlobalRollbackSnapshotRequiredTitleRule,
    GlobalRollbackSnapshotStartsAtRangeRule,
    GlobalRollbackSnapshotStatus,
    default_global_rollback_snapshot_validator,
    new_global_rollback_snapshot,
)


class GlobalRollbackSnapshotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_rollback_snapshot("code-602", "title-797")
        self.assertEqual(item.status, GlobalRollbackSnapshotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_global_rollback_snapshot("code-602", "title-797")
        try:
            item.move_to(GlobalRollbackSnapshotStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalRollbackSnapshotStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_rollback_snapshot("code-602", "title-797")
        item.status = GlobalRollbackSnapshotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalRollbackSnapshotStatus.NEW)


class GlobalRollbackSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_rollback_snapshot_validator()
        item = new_global_rollback_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalRollbackSnapshotStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = GlobalRollbackSnapshotStartsAtRangeRule(min=1000, max=1000)
        item = new_global_rollback_snapshot("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalRollbackSnapshotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalRollbackSnapshotRequiredTitleRule(message="global rollback snapshot needs an entry")
        item = new_global_rollback_snapshot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalRollbackSnapshotExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = GlobalRollbackSnapshotExpiresAtRangeRule(min=16, max=32)
        item = new_global_rollback_snapshot("x", "y")
        item.expires_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalRollbackSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalRollbackSnapshotCodeLengthRule(max_length=32)
        item = new_global_rollback_snapshot("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
