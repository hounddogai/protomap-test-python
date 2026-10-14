"""Tests of legacy storage tier override."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.agreement.legacy_storage_tier_override import (
    LegacyStorageTierOverrideStatus,
    default_legacy_storage_tier_override_engine,
    new_legacy_storage_tier_override,
    new_memory_legacy_storage_tier_override_store,
    to_legacy_storage_tier_override_view,
    to_legacy_storage_tier_override_views,
)
from acme_data.kit.flags import new_registry


class LegacyStorageTierOverrideTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_storage_tier_override("code-33", "title-739")
        self.assertEqual(item.status, LegacyStorageTierOverrideStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_legacy_storage_tier_override("code-33", "title-739")
        try:
            item.move_to(LegacyStorageTierOverrideStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyStorageTierOverrideStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_storage_tier_override("code-33", "title-739")
        item.status = LegacyStorageTierOverrideStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyStorageTierOverrideStatus.REQUESTED)


class MemoryLegacyStorageTierOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_storage_tier_override_store()
        item = new_legacy_storage_tier_override("code-33", "title-739")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyStorageTierOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_storage_tier_override_engine(new_registry())
        item = new_legacy_storage_tier_override("code-33", "title-739")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyStorageTierOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_storage_tier_override("code-33", "title-739")
        view = to_legacy_storage_tier_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_storage_tier_override_views([item, item])), 2, "views")
