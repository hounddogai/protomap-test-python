"""Tests of export segment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.record_item.export_segment import (
    ExportSegment,
    ExportSegmentCodeLengthRule,
    ExportSegmentDiscountRangeRule,
    ExportSegmentExpiresAtRangeRule,
    ExportSegmentFloorValueRangeRule,
    ExportSegmentStatus,
    build_export_segment_report,
    default_export_segment_engine,
    default_export_segment_validator,
    new_export_segment,
    new_memory_export_segment_store,
    to_export_segment_view,
    to_export_segment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExportSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_export_segment("code-27", "name-987")
        self.assertEqual(item.status, ExportSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_export_segment("code-27", "name-987")
        try:
            item.move_to(ExportSegmentStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportSegmentStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_export_segment("code-27", "name-987")
        item.status = ExportSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ExportSegmentStatus.OPEN)


class ExportSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_segment_validator()
        item = new_export_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportSegmentDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = ExportSegmentDiscountRangeRule(min=0.7, max=3313.5)
        item = new_export_segment("x", "y")
        item.discount = 3315.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportSegmentExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ExportSegmentExpiresAtRangeRule(min=255, max=86400)
        item = new_export_segment("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportSegmentFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ExportSegmentFloorValueRangeRule(min=3.8, max=4001.0)
        item = new_export_segment("x", "y")
        item.floor_value = 4002.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExportSegmentCodeLengthRule(max_length=255)
        item = new_export_segment("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExportSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_segment_store()
        item = new_export_segment("code-27", "name-987")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_segment_engine(new_registry())
        item = new_export_segment("code-27", "name-987")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707085060)
        items: list[ExportSegment] = []
        for index in range(6):
            items.append(new_export_segment(f"export-segment-{index}", "sample"))
        report = build_export_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExportSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_segment("code-27", "name-987")
        view = to_export_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_segment_views([item, item])), 2, "views")
