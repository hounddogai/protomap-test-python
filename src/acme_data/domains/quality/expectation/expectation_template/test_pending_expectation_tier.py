"""Tests of pending expectation tier."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_template.pending_expectation_tier import (
    PendingExpectationTierStatus,
    new_memory_pending_expectation_tier_store,
    new_pending_expectation_tier,
    to_pending_expectation_tier_view,
    to_pending_expectation_tier_views,
)


class PendingExpectationTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_expectation_tier("code-293", "title-836")
        self.assertEqual(item.status, PendingExpectationTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_pending_expectation_tier("code-293", "title-836")
        try:
            item.move_to(PendingExpectationTierStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingExpectationTierStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_expectation_tier("code-293", "title-836")
        item.status = PendingExpectationTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingExpectationTierStatus.DRAFT)


class MemoryPendingExpectationTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_expectation_tier_store()
        item = new_pending_expectation_tier("code-293", "title-836")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingExpectationTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_expectation_tier("code-293", "title-836")
        view = to_pending_expectation_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_expectation_tier_views([item, item])), 2, "views")
