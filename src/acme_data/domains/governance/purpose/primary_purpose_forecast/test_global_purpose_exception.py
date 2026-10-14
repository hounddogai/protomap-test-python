"""Tests of global purpose exception."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.primary_purpose_forecast.global_purpose_exception import (
    GlobalPurposeExceptionStatus,
    new_global_purpose_exception,
    to_global_purpose_exception_view,
    to_global_purpose_exception_views,
)


class GlobalPurposeExceptionTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_purpose_exception("code-814", "name-861")
        self.assertEqual(item.status, GlobalPurposeExceptionStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_global_purpose_exception("code-814", "name-861")
        try:
            item.move_to(GlobalPurposeExceptionStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalPurposeExceptionStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_purpose_exception("code-814", "name-861")
        item.status = GlobalPurposeExceptionStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalPurposeExceptionStatus.PROPOSED)


class GlobalPurposeExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_purpose_exception("code-814", "name-861")
        view = to_global_purpose_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_purpose_exception_views([item, item])), 2, "views")
