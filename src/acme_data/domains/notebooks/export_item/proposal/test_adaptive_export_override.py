"""Tests of adaptive export override."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.proposal.adaptive_export_override import (
    AdaptiveExportOverrideStatus,
    new_adaptive_export_override,
    new_memory_adaptive_export_override_store,
)


class AdaptiveExportOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_export_override("code-350", "label-459")
        self.assertEqual(item.status, AdaptiveExportOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_adaptive_export_override("code-350", "label-459")
        try:
            item.move_to(AdaptiveExportOverrideStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExportOverrideStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_export_override("code-350", "label-459")
        item.status = AdaptiveExportOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExportOverrideStatus.PROPOSED)


class MemoryAdaptiveExportOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_export_override_store()
        item = new_adaptive_export_override("code-350", "label-459")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
