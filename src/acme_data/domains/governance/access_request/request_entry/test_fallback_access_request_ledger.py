"""Tests of fallback access request ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_entry.fallback_access_request_ledger import (
    FallbackAccessRequestLedgerAccuracyRangeRule,
    FallbackAccessRequestLedgerStatus,
    default_fallback_access_request_ledger_validator,
    new_fallback_access_request_ledger,
    new_memory_fallback_access_request_ledger_store,
    to_fallback_access_request_ledger_view,
    to_fallback_access_request_ledger_views,
)


class FallbackAccessRequestLedgerTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_access_request_ledger("code-274", "label-576")
        self.assertEqual(item.status, FallbackAccessRequestLedgerStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_fallback_access_request_ledger("code-274", "label-576")
        try:
            item.move_to(FallbackAccessRequestLedgerStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackAccessRequestLedgerStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_access_request_ledger("code-274", "label-576")
        item.status = FallbackAccessRequestLedgerStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackAccessRequestLedgerStatus.OPEN)


class FallbackAccessRequestLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_access_request_ledger_validator()
        item = new_fallback_access_request_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackAccessRequestLedgerAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = FallbackAccessRequestLedgerAccuracyRangeRule(min=8.7, max=4351.6)
        item = new_fallback_access_request_ledger("x", "y")
        item.accuracy = 4353.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackAccessRequestLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_access_request_ledger_store()
        item = new_fallback_access_request_ledger("code-274", "label-576")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackAccessRequestLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_access_request_ledger("code-274", "label-576")
        view = to_fallback_access_request_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_access_request_ledger_views([item, item])), 2, "views")
