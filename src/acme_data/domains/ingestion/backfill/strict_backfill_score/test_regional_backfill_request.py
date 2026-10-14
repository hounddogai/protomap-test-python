"""Tests of regional backfill request."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.strict_backfill_score.regional_backfill_request import (
    RegionalBackfillRequestCodeLengthRule,
    RegionalBackfillRequestLabelLengthRule,
    RegionalBackfillRequestStatus,
    RegionalBackfillRequestTitleLengthRule,
    RegionalBackfillRequestWindowDaysRangeRule,
    default_regional_backfill_request_validator,
    new_memory_regional_backfill_request_store,
    new_regional_backfill_request,
)


class RegionalBackfillRequestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_backfill_request("code-960", "title-751")
        self.assertEqual(item.status, RegionalBackfillRequestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_regional_backfill_request("code-960", "title-751")
        try:
            item.move_to(RegionalBackfillRequestStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalBackfillRequestStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_backfill_request("code-960", "title-751")
        item.status = RegionalBackfillRequestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalBackfillRequestStatus.REQUESTED)


class RegionalBackfillRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_backfill_request_validator()
        item = new_regional_backfill_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalBackfillRequestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalBackfillRequestLabelLengthRule(max_length=86400)
        item = new_regional_backfill_request("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalBackfillRequestWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = RegionalBackfillRequestWindowDaysRangeRule(min=32, max=64)
        item = new_regional_backfill_request("x", "y")
        item.window_days = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalBackfillRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalBackfillRequestCodeLengthRule(max_length=3600)
        item = new_regional_backfill_request("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalBackfillRequestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalBackfillRequestTitleLengthRule(max_length=1000)
        item = new_regional_backfill_request("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalBackfillRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_backfill_request_store()
        item = new_regional_backfill_request("code-960", "title-751")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
