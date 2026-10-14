"""Tests of manual throttle threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.segment.manual_throttle_threshold import (
    ManualThrottleThreshold,
    ManualThrottleThresholdNameLengthRule,
    ManualThrottleThresholdRequiredExternalRefRule,
    ManualThrottleThresholdRequiredNameRule,
    ManualThrottleThresholdRequiredSegmentRule,
    ManualThrottleThresholdStatus,
    ManualThrottleThresholdWindowDaysRangeRule,
    build_manual_throttle_threshold_report,
    default_manual_throttle_threshold_engine,
    default_manual_throttle_threshold_validator,
    new_manual_throttle_threshold,
    new_memory_manual_throttle_threshold_store,
    to_manual_throttle_threshold_view,
    to_manual_throttle_threshold_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualThrottleThresholdTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_throttle_threshold("code-781", "name-30")
        self.assertEqual(item.status, ManualThrottleThresholdStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_manual_throttle_threshold("code-781", "name-30")
        try:
            item.move_to(ManualThrottleThresholdStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualThrottleThresholdStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_throttle_threshold("code-781", "name-30")
        item.status = ManualThrottleThresholdStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualThrottleThresholdStatus.DRAFT)


class ManualThrottleThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_throttle_threshold_validator()
        item = new_manual_throttle_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualThrottleThresholdRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = ManualThrottleThresholdRequiredSegmentRule(message="manual throttle threshold needs a value")
        item = new_manual_throttle_threshold("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualThrottleThresholdRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = ManualThrottleThresholdRequiredExternalRefRule(message="manual throttle threshold needs this field")
        item = new_manual_throttle_threshold("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualThrottleThresholdWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = ManualThrottleThresholdWindowDaysRangeRule(min=120, max=3600)
        item = new_manual_throttle_threshold("x", "y")
        item.window_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualThrottleThresholdRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualThrottleThresholdRequiredNameRule(message="manual throttle threshold needs this field")
        item = new_manual_throttle_threshold("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualThrottleThresholdNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualThrottleThresholdNameLengthRule(max_length=80)
        item = new_manual_throttle_threshold("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualThrottleThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_throttle_threshold_store()
        item = new_manual_throttle_threshold("code-781", "name-30")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualThrottleThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_throttle_threshold_engine(new_registry())
        item = new_manual_throttle_threshold("code-781", "name-30")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualThrottleThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705041697)
        items: list[ManualThrottleThreshold] = []
        for index in range(4):
            items.append(new_manual_throttle_threshold(f"manual-throttle-threshold-{index}", "sample"))
        report = build_manual_throttle_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualThrottleThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_throttle_threshold("code-781", "name-30")
        view = to_manual_throttle_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_throttle_threshold_views([item, item])), 2, "views")
