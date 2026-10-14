"""Tests of join path variance."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.manual_path_template.join_path_variance import (
    JoinPathVarianceStatus,
    new_join_path_variance,
    new_memory_join_path_variance_store,
    to_join_path_variance_view,
    to_join_path_variance_views,
)


class JoinPathVarianceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_join_path_variance("code-410", "label-197")
        self.assertEqual(item.status, JoinPathVarianceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_join_path_variance("code-410", "label-197")
        try:
            item.move_to(JoinPathVarianceStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathVarianceStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_join_path_variance("code-410", "label-197")
        item.status = JoinPathVarianceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathVarianceStatus.DRAFT)


class MemoryJoinPathVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_variance_store()
        item = new_join_path_variance("code-410", "label-197")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_variance("code-410", "label-197")
        view = to_join_path_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_variance_views([item, item])), 2, "views")
