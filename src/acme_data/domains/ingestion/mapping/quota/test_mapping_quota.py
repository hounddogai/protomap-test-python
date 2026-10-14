"""Tests of mapping quota."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.quota.mapping_quota import (
    MappingQuotaStatus,
    default_mapping_quota_engine,
    new_mapping_quota,
    new_memory_mapping_quota_store,
    to_mapping_quota_view,
    to_mapping_quota_views,
)
from acme_data.kit.flags import new_registry


class MappingQuotaTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_mapping_quota("code-39", "name-656")
        self.assertEqual(item.status, MappingQuotaStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_mapping_quota("code-39", "name-656")
        try:
            item.move_to(MappingQuotaStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingQuotaStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_mapping_quota("code-39", "name-656")
        item.status = MappingQuotaStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(MappingQuotaStatus.OPEN)


class MemoryMappingQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_quota_store()
        item = new_mapping_quota("code-39", "name-656")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_quota_engine(new_registry())
        item = new_mapping_quota("code-39", "name-656")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MappingQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_mapping_quota("code-39", "name-656")
        view = to_mapping_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_mapping_quota_views([item, item])), 2, "views")
