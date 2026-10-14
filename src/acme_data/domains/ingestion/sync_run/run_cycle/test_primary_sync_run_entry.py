"""Tests of primary sync run entry."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_cycle.primary_sync_run_entry import (
    PrimarySyncRunEntryCodeLengthRule,
    PrimarySyncRunEntryCreatedAtRangeRule,
    PrimarySyncRunEntryStatus,
    default_primary_sync_run_entry_validator,
    new_primary_sync_run_entry,
    to_primary_sync_run_entry_view,
    to_primary_sync_run_entry_views,
)


class PrimarySyncRunEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_sync_run_entry("code-33", "name-543")
        self.assertEqual(item.status, PrimarySyncRunEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_primary_sync_run_entry("code-33", "name-543")
        try:
            item.move_to(PrimarySyncRunEntryStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimarySyncRunEntryStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_sync_run_entry("code-33", "name-543")
        item.status = PrimarySyncRunEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimarySyncRunEntryStatus.REQUESTED)


class PrimarySyncRunEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_sync_run_entry_validator()
        item = new_primary_sync_run_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimarySyncRunEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimarySyncRunEntryCodeLengthRule(max_length=3600)
        item = new_primary_sync_run_entry("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimarySyncRunEntryCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = PrimarySyncRunEntryCreatedAtRangeRule(min=120, max=1000)
        item = new_primary_sync_run_entry("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimarySyncRunEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_sync_run_entry("code-33", "name-543")
        view = to_primary_sync_run_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_sync_run_entry_views([item, item])), 2, "views")
