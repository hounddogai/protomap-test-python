"""Tests of primary quarantine mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.score.primary_quarantine_mapping import (
    PrimaryQuarantineMappingStatus,
    default_primary_quarantine_mapping_engine,
    new_memory_primary_quarantine_mapping_store,
    new_primary_quarantine_mapping,
)
from acme_data.kit.flags import new_registry


class PrimaryQuarantineMappingTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_quarantine_mapping("code-850", "title-91")
        self.assertEqual(item.status, PrimaryQuarantineMappingStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_primary_quarantine_mapping("code-850", "title-91")
        try:
            item.move_to(PrimaryQuarantineMappingStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryQuarantineMappingStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_quarantine_mapping("code-850", "title-91")
        item.status = PrimaryQuarantineMappingStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryQuarantineMappingStatus.DRAFT)


class MemoryPrimaryQuarantineMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_quarantine_mapping_store()
        item = new_primary_quarantine_mapping("code-850", "title-91")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryQuarantineMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_quarantine_mapping_engine(new_registry())
        item = new_primary_quarantine_mapping("code-850", "title-91")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
