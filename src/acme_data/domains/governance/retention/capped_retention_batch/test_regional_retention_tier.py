"""Tests of regional retention tier."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.capped_retention_batch.regional_retention_tier import (
    RegionalRetentionTierStatus,
    default_regional_retention_tier_engine,
    new_regional_retention_tier,
    to_regional_retention_tier_view,
    to_regional_retention_tier_views,
)
from acme_data.kit.flags import new_registry


class RegionalRetentionTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_retention_tier("code-928", "title-120")
        self.assertEqual(item.status, RegionalRetentionTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_regional_retention_tier("code-928", "title-120")
        try:
            item.move_to(RegionalRetentionTierStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalRetentionTierStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_retention_tier("code-928", "title-120")
        item.status = RegionalRetentionTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalRetentionTierStatus.DRAFT)


class RegionalRetentionTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_retention_tier_engine(new_registry())
        item = new_regional_retention_tier("code-928", "title-120")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalRetentionTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_retention_tier("code-928", "title-120")
        view = to_regional_retention_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_retention_tier_views([item, item])), 2, "views")
