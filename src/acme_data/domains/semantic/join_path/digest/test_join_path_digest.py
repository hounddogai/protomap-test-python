"""Tests of join path digest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.digest.join_path_digest import (
    JoinPathDigestStatus,
    default_join_path_digest_engine,
    new_join_path_digest,
    new_memory_join_path_digest_store,
    to_join_path_digest_view,
    to_join_path_digest_views,
)


class JoinPathDigestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_join_path_digest("code-448", "title-718")
        self.assertEqual(item.status, JoinPathDigestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_join_path_digest("code-448", "title-718")
        try:
            item.move_to(JoinPathDigestStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathDigestStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_join_path_digest("code-448", "title-718")
        item.status = JoinPathDigestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathDigestStatus.PLANNED)


class MemoryJoinPathDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_digest_store()
        item = new_join_path_digest("code-448", "title-718")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_digest_engine()
        item = new_join_path_digest("code-448", "title-718")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_digest("code-448", "title-718")
        view = to_join_path_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_digest_views([item, item])), 2, "views")
