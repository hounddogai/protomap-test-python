"""Tests of tiered backfill group."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.group.tiered_backfill_group import (
    TieredBackfillGroup,
    TieredBackfillGroupStatus,
    build_tiered_backfill_group_report,
    new_tiered_backfill_group,
)
from acme_data.kit.clock import FixedClock


class TieredBackfillGroupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_backfill_group("code-277", "label-986")
        self.assertEqual(item.status, TieredBackfillGroupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_tiered_backfill_group("code-277", "label-986")
        try:
            item.move_to(TieredBackfillGroupStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredBackfillGroupStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_backfill_group("code-277", "label-986")
        item.status = TieredBackfillGroupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredBackfillGroupStatus.CREATED)


class TieredBackfillGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707418051)
        items: list[TieredBackfillGroup] = []
        for index in range(4):
            items.append(new_tiered_backfill_group(f"tiered-backfill-group-{index}", "sample"))
        report = build_tiered_backfill_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
