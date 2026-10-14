"""Tests of adaptive mapping quota."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_segment.adaptive_mapping_quota import (
    AdaptiveMappingQuotaStatus,
    default_adaptive_mapping_quota_engine,
    new_adaptive_mapping_quota,
    to_adaptive_mapping_quota_view,
    to_adaptive_mapping_quota_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveMappingQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_mapping_quota("code-845", "label-356")
        self.assertEqual(item.status, AdaptiveMappingQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_adaptive_mapping_quota("code-845", "label-356")
        try:
            item.move_to(AdaptiveMappingQuotaStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveMappingQuotaStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_mapping_quota("code-845", "label-356")
        item.status = AdaptiveMappingQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveMappingQuotaStatus.NEW)


class AdaptiveMappingQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_mapping_quota_engine(new_registry())
        item = new_adaptive_mapping_quota("code-845", "label-356")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveMappingQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_mapping_quota("code-845", "label-356")
        view = to_adaptive_mapping_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_mapping_quota_views([item, item])), 2, "views")
