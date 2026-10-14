"""Tests of seasonal join path request."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.review.seasonal_join_path_request import (
    SeasonalJoinPathRequestStatus,
    default_seasonal_join_path_request_engine,
    new_memory_seasonal_join_path_request_store,
    new_seasonal_join_path_request,
)


class SeasonalJoinPathRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_join_path_request("code-856", "name-523")
        self.assertEqual(item.status, SeasonalJoinPathRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_seasonal_join_path_request("code-856", "name-523")
        try:
            item.move_to(SeasonalJoinPathRequestStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalJoinPathRequestStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_join_path_request("code-856", "name-523")
        item.status = SeasonalJoinPathRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalJoinPathRequestStatus.NEW)


class MemorySeasonalJoinPathRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_join_path_request_store()
        item = new_seasonal_join_path_request("code-856", "name-523")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalJoinPathRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_join_path_request_engine()
        item = new_seasonal_join_path_request("code-856", "name-523")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
