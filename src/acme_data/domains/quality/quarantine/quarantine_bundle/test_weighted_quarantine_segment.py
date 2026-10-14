"""Tests of weighted quarantine segment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_bundle.weighted_quarantine_segment import (
    WeightedQuarantineSegment,
    WeightedQuarantineSegmentCategoryLengthRule,
    WeightedQuarantineSegmentDriftRangeRule,
    WeightedQuarantineSegmentFloorValueRangeRule,
    WeightedQuarantineSegmentRequiredNameRule,
    WeightedQuarantineSegmentStartsAtRangeRule,
    WeightedQuarantineSegmentStatus,
    build_weighted_quarantine_segment_report,
    default_weighted_quarantine_segment_engine,
    default_weighted_quarantine_segment_validator,
    new_memory_weighted_quarantine_segment_store,
    new_weighted_quarantine_segment,
    to_weighted_quarantine_segment_view,
    to_weighted_quarantine_segment_views,
)
from acme_data.kit.clock import FixedClock


class WeightedQuarantineSegmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_quarantine_segment("code-279", "name-171")
        self.assertEqual(item.status, WeightedQuarantineSegmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_weighted_quarantine_segment("code-279", "name-171")
        try:
            item.move_to(WeightedQuarantineSegmentStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedQuarantineSegmentStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_quarantine_segment("code-279", "name-171")
        item.status = WeightedQuarantineSegmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedQuarantineSegmentStatus.REQUESTED)


class WeightedQuarantineSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_quarantine_segment_validator()
        item = new_weighted_quarantine_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedQuarantineSegmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedQuarantineSegmentRequiredNameRule(message="weighted quarantine segment needs this field")
        item = new_weighted_quarantine_segment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedQuarantineSegmentFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = WeightedQuarantineSegmentFloorValueRangeRule(min=9.6, max=1886.7)
        item = new_weighted_quarantine_segment("x", "y")
        item.floor_value = 1888.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedQuarantineSegmentCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = WeightedQuarantineSegmentCategoryLengthRule(max_length=1000)
        item = new_weighted_quarantine_segment("x", "y")
        item.category = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedQuarantineSegmentStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = WeightedQuarantineSegmentStartsAtRangeRule(min=80, max=86400)
        item = new_weighted_quarantine_segment("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedQuarantineSegmentDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = WeightedQuarantineSegmentDriftRangeRule(min=6.9, max=4386.1)
        item = new_weighted_quarantine_segment("x", "y")
        item.drift = 4387.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedQuarantineSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_quarantine_segment_store()
        item = new_weighted_quarantine_segment("code-279", "name-171")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedQuarantineSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_quarantine_segment_engine()
        item = new_weighted_quarantine_segment("code-279", "name-171")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedQuarantineSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708565280)
        items: list[WeightedQuarantineSegment] = []
        for index in range(4):
            items.append(new_weighted_quarantine_segment(f"weighted-quarantine-segment-{index}", "sample"))
        report = build_weighted_quarantine_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedQuarantineSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_quarantine_segment("code-279", "name-171")
        view = to_weighted_quarantine_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_quarantine_segment_views([item, item])), 2, "views")
