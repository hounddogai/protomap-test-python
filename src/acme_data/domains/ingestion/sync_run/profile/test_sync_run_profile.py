"""Tests of sync run profile."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.profile.sync_run_profile import (
    SyncRunProfileStatus,
    default_sync_run_profile_engine,
    new_sync_run_profile,
)
from acme_data.kit.flags import new_registry


class SyncRunProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_sync_run_profile("code-371", "label-389")
        self.assertEqual(item.status, SyncRunProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_sync_run_profile("code-371", "label-389")
        try:
            item.move_to(SyncRunProfileStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunProfileStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_sync_run_profile("code-371", "label-389")
        item.status = SyncRunProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SyncRunProfileStatus.PROPOSED)


class SyncRunProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_profile_engine(new_registry())
        item = new_sync_run_profile("code-371", "label-389")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
