"""Tests of purpose summary."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.summary.purpose_summary import PurposeSummaryStatus, new_purpose_summary


class PurposeSummaryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_purpose_summary("code-547", "title-577")
        self.assertEqual(item.status, PurposeSummaryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_purpose_summary("code-547", "title-577")
        try:
            item.move_to(PurposeSummaryStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeSummaryStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_purpose_summary("code-547", "title-577")
        item.status = PurposeSummaryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PurposeSummaryStatus.IDLE)
