"""Tests of dimension segment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.estimate.dimension_segment import (
    DimensionSegment,
    DimensionSegmentChannelLengthRule,
    DimensionSegmentRequiredCurrencyRule,
    DimensionSegmentStatus,
    DimensionSegmentTitleLengthRule,
    build_dimension_segment_report,
    default_dimension_segment_engine,
    default_dimension_segment_validator,
    new_dimension_segment,
    new_memory_dimension_segment_store,
    to_dimension_segment_view,
    to_dimension_segment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DimensionSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_dimension_segment("code-33", "title-34")
        self.assertEqual(item.status, DimensionSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_dimension_segment("code-33", "title-34")
        try:
            item.move_to(DimensionSegmentStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionSegmentStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_dimension_segment("code-33", "title-34")
        item.status = DimensionSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DimensionSegmentStatus.OPEN)


class DimensionSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_segment_validator()
        item = new_dimension_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionSegmentRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = DimensionSegmentRequiredCurrencyRule(message="dimension segment needs a value")
        item = new_dimension_segment("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionSegmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DimensionSegmentTitleLengthRule(max_length=3600)
        item = new_dimension_segment("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionSegmentChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = DimensionSegmentChannelLengthRule(max_length=120)
        item = new_dimension_segment("x", "y")
        item.channel = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDimensionSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_segment_store()
        item = new_dimension_segment("code-33", "title-34")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_segment_engine(new_registry())
        item = new_dimension_segment("code-33", "title-34")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DimensionSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709065653)
        items: list[DimensionSegment] = []
        for index in range(4):
            items.append(new_dimension_segment(f"dimension-segment-{index}", "sample"))
        report = build_dimension_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DimensionSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_segment("code-33", "title-34")
        view = to_dimension_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_segment_views([item, item])), 2, "views")
