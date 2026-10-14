"""Tests of regional steward quota."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.steward_summary.regional_steward_quota import (
    RegionalStewardQuotaStatus,
    new_regional_steward_quota,
    to_regional_steward_quota_view,
    to_regional_steward_quota_views,
)


class RegionalStewardQuotaTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_steward_quota("code-634", "title-404")
        self.assertEqual(item.status, RegionalStewardQuotaStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_regional_steward_quota("code-634", "title-404")
        try:
            item.move_to(RegionalStewardQuotaStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalStewardQuotaStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_steward_quota("code-634", "title-404")
        item.status = RegionalStewardQuotaStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalStewardQuotaStatus.REQUESTED)


class RegionalStewardQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_steward_quota("code-634", "title-404")
        view = to_regional_steward_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_steward_quota_views([item, item])), 2, "views")
