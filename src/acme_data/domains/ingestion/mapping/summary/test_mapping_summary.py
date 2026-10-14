"""Tests of mapping summary."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.summary.mapping_summary import (
    MappingSummaryStatus,
    new_mapping_summary,
    new_memory_mapping_summary_store,
)


class MappingSummaryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_mapping_summary("code-188", "name-517")
        self.assertEqual(item.status, MappingSummaryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_mapping_summary("code-188", "name-517")
        try:
            item.move_to(MappingSummaryStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingSummaryStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_mapping_summary("code-188", "name-517")
        item.status = MappingSummaryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(MappingSummaryStatus.IDLE)


class MemoryMappingSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_summary_store()
        item = new_mapping_summary("code-188", "name-517")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
