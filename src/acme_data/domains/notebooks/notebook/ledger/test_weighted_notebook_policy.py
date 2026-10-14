"""Tests of weighted notebook policy."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.ledger.weighted_notebook_policy import (
    WeightedNotebookPolicyStatus,
    new_weighted_notebook_policy,
    to_weighted_notebook_policy_view,
    to_weighted_notebook_policy_views,
)


class WeightedNotebookPolicyTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_notebook_policy("code-658", "label-570")
        self.assertEqual(item.status, WeightedNotebookPolicyStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_weighted_notebook_policy("code-658", "label-570")
        try:
            item.move_to(WeightedNotebookPolicyStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedNotebookPolicyStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_notebook_policy("code-658", "label-570")
        item.status = WeightedNotebookPolicyStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedNotebookPolicyStatus.NEW)


class WeightedNotebookPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_notebook_policy("code-658", "label-570")
        view = to_weighted_notebook_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_notebook_policy_views([item, item])), 2, "views")
