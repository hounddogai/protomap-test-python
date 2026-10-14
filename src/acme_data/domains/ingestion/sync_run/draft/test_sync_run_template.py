"""Tests of sync run template."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.draft.sync_run_template import (
    SyncRunTemplateStatus,
    new_sync_run_template,
    to_sync_run_template_view,
    to_sync_run_template_views,
)


class SyncRunTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_sync_run_template("code-317", "label-21")
        self.assertEqual(item.status, SyncRunTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_sync_run_template("code-317", "label-21")
        try:
            item.move_to(SyncRunTemplateStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunTemplateStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_sync_run_template("code-317", "label-21")
        item.status = SyncRunTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SyncRunTemplateStatus.PROPOSED)


class SyncRunTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_template("code-317", "label-21")
        view = to_sync_run_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_template_views([item, item])), 2, "views")
