"""Tests of shadow estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.estimate.shadow_estimate import (
    ShadowEstimateStatus,
    new_memory_shadow_estimate_store,
    new_shadow_estimate,
    to_shadow_estimate_view,
    to_shadow_estimate_views,
)


class ShadowEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_shadow_estimate("code-381", "title-106")
        self.assertEqual(item.status, ShadowEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_shadow_estimate("code-381", "title-106")
        try:
            item.move_to(ShadowEstimateStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowEstimateStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_shadow_estimate("code-381", "title-106")
        item.status = ShadowEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ShadowEstimateStatus.DRAFT)


class MemoryShadowEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_estimate_store()
        item = new_shadow_estimate("code-381", "title-106")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_estimate("code-381", "title-106")
        view = to_shadow_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_estimate_views([item, item])), 2, "views")
