"""Tests of backfill policy."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_override.backfill_policy import (
    BackfillPolicyStatus,
    default_backfill_policy_engine,
    new_backfill_policy,
    new_memory_backfill_policy_store,
    to_backfill_policy_view,
    to_backfill_policy_views,
)
from acme_data.kit.flags import new_registry


class BackfillPolicyTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_backfill_policy("code-540", "name-753")
        self.assertEqual(item.status, BackfillPolicyStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_backfill_policy("code-540", "name-753")
        try:
            item.move_to(BackfillPolicyStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillPolicyStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_backfill_policy("code-540", "name-753")
        item.status = BackfillPolicyStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BackfillPolicyStatus.IDLE)


class MemoryBackfillPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_policy_store()
        item = new_backfill_policy("code-540", "name-753")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_policy_engine(new_registry())
        item = new_backfill_policy("code-540", "name-753")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_policy("code-540", "name-753")
        view = to_backfill_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_policy_views([item, item])), 2, "views")
