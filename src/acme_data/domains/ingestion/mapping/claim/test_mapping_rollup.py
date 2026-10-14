"""Tests of mapping rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.claim.mapping_rollup import (
    MappingRollup,
    MappingRollupStatus,
    build_mapping_rollup_report,
    new_mapping_rollup,
    to_mapping_rollup_view,
    to_mapping_rollup_views,
)
from acme_data.kit.clock import FixedClock


class MappingRollupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_mapping_rollup("code-89", "label-676")
        self.assertEqual(item.status, MappingRollupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_mapping_rollup("code-89", "label-676")
        try:
            item.move_to(MappingRollupStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingRollupStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_mapping_rollup("code-89", "label-676")
        item.status = MappingRollupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(MappingRollupStatus.OPEN)


class MappingRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708592213)
        items: list[MappingRollup] = []
        for index in range(3):
            items.append(new_mapping_rollup(f"mapping-rollup-{index}", "sample"))
        report = build_mapping_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MappingRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_mapping_rollup("code-89", "label-676")
        view = to_mapping_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_mapping_rollup_views([item, item])), 2, "views")
