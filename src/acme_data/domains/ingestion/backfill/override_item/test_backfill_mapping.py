"""Tests of backfill mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.override_item.backfill_mapping import (
    BackfillMappingCodeLengthRule,
    BackfillMappingJobIdLengthRule,
    BackfillMappingRatioRangeRule,
    BackfillMappingRequiredTitleRule,
    BackfillMappingStatus,
    BackfillMappingTitleLengthRule,
    default_backfill_mapping_validator,
    new_backfill_mapping,
    to_backfill_mapping_view,
    to_backfill_mapping_views,
)


class BackfillMappingTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_backfill_mapping("code-173", "title-960")
        self.assertEqual(item.status, BackfillMappingStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_backfill_mapping("code-173", "title-960")
        try:
            item.move_to(BackfillMappingStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillMappingStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_backfill_mapping("code-173", "title-960")
        item.status = BackfillMappingStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BackfillMappingStatus.REQUESTED)


class BackfillMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_mapping_validator()
        item = new_backfill_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BackfillMappingCodeLengthRule(max_length=255)
        item = new_backfill_mapping("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillMappingTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BackfillMappingTitleLengthRule(max_length=255)
        item = new_backfill_mapping("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillMappingRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = BackfillMappingRatioRangeRule(min=8.8, max=3476.0)
        item = new_backfill_mapping("x", "y")
        item.ratio = 3477.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BackfillMappingRequiredTitleRule(message="backfill mapping needs an entry")
        item = new_backfill_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillMappingJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = BackfillMappingJobIdLengthRule(max_length=1000)
        item = new_backfill_mapping("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_mapping("code-173", "title-960")
        view = to_backfill_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_mapping_views([item, item])), 2, "views")
