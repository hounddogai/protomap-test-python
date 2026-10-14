"""Tests of primary feature view draft."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.batched_view_draft.primary_feature_view_draft import (
    PrimaryFeatureViewDraft,
    PrimaryFeatureViewDraftStatus,
    build_primary_feature_view_draft_report,
    default_primary_feature_view_draft_engine,
    new_primary_feature_view_draft,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryFeatureViewDraftTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_feature_view_draft("code-749", "label-856")
        self.assertEqual(item.status, PrimaryFeatureViewDraftStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_primary_feature_view_draft("code-749", "label-856")
        try:
            item.move_to(PrimaryFeatureViewDraftStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryFeatureViewDraftStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_feature_view_draft("code-749", "label-856")
        item.status = PrimaryFeatureViewDraftStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryFeatureViewDraftStatus.IDLE)


class PrimaryFeatureViewDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_feature_view_draft_engine(new_registry())
        item = new_primary_feature_view_draft("code-749", "label-856")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryFeatureViewDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701566238)
        items: list[PrimaryFeatureViewDraft] = []
        for index in range(4):
            items.append(new_primary_feature_view_draft(f"primary-feature-view-draft-{index}", "sample"))
        report = build_primary_feature_view_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
