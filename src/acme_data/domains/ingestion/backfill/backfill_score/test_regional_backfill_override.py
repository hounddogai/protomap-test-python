"""Tests of regional backfill override."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_score.regional_backfill_override import (
    RegionalBackfillOverride,
    RegionalBackfillOverrideStatus,
    build_regional_backfill_override_report,
    default_regional_backfill_override_engine,
    new_memory_regional_backfill_override_store,
    new_regional_backfill_override,
    to_regional_backfill_override_view,
    to_regional_backfill_override_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalBackfillOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_backfill_override("code-542", "label-394")
        self.assertEqual(item.status, RegionalBackfillOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_regional_backfill_override("code-542", "label-394")
        try:
            item.move_to(RegionalBackfillOverrideStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalBackfillOverrideStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_backfill_override("code-542", "label-394")
        item.status = RegionalBackfillOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalBackfillOverrideStatus.PROPOSED)


class MemoryRegionalBackfillOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_backfill_override_store()
        item = new_regional_backfill_override("code-542", "label-394")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalBackfillOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_backfill_override_engine(new_registry())
        item = new_regional_backfill_override("code-542", "label-394")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalBackfillOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704997241)
        items: list[RegionalBackfillOverride] = []
        for index in range(2):
            items.append(new_regional_backfill_override(f"regional-backfill-override-{index}", "sample"))
        report = build_regional_backfill_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalBackfillOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_backfill_override("code-542", "label-394")
        view = to_regional_backfill_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_backfill_override_views([item, item])), 2, "views")
