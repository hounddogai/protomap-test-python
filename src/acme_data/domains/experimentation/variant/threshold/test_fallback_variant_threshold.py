"""Tests of fallback variant threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.threshold.fallback_variant_threshold import (
    FallbackVariantThresholdStatus,
    new_fallback_variant_threshold,
    new_memory_fallback_variant_threshold_store,
    to_fallback_variant_threshold_view,
    to_fallback_variant_threshold_views,
)


class FallbackVariantThresholdTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_variant_threshold("code-230", "title-120")
        self.assertEqual(item.status, FallbackVariantThresholdStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_fallback_variant_threshold("code-230", "title-120")
        try:
            item.move_to(FallbackVariantThresholdStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackVariantThresholdStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_variant_threshold("code-230", "title-120")
        item.status = FallbackVariantThresholdStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackVariantThresholdStatus.DRAFT)


class MemoryFallbackVariantThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_variant_threshold_store()
        item = new_fallback_variant_threshold("code-230", "title-120")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackVariantThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_variant_threshold("code-230", "title-120")
        view = to_fallback_variant_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_variant_threshold_views([item, item])), 2, "views")
