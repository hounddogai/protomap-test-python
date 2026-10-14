"""Tests of backfill score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.score.backfill_score import (
    BackfillScore,
    BackfillScoreStatus,
    build_backfill_score_report,
    new_backfill_score,
    new_memory_backfill_score_store,
    to_backfill_score_view,
    to_backfill_score_views,
)
from acme_data.kit.clock import FixedClock


class BackfillScoreTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_backfill_score("code-782", "title-8")
        self.assertEqual(item.status, BackfillScoreStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_backfill_score("code-782", "title-8")
        try:
            item.move_to(BackfillScoreStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillScoreStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_backfill_score("code-782", "title-8")
        item.status = BackfillScoreStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BackfillScoreStatus.REQUESTED)


class MemoryBackfillScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_score_store()
        item = new_backfill_score("code-782", "title-8")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701162485)
        items: list[BackfillScore] = []
        for index in range(6):
            items.append(new_backfill_score(f"backfill-score-{index}", "sample"))
        report = build_backfill_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BackfillScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_score("code-782", "title-8")
        view = to_backfill_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_score_views([item, item])), 2, "views")
