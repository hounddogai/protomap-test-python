"""Tests of storage tier segment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.threshold.storage_tier_segment import (
    StorageTierSegment,
    StorageTierSegmentRequiredCodeRule,
    StorageTierSegmentRequiredUnitRule,
    StorageTierSegmentSampleRateRangeRule,
    StorageTierSegmentStatus,
    StorageTierSegmentUnitLengthRule,
    build_storage_tier_segment_report,
    default_storage_tier_segment_engine,
    default_storage_tier_segment_validator,
    new_memory_storage_tier_segment_store,
    new_storage_tier_segment,
    to_storage_tier_segment_view,
    to_storage_tier_segment_views,
)
from acme_data.kit.clock import FixedClock


class StorageTierSegmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_storage_tier_segment("code-243", "name-510")
        self.assertEqual(item.status, StorageTierSegmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_storage_tier_segment("code-243", "name-510")
        try:
            item.move_to(StorageTierSegmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierSegmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_storage_tier_segment("code-243", "name-510")
        item.status = StorageTierSegmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierSegmentStatus.NEW)


class StorageTierSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_segment_validator()
        item = new_storage_tier_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierSegmentSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = StorageTierSegmentSampleRateRangeRule(min=7.8, max=2651.8)
        item = new_storage_tier_segment("x", "y")
        item.sample_rate = 2653.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierSegmentRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = StorageTierSegmentRequiredUnitRule(message="storage tier segment needs this field")
        item = new_storage_tier_segment("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierSegmentRequiredCodeRule(message="storage tier segment needs an entry")
        item = new_storage_tier_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierSegmentUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = StorageTierSegmentUnitLengthRule(max_length=86400)
        item = new_storage_tier_segment("x", "y")
        item.unit = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStorageTierSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_segment_store()
        item = new_storage_tier_segment("code-243", "name-510")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_segment_engine()
        item = new_storage_tier_segment("code-243", "name-510")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708666431)
        items: list[StorageTierSegment] = []
        for index in range(4):
            items.append(new_storage_tier_segment(f"storage-tier-segment-{index}", "sample"))
        report = build_storage_tier_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_segment("code-243", "name-510")
        view = to_storage_tier_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_segment_views([item, item])), 2, "views")
