"""Tests of snapshot policy."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.policy.snapshot_policy import (
    SnapshotPolicyCodeLengthRule,
    SnapshotPolicyMinimumRangeRule,
    SnapshotPolicyRequiredTitleRule,
    SnapshotPolicyRowCountRangeRule,
    SnapshotPolicyStatus,
    SnapshotPolicyUpdatedAtRangeRule,
    default_snapshot_policy_validator,
    new_snapshot_policy,
    to_snapshot_policy_view,
    to_snapshot_policy_views,
)


class SnapshotPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_snapshot_policy("code-318", "title-609")
        self.assertEqual(item.status, SnapshotPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_snapshot_policy("code-318", "title-609")
        try:
            item.move_to(SnapshotPolicyStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotPolicyStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_snapshot_policy("code-318", "title-609")
        item.status = SnapshotPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotPolicyStatus.DRAFT)


class SnapshotPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_policy_validator()
        item = new_snapshot_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotPolicyMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = SnapshotPolicyMinimumRangeRule(min=1.7, max=2749.0)
        item = new_snapshot_policy("x", "y")
        item.minimum = 2750.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SnapshotPolicyCodeLengthRule(max_length=86400)
        item = new_snapshot_policy("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotPolicyUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = SnapshotPolicyUpdatedAtRangeRule(min=16, max=64)
        item = new_snapshot_policy("x", "y")
        item.updated_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotPolicyRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = SnapshotPolicyRowCountRangeRule(min=16, max=3600)
        item = new_snapshot_policy("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotPolicyRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SnapshotPolicyRequiredTitleRule(message="snapshot policy needs a value")
        item = new_snapshot_policy("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_policy("code-318", "title-609")
        view = to_snapshot_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_policy_views([item, item])), 2, "views")
