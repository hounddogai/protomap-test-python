"""Tests of join path milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.proposal.join_path_milestone import (
    JoinPathMilestoneStatus,
    default_join_path_milestone_engine,
    new_join_path_milestone,
    new_memory_join_path_milestone_store,
    to_join_path_milestone_view,
    to_join_path_milestone_views,
)


class JoinPathMilestoneTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_join_path_milestone("code-282", "title-927")
        self.assertEqual(item.status, JoinPathMilestoneStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_join_path_milestone("code-282", "title-927")
        try:
            item.move_to(JoinPathMilestoneStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathMilestoneStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_join_path_milestone("code-282", "title-927")
        item.status = JoinPathMilestoneStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathMilestoneStatus.REQUESTED)


class MemoryJoinPathMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_milestone_store()
        item = new_join_path_milestone("code-282", "title-927")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_milestone_engine()
        item = new_join_path_milestone("code-282", "title-927")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_milestone("code-282", "title-927")
        view = to_join_path_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_milestone_views([item, item])), 2, "views")
