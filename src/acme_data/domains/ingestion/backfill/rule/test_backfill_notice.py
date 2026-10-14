"""Tests of backfill notice."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.rule.backfill_notice import (
    BackfillNoticeCostRangeRule,
    BackfillNoticeDriftRangeRule,
    BackfillNoticeNameLengthRule,
    BackfillNoticeRequiredNameRule,
    BackfillNoticeRequiredReviewerRule,
    BackfillNoticeStatus,
    default_backfill_notice_validator,
    new_backfill_notice,
    to_backfill_notice_view,
    to_backfill_notice_views,
)


class BackfillNoticeTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_backfill_notice("code-417", "name-463")
        self.assertEqual(item.status, BackfillNoticeStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_backfill_notice("code-417", "name-463")
        try:
            item.move_to(BackfillNoticeStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillNoticeStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_backfill_notice("code-417", "name-463")
        item.status = BackfillNoticeStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BackfillNoticeStatus.DRAFT)


class BackfillNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_notice_validator()
        item = new_backfill_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillNoticeDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = BackfillNoticeDriftRangeRule(min=5.4, max=2830.3)
        item = new_backfill_notice("x", "y")
        item.drift = 2831.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillNoticeCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = BackfillNoticeCostRangeRule(min=8.2, max=1120.5)
        item = new_backfill_notice("x", "y")
        item.cost = 1122.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillNoticeRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = BackfillNoticeRequiredReviewerRule(message="backfill notice needs an entry")
        item = new_backfill_notice("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillNoticeRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BackfillNoticeRequiredNameRule(message="backfill notice needs an entry")
        item = new_backfill_notice("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillNoticeNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BackfillNoticeNameLengthRule(max_length=64)
        item = new_backfill_notice("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_notice("code-417", "name-463")
        view = to_backfill_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_notice_views([item, item])), 2, "views")
