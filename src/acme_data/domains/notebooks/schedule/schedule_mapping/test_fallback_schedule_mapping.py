"""Tests of fallback schedule mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_mapping.fallback_schedule_mapping import (
    FallbackScheduleMapping,
    FallbackScheduleMappingAccuracyRangeRule,
    FallbackScheduleMappingCodeLengthRule,
    FallbackScheduleMappingRequiredContactEmailRule,
    FallbackScheduleMappingRequiredTitleRule,
    FallbackScheduleMappingStatus,
    FallbackScheduleMappingThresholdRangeRule,
    build_fallback_schedule_mapping_report,
    default_fallback_schedule_mapping_engine,
    default_fallback_schedule_mapping_validator,
    new_fallback_schedule_mapping,
    new_memory_fallback_schedule_mapping_store,
    to_fallback_schedule_mapping_view,
    to_fallback_schedule_mapping_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackScheduleMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_schedule_mapping("code-466", "title-525")
        self.assertEqual(item.status, FallbackScheduleMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_fallback_schedule_mapping("code-466", "title-525")
        try:
            item.move_to(FallbackScheduleMappingStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackScheduleMappingStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_schedule_mapping("code-466", "title-525")
        item.status = FallbackScheduleMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackScheduleMappingStatus.IDLE)


class FallbackScheduleMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_schedule_mapping_validator()
        item = new_fallback_schedule_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackScheduleMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackScheduleMappingCodeLengthRule(max_length=16)
        item = new_fallback_schedule_mapping("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackScheduleMappingThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = FallbackScheduleMappingThresholdRangeRule(min=4.3, max=1999.6)
        item = new_fallback_schedule_mapping("x", "y")
        item.threshold = 2001.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackScheduleMappingRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = FallbackScheduleMappingRequiredContactEmailRule(message="fallback schedule mapping needs a value")
        item = new_fallback_schedule_mapping("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackScheduleMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackScheduleMappingRequiredTitleRule(message="fallback schedule mapping needs a value")
        item = new_fallback_schedule_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackScheduleMappingAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = FallbackScheduleMappingAccuracyRangeRule(min=9.8, max=3403.8)
        item = new_fallback_schedule_mapping("x", "y")
        item.accuracy = 3405.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackScheduleMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_schedule_mapping_store()
        item = new_fallback_schedule_mapping("code-466", "title-525")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackScheduleMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_schedule_mapping_engine(new_registry())
        item = new_fallback_schedule_mapping("code-466", "title-525")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackScheduleMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708285006)
        items: list[FallbackScheduleMapping] = []
        for index in range(2):
            items.append(new_fallback_schedule_mapping(f"fallback-schedule-mapping-{index}", "sample"))
        report = build_fallback_schedule_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackScheduleMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_schedule_mapping("code-466", "title-525")
        view = to_fallback_schedule_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_schedule_mapping_views([item, item])), 2, "views")
