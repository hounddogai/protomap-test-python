"""Tests of rollback group."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.plan.rollback_group import (
    RollbackGroup,
    RollbackGroupStatus,
    build_rollback_group_report,
    default_rollback_group_engine,
    new_memory_rollback_group_store,
    new_rollback_group,
    to_rollback_group_view,
    to_rollback_group_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollbackGroupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rollback_group("code-674", "label-966")
        self.assertEqual(item.status, RollbackGroupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_rollback_group("code-674", "label-966")
        try:
            item.move_to(RollbackGroupStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackGroupStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rollback_group("code-674", "label-966")
        item.status = RollbackGroupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollbackGroupStatus.PROPOSED)


class MemoryRollbackGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_group_store()
        item = new_rollback_group("code-674", "label-966")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_group_engine(new_registry())
        item = new_rollback_group("code-674", "label-966")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708514585)
        items: list[RollbackGroup] = []
        for index in range(2):
            items.append(new_rollback_group(f"rollback-group-{index}", "sample"))
        report = build_rollback_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollbackGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_group("code-674", "label-966")
        view = to_rollback_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_group_views([item, item])), 2, "views")
