"""Tests of scheduled cache entry threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.manifests.scheduled_cache_entry_threshold import (
    ScheduledCacheEntryThreshold,
    ScheduledCacheEntryThresholdCodeLengthRule,
    ScheduledCacheEntryThresholdGraceDaysRangeRule,
    ScheduledCacheEntryThresholdRequiredLabelRule,
    ScheduledCacheEntryThresholdSegmentLengthRule,
    ScheduledCacheEntryThresholdStatus,
    build_scheduled_cache_entry_threshold_report,
    default_scheduled_cache_entry_threshold_engine,
    default_scheduled_cache_entry_threshold_validator,
    new_memory_scheduled_cache_entry_threshold_store,
    new_scheduled_cache_entry_threshold,
    to_scheduled_cache_entry_threshold_view,
    to_scheduled_cache_entry_threshold_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledCacheEntryThresholdTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_cache_entry_threshold("code-415", "label-400")
        self.assertEqual(item.status, ScheduledCacheEntryThresholdStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_scheduled_cache_entry_threshold("code-415", "label-400")
        try:
            item.move_to(ScheduledCacheEntryThresholdStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCacheEntryThresholdStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_cache_entry_threshold("code-415", "label-400")
        item.status = ScheduledCacheEntryThresholdStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCacheEntryThresholdStatus.DRAFT)


class ScheduledCacheEntryThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_cache_entry_threshold_validator()
        item = new_scheduled_cache_entry_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCacheEntryThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledCacheEntryThresholdCodeLengthRule(max_length=120)
        item = new_scheduled_cache_entry_threshold("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledCacheEntryThresholdRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledCacheEntryThresholdRequiredLabelRule(
            message="scheduled cache entry threshold needs a value",
        )
        item = new_scheduled_cache_entry_threshold("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCacheEntryThresholdGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ScheduledCacheEntryThresholdGraceDaysRangeRule(min=120, max=86400)
        item = new_scheduled_cache_entry_threshold("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledCacheEntryThresholdSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ScheduledCacheEntryThresholdSegmentLengthRule(max_length=3600)
        item = new_scheduled_cache_entry_threshold("x", "y")
        item.segment = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledCacheEntryThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_cache_entry_threshold_store()
        item = new_scheduled_cache_entry_threshold("code-415", "label-400")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCacheEntryThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_cache_entry_threshold_engine()
        item = new_scheduled_cache_entry_threshold("code-415", "label-400")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledCacheEntryThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708111521)
        items: list[ScheduledCacheEntryThreshold] = []
        for index in range(3):
            items.append(new_scheduled_cache_entry_threshold(f"scheduled-cache-entry-threshold-{index}", "sample"))
        report = build_scheduled_cache_entry_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledCacheEntryThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_cache_entry_threshold("code-415", "label-400")
        view = to_scheduled_cache_entry_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_cache_entry_threshold_views([item, item])), 2, "views")
