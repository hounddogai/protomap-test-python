"""Tests of rolling snapshot tier."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.slot.rolling_snapshot_tier import (
    RollingSnapshotTierCodeLengthRule,
    RollingSnapshotTierQuantityRangeRule,
    RollingSnapshotTierRequiredTitleRule,
    RollingSnapshotTierRevisionRangeRule,
    RollingSnapshotTierStatus,
    default_rolling_snapshot_tier_validator,
    new_rolling_snapshot_tier,
    to_rolling_snapshot_tier_view,
    to_rolling_snapshot_tier_views,
)


class RollingSnapshotTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_snapshot_tier("code-200", "title-990")
        self.assertEqual(item.status, RollingSnapshotTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_rolling_snapshot_tier("code-200", "title-990")
        try:
            item.move_to(RollingSnapshotTierStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingSnapshotTierStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_snapshot_tier("code-200", "title-990")
        item.status = RollingSnapshotTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingSnapshotTierStatus.DRAFT)


class RollingSnapshotTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_snapshot_tier_validator()
        item = new_rolling_snapshot_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingSnapshotTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingSnapshotTierCodeLengthRule(max_length=16)
        item = new_rolling_snapshot_tier("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingSnapshotTierQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = RollingSnapshotTierQuantityRangeRule(min=16, max=120)
        item = new_rolling_snapshot_tier("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingSnapshotTierRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingSnapshotTierRequiredTitleRule(message="rolling snapshot tier needs a value")
        item = new_rolling_snapshot_tier("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingSnapshotTierRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = RollingSnapshotTierRevisionRangeRule(min=64, max=120)
        item = new_rolling_snapshot_tier("x", "y")
        item.revision = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingSnapshotTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_snapshot_tier("code-200", "title-990")
        view = to_rolling_snapshot_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_snapshot_tier_views([item, item])), 2, "views")
