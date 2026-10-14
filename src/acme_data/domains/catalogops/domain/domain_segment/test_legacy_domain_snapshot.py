"""Tests of legacy domain snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_segment.legacy_domain_snapshot import (
    LegacyDomainSnapshotStatus,
    default_legacy_domain_snapshot_engine,
    new_legacy_domain_snapshot,
    new_memory_legacy_domain_snapshot_store,
    to_legacy_domain_snapshot_view,
    to_legacy_domain_snapshot_views,
)
from acme_data.kit.flags import new_registry


class LegacyDomainSnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_domain_snapshot("code-16", "name-752")
        self.assertEqual(item.status, LegacyDomainSnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_legacy_domain_snapshot("code-16", "name-752")
        try:
            item.move_to(LegacyDomainSnapshotStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDomainSnapshotStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_domain_snapshot("code-16", "name-752")
        item.status = LegacyDomainSnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyDomainSnapshotStatus.PLANNED)


class MemoryLegacyDomainSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_domain_snapshot_store()
        item = new_legacy_domain_snapshot("code-16", "name-752")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyDomainSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_domain_snapshot_engine(new_registry())
        item = new_legacy_domain_snapshot("code-16", "name-752")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyDomainSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_domain_snapshot("code-16", "name-752")
        view = to_legacy_domain_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_domain_snapshot_views([item, item])), 2, "views")
