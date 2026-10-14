"""Tests of notebook request."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.override_item.notebook_request import (
    NotebookRequestStatus,
    new_notebook_request,
    to_notebook_request_view,
    to_notebook_request_views,
)


class NotebookRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_notebook_request("code-385", "name-723")
        self.assertEqual(item.status, NotebookRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_notebook_request("code-385", "name-723")
        try:
            item.move_to(NotebookRequestStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookRequestStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_notebook_request("code-385", "name-723")
        item.status = NotebookRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(NotebookRequestStatus.PLANNED)


class NotebookRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_request("code-385", "name-723")
        view = to_notebook_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_request_views([item, item])), 2, "views")
