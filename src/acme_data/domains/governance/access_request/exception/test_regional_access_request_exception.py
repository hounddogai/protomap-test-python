"""Tests of regional access request exception."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.exception.regional_access_request_exception import (
    RegionalAccessRequestExceptionStatus,
    new_regional_access_request_exception,
    to_regional_access_request_exception_view,
    to_regional_access_request_exception_views,
)


class RegionalAccessRequestExceptionTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_access_request_exception("code-886", "title-41")
        self.assertEqual(item.status, RegionalAccessRequestExceptionStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_regional_access_request_exception("code-886", "title-41")
        try:
            item.move_to(RegionalAccessRequestExceptionStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalAccessRequestExceptionStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_access_request_exception("code-886", "title-41")
        item.status = RegionalAccessRequestExceptionStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalAccessRequestExceptionStatus.OPEN)


class RegionalAccessRequestExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_access_request_exception("code-886", "title-41")
        view = to_regional_access_request_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_access_request_exception_views([item, item])), 2, "views")
