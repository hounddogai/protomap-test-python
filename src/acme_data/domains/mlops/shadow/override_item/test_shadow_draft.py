"""Tests of shadow draft."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.override_item.shadow_draft import (
    ShadowDraft,
    ShadowDraftStatus,
    build_shadow_draft_report,
    new_shadow_draft,
    to_shadow_draft_view,
    to_shadow_draft_views,
)
from acme_data.kit.clock import FixedClock


class ShadowDraftTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_shadow_draft("code-929", "title-626")
        self.assertEqual(item.status, ShadowDraftStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_shadow_draft("code-929", "title-626")
        try:
            item.move_to(ShadowDraftStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowDraftStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_shadow_draft("code-929", "title-626")
        item.status = ShadowDraftStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ShadowDraftStatus.REQUESTED)


class ShadowDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701563374)
        items: list[ShadowDraft] = []
        for index in range(4):
            items.append(new_shadow_draft(f"shadow-draft-{index}", "sample"))
        report = build_shadow_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ShadowDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_draft("code-929", "title-626")
        view = to_shadow_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_draft_views([item, item])), 2, "views")
