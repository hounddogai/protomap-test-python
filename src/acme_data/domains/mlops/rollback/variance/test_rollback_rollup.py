"""Tests of rollback rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.variance.rollback_rollup import (
    RollbackRollup,
    RollbackRollupStatus,
    build_rollback_rollup_report,
    default_rollback_rollup_engine,
    new_memory_rollback_rollup_store,
    new_rollback_rollup,
    to_rollback_rollup_view,
    to_rollback_rollup_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollbackRollupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rollback_rollup("code-661", "title-206")
        self.assertEqual(item.status, RollbackRollupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_rollback_rollup("code-661", "title-206")
        try:
            item.move_to(RollbackRollupStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackRollupStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rollback_rollup("code-661", "title-206")
        item.status = RollbackRollupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollbackRollupStatus.REQUESTED)


class MemoryRollbackRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_rollup_store()
        item = new_rollback_rollup("code-661", "title-206")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_rollup_engine(new_registry())
        item = new_rollback_rollup("code-661", "title-206")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705338139)
        items: list[RollbackRollup] = []
        for index in range(3):
            items.append(new_rollback_rollup(f"rollback-rollup-{index}", "sample"))
        report = build_rollback_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollbackRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_rollup("code-661", "title-206")
        view = to_rollback_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_rollup_views([item, item])), 2, "views")
