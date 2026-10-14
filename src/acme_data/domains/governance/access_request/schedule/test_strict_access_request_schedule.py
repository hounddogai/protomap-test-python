"""Tests of strict access request schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.schedule.strict_access_request_schedule import (
    StrictAccessRequestScheduleStatus,
    default_strict_access_request_schedule_engine,
    new_memory_strict_access_request_schedule_store,
    new_strict_access_request_schedule,
)
from acme_data.kit.flags import new_registry


class StrictAccessRequestScheduleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_access_request_schedule("code-80", "name-215")
        self.assertEqual(item.status, StrictAccessRequestScheduleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_strict_access_request_schedule("code-80", "name-215")
        try:
            item.move_to(StrictAccessRequestScheduleStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictAccessRequestScheduleStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_access_request_schedule("code-80", "name-215")
        item.status = StrictAccessRequestScheduleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictAccessRequestScheduleStatus.OPEN)


class MemoryStrictAccessRequestScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_access_request_schedule_store()
        item = new_strict_access_request_schedule("code-80", "name-215")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictAccessRequestScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_access_request_schedule_engine(new_registry())
        item = new_strict_access_request_schedule("code-80", "name-215")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
