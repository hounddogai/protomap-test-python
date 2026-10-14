"""Tests of manual purpose bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_tier.manual_purpose_bundle import (
    ManualPurposeBundleStatus,
    default_manual_purpose_bundle_engine,
    new_manual_purpose_bundle,
    new_memory_manual_purpose_bundle_store,
)
from acme_data.kit.flags import new_registry


class ManualPurposeBundleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_purpose_bundle("code-216", "title-954")
        self.assertEqual(item.status, ManualPurposeBundleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_manual_purpose_bundle("code-216", "title-954")
        try:
            item.move_to(ManualPurposeBundleStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualPurposeBundleStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_purpose_bundle("code-216", "title-954")
        item.status = ManualPurposeBundleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualPurposeBundleStatus.NEW)


class MemoryManualPurposeBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_purpose_bundle_store()
        item = new_manual_purpose_bundle("code-216", "title-954")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualPurposeBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_purpose_bundle_engine(new_registry())
        item = new_manual_purpose_bundle("code-216", "title-954")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
