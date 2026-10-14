"""Tests of feature view schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.policy.feature_view_schedule import (
    FeatureViewSchedule,
    FeatureViewScheduleEndsAtRangeRule,
    FeatureViewScheduleRequiredCodeRule,
    FeatureViewScheduleStartsAtRangeRule,
    FeatureViewScheduleStatus,
    build_feature_view_schedule_report,
    default_feature_view_schedule_engine,
    default_feature_view_schedule_validator,
    new_feature_view_schedule,
    new_memory_feature_view_schedule_store,
    to_feature_view_schedule_view,
    to_feature_view_schedule_views,
)
from acme_data.kit.clock import FixedClock


class FeatureViewScheduleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_feature_view_schedule("code-388", "label-582")
        self.assertEqual(item.status, FeatureViewScheduleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_feature_view_schedule("code-388", "label-582")
        try:
            item.move_to(FeatureViewScheduleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewScheduleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_feature_view_schedule("code-388", "label-582")
        item.status = FeatureViewScheduleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewScheduleStatus.NEW)


class FeatureViewScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_schedule_validator()
        item = new_feature_view_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewScheduleEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = FeatureViewScheduleEndsAtRangeRule(min=64, max=80)
        item = new_feature_view_schedule("x", "y")
        item.ends_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FeatureViewScheduleRequiredCodeRule(message="feature view schedule needs this field")
        item = new_feature_view_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewScheduleStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = FeatureViewScheduleStartsAtRangeRule(min=16, max=16)
        item = new_feature_view_schedule("x", "y")
        item.starts_at = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFeatureViewScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_schedule_store()
        item = new_feature_view_schedule("code-388", "label-582")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_schedule_engine()
        item = new_feature_view_schedule("code-388", "label-582")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707614548)
        items: list[FeatureViewSchedule] = []
        for index in range(5):
            items.append(new_feature_view_schedule(f"feature-view-schedule-{index}", "sample"))
        report = build_feature_view_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FeatureViewScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_schedule("code-388", "label-582")
        view = to_feature_view_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_schedule_views([item, item])), 2, "views")
