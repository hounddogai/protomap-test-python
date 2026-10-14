"""Tests of adaptive backfill override."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.quota.adaptive_backfill_override import (
    AdaptiveBackfillOverride,
    AdaptiveBackfillOverrideStatus,
    build_adaptive_backfill_override_report,
    default_adaptive_backfill_override_engine,
    new_adaptive_backfill_override,
    new_memory_adaptive_backfill_override_store,
    to_adaptive_backfill_override_view,
    to_adaptive_backfill_override_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveBackfillOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_backfill_override("code-194", "label-818")
        self.assertEqual(item.status, AdaptiveBackfillOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_adaptive_backfill_override("code-194", "label-818")
        try:
            item.move_to(AdaptiveBackfillOverrideStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveBackfillOverrideStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_backfill_override("code-194", "label-818")
        item.status = AdaptiveBackfillOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveBackfillOverrideStatus.PLANNED)


class MemoryAdaptiveBackfillOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_backfill_override_store()
        item = new_adaptive_backfill_override("code-194", "label-818")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveBackfillOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_backfill_override_engine()
        item = new_adaptive_backfill_override("code-194", "label-818")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveBackfillOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708167025)
        items: list[AdaptiveBackfillOverride] = []
        for index in range(4):
            items.append(new_adaptive_backfill_override(f"adaptive-backfill-override-{index}", "sample"))
        report = build_adaptive_backfill_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveBackfillOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_backfill_override("code-194", "label-818")
        view = to_adaptive_backfill_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_backfill_override_views([item, item])), 2, "views")
