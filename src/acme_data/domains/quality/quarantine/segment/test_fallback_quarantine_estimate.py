"""Tests of fallback quarantine estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.segment.fallback_quarantine_estimate import (
    FallbackQuarantineEstimateStatus,
    default_fallback_quarantine_estimate_engine,
    new_fallback_quarantine_estimate,
    new_memory_fallback_quarantine_estimate_store,
    to_fallback_quarantine_estimate_view,
    to_fallback_quarantine_estimate_views,
)
from acme_data.kit.flags import new_registry


class FallbackQuarantineEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_quarantine_estimate("code-58", "title-770")
        self.assertEqual(item.status, FallbackQuarantineEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_fallback_quarantine_estimate("code-58", "title-770")
        try:
            item.move_to(FallbackQuarantineEstimateStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackQuarantineEstimateStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_quarantine_estimate("code-58", "title-770")
        item.status = FallbackQuarantineEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackQuarantineEstimateStatus.IDLE)


class MemoryFallbackQuarantineEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_quarantine_estimate_store()
        item = new_fallback_quarantine_estimate("code-58", "title-770")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackQuarantineEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_quarantine_estimate_engine(new_registry())
        item = new_fallback_quarantine_estimate("code-58", "title-770")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackQuarantineEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_quarantine_estimate("code-58", "title-770")
        view = to_fallback_quarantine_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_quarantine_estimate_views([item, item])), 2, "views")
