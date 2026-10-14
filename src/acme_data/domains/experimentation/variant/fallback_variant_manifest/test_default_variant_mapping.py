"""Tests of default variant mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.fallback_variant_manifest.default_variant_mapping import (
    DefaultVariantMappingStatus,
    new_default_variant_mapping,
    to_default_variant_mapping_view,
    to_default_variant_mapping_views,
)


class DefaultVariantMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_variant_mapping("code-137", "label-49")
        self.assertEqual(item.status, DefaultVariantMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_default_variant_mapping("code-137", "label-49")
        try:
            item.move_to(DefaultVariantMappingStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultVariantMappingStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_variant_mapping("code-137", "label-49")
        item.status = DefaultVariantMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultVariantMappingStatus.IDLE)


class DefaultVariantMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_variant_mapping("code-137", "label-49")
        view = to_default_variant_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_variant_mapping_views([item, item])), 2, "views")
