"""Tests of analysis snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_entry.analysis_snapshot import (
    AnalysisSnapshotStatus,
    new_analysis_snapshot,
    new_memory_analysis_snapshot_store,
)


class AnalysisSnapshotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_analysis_snapshot("code-835", "title-822")
        self.assertEqual(item.status, AnalysisSnapshotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_analysis_snapshot("code-835", "title-822")
        try:
            item.move_to(AnalysisSnapshotStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisSnapshotStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_analysis_snapshot("code-835", "title-822")
        item.status = AnalysisSnapshotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisSnapshotStatus.IDLE)


class MemoryAnalysisSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_snapshot_store()
        item = new_analysis_snapshot("code-835", "title-822")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
