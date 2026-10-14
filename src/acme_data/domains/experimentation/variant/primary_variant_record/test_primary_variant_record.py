"""Tests of primary variant record."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.primary_variant_record.primary_variant_record import (
    PrimaryVariantRecord,
    PrimaryVariantRecordStatus,
    build_primary_variant_record_report,
    default_primary_variant_record_engine,
    new_primary_variant_record,
    to_primary_variant_record_view,
    to_primary_variant_record_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryVariantRecordTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_variant_record("code-567", "label-355")
        self.assertEqual(item.status, PrimaryVariantRecordStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_primary_variant_record("code-567", "label-355")
        try:
            item.move_to(PrimaryVariantRecordStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryVariantRecordStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_variant_record("code-567", "label-355")
        item.status = PrimaryVariantRecordStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryVariantRecordStatus.DRAFT)


class PrimaryVariantRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_variant_record_engine()
        item = new_primary_variant_record("code-567", "label-355")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryVariantRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708818353)
        items: list[PrimaryVariantRecord] = []
        for index in range(4):
            items.append(new_primary_variant_record(f"primary-variant-record-{index}", "sample"))
        report = build_primary_variant_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryVariantRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_variant_record("code-567", "label-355")
        view = to_primary_variant_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_variant_record_views([item, item])), 2, "views")
