"""Tests of scheduled mapping notice."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.review.scheduled_mapping_notice import (
    ScheduledMappingNoticeStatus,
    default_scheduled_mapping_notice_engine,
    new_memory_scheduled_mapping_notice_store,
    new_scheduled_mapping_notice,
)
from acme_data.kit.flags import new_registry


class ScheduledMappingNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_mapping_notice("code-588", "label-930")
        self.assertEqual(item.status, ScheduledMappingNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_scheduled_mapping_notice("code-588", "label-930")
        try:
            item.move_to(ScheduledMappingNoticeStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMappingNoticeStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_mapping_notice("code-588", "label-930")
        item.status = ScheduledMappingNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMappingNoticeStatus.NEW)


class MemoryScheduledMappingNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_mapping_notice_store()
        item = new_scheduled_mapping_notice("code-588", "label-930")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledMappingNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_mapping_notice_engine(new_registry())
        item = new_scheduled_mapping_notice("code-588", "label-930")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
