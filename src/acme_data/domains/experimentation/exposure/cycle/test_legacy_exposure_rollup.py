"""Tests of legacy exposure rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.cycle.legacy_exposure_rollup import (
    LegacyExposureRollupStatus,
    default_legacy_exposure_rollup_engine,
    new_legacy_exposure_rollup,
    new_memory_legacy_exposure_rollup_store,
    to_legacy_exposure_rollup_view,
    to_legacy_exposure_rollup_views,
)
from acme_data.kit.flags import new_registry


class LegacyExposureRollupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_exposure_rollup("code-744", "name-833")
        self.assertEqual(item.status, LegacyExposureRollupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_legacy_exposure_rollup("code-744", "name-833")
        try:
            item.move_to(LegacyExposureRollupStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyExposureRollupStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_exposure_rollup("code-744", "name-833")
        item.status = LegacyExposureRollupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyExposureRollupStatus.REQUESTED)


class MemoryLegacyExposureRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_exposure_rollup_store()
        item = new_legacy_exposure_rollup("code-744", "name-833")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyExposureRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_exposure_rollup_engine(new_registry())
        item = new_legacy_exposure_rollup("code-744", "name-833")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyExposureRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_exposure_rollup("code-744", "name-833")
        view = to_legacy_exposure_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_exposure_rollup_views([item, item])), 2, "views")
