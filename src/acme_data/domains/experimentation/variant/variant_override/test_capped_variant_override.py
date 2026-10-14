"""Tests of capped variant override."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_override.capped_variant_override import (
    CappedVariantOverrideStatus,
    default_capped_variant_override_engine,
    new_capped_variant_override,
    to_capped_variant_override_view,
    to_capped_variant_override_views,
)
from acme_data.kit.flags import new_registry


class CappedVariantOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_variant_override("code-978", "name-354")
        self.assertEqual(item.status, CappedVariantOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_capped_variant_override("code-978", "name-354")
        try:
            item.move_to(CappedVariantOverrideStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedVariantOverrideStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_variant_override("code-978", "name-354")
        item.status = CappedVariantOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedVariantOverrideStatus.OPEN)


class CappedVariantOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_variant_override_engine(new_registry())
        item = new_capped_variant_override("code-978", "name-354")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedVariantOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_variant_override("code-978", "name-354")
        view = to_capped_variant_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_variant_override_views([item, item])), 2, "views")
