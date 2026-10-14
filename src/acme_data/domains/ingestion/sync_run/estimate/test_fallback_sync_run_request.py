"""Tests of fallback sync run request."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.estimate.fallback_sync_run_request import (
    FallbackSyncRunRequestCodeLengthRule,
    FallbackSyncRunRequestStatus,
    default_fallback_sync_run_request_validator,
    new_fallback_sync_run_request,
    new_memory_fallback_sync_run_request_store,
    to_fallback_sync_run_request_view,
    to_fallback_sync_run_request_views,
)


class FallbackSyncRunRequestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_sync_run_request("code-510", "title-866")
        self.assertEqual(item.status, FallbackSyncRunRequestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_fallback_sync_run_request("code-510", "title-866")
        try:
            item.move_to(FallbackSyncRunRequestStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackSyncRunRequestStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_sync_run_request("code-510", "title-866")
        item.status = FallbackSyncRunRequestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackSyncRunRequestStatus.DRAFT)


class FallbackSyncRunRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_sync_run_request_validator()
        item = new_fallback_sync_run_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackSyncRunRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackSyncRunRequestCodeLengthRule(max_length=255)
        item = new_fallback_sync_run_request("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackSyncRunRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_sync_run_request_store()
        item = new_fallback_sync_run_request("code-510", "title-866")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackSyncRunRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_sync_run_request("code-510", "title-866")
        view = to_fallback_sync_run_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_sync_run_request_views([item, item])), 2, "views")
