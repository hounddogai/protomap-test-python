"""Tests of rolling access request exception."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.weighted_request_milestone.rolling_access_request_exception import (
    RollingAccessRequestExceptionStatus,
    new_memory_rolling_access_request_exception_store,
    new_rolling_access_request_exception,
    to_rolling_access_request_exception_view,
    to_rolling_access_request_exception_views,
)


class RollingAccessRequestExceptionTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_access_request_exception("code-997", "title-732")
        self.assertEqual(item.status, RollingAccessRequestExceptionStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_rolling_access_request_exception("code-997", "title-732")
        try:
            item.move_to(RollingAccessRequestExceptionStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingAccessRequestExceptionStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_access_request_exception("code-997", "title-732")
        item.status = RollingAccessRequestExceptionStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingAccessRequestExceptionStatus.CREATED)


class MemoryRollingAccessRequestExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_access_request_exception_store()
        item = new_rolling_access_request_exception("code-997", "title-732")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingAccessRequestExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_access_request_exception("code-997", "title-732")
        view = to_rolling_access_request_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_access_request_exception_views([item, item])), 2, "views")
