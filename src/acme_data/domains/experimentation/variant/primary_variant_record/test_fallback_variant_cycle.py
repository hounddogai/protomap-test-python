"""Tests of fallback variant cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.primary_variant_record.fallback_variant_cycle import (
    FallbackVariantCycleStatus,
    new_fallback_variant_cycle,
    to_fallback_variant_cycle_view,
    to_fallback_variant_cycle_views,
)


class FallbackVariantCycleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_variant_cycle("code-363", "name-481")
        self.assertEqual(item.status, FallbackVariantCycleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_fallback_variant_cycle("code-363", "name-481")
        try:
            item.move_to(FallbackVariantCycleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackVariantCycleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_variant_cycle("code-363", "name-481")
        item.status = FallbackVariantCycleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackVariantCycleStatus.CREATED)


class FallbackVariantCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_variant_cycle("code-363", "name-481")
        view = to_fallback_variant_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_variant_cycle_views([item, item])), 2, "views")
