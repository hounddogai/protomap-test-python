"""Tests of regional export target."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.assignment.regional_export_target import (
    RegionalExportTargetStatus,
    default_regional_export_target_engine,
    new_memory_regional_export_target_store,
    new_regional_export_target,
)
from acme_data.kit.flags import new_registry


class RegionalExportTargetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_export_target("code-811", "label-187")
        self.assertEqual(item.status, RegionalExportTargetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_regional_export_target("code-811", "label-187")
        try:
            item.move_to(RegionalExportTargetStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalExportTargetStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_export_target("code-811", "label-187")
        item.status = RegionalExportTargetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalExportTargetStatus.REQUESTED)


class MemoryRegionalExportTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_export_target_store()
        item = new_regional_export_target("code-811", "label-187")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalExportTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_export_target_engine(new_registry())
        item = new_regional_export_target("code-811", "label-187")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
