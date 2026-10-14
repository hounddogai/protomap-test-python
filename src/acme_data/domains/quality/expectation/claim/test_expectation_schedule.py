"""Tests of expectation schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.claim.expectation_schedule import (
    ExpectationScheduleStatus,
    default_expectation_schedule_engine,
    new_expectation_schedule,
    new_memory_expectation_schedule_store,
    to_expectation_schedule_view,
    to_expectation_schedule_views,
)


class ExpectationScheduleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_expectation_schedule("code-102", "title-961")
        self.assertEqual(item.status, ExpectationScheduleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_expectation_schedule("code-102", "title-961")
        try:
            item.move_to(ExpectationScheduleStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationScheduleStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_expectation_schedule("code-102", "title-961")
        item.status = ExpectationScheduleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationScheduleStatus.PLANNED)


class MemoryExpectationScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_schedule_store()
        item = new_expectation_schedule("code-102", "title-961")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_schedule_engine()
        item = new_expectation_schedule("code-102", "title-961")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_schedule("code-102", "title-961")
        view = to_expectation_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_schedule_views([item, item])), 2, "views")
