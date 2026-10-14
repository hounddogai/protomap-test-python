"""Tests of access request notice."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.group.access_request_notice import (
    AccessRequestNoticeStatus,
    default_access_request_notice_engine,
    new_access_request_notice,
    new_memory_access_request_notice_store,
    to_access_request_notice_view,
    to_access_request_notice_views,
)


class AccessRequestNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_access_request_notice("code-398", "name-303")
        self.assertEqual(item.status, AccessRequestNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_access_request_notice("code-398", "name-303")
        try:
            item.move_to(AccessRequestNoticeStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestNoticeStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_access_request_notice("code-398", "name-303")
        item.status = AccessRequestNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestNoticeStatus.PROPOSED)


class MemoryAccessRequestNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_notice_store()
        item = new_access_request_notice("code-398", "name-303")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_notice_engine()
        item = new_access_request_notice("code-398", "name-303")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_notice("code-398", "name-303")
        view = to_access_request_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_notice_views([item, item])), 2, "views")
