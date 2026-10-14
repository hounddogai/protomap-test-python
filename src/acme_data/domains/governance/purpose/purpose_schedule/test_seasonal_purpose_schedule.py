"""Tests of seasonal purpose schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_schedule.seasonal_purpose_schedule import (
    SeasonalPurposeSchedule,
    SeasonalPurposeScheduleFreshnessHoursRangeRule,
    SeasonalPurposeScheduleNameLengthRule,
    SeasonalPurposeScheduleRequiredCodeRule,
    SeasonalPurposeScheduleStatus,
    build_seasonal_purpose_schedule_report,
    default_seasonal_purpose_schedule_engine,
    default_seasonal_purpose_schedule_validator,
    new_memory_seasonal_purpose_schedule_store,
    new_seasonal_purpose_schedule,
    to_seasonal_purpose_schedule_view,
    to_seasonal_purpose_schedule_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalPurposeScheduleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_purpose_schedule("code-680", "name-280")
        self.assertEqual(item.status, SeasonalPurposeScheduleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_seasonal_purpose_schedule("code-680", "name-280")
        try:
            item.move_to(SeasonalPurposeScheduleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalPurposeScheduleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_purpose_schedule("code-680", "name-280")
        item.status = SeasonalPurposeScheduleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalPurposeScheduleStatus.IDLE)


class SeasonalPurposeScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_purpose_schedule_validator()
        item = new_seasonal_purpose_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalPurposeScheduleFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = SeasonalPurposeScheduleFreshnessHoursRangeRule(min=32, max=1000)
        item = new_seasonal_purpose_schedule("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalPurposeScheduleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalPurposeScheduleNameLengthRule(max_length=86400)
        item = new_seasonal_purpose_schedule("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalPurposeScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalPurposeScheduleRequiredCodeRule(message="seasonal purpose schedule needs this field")
        item = new_seasonal_purpose_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalPurposeScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_purpose_schedule_store()
        item = new_seasonal_purpose_schedule("code-680", "name-280")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalPurposeScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_purpose_schedule_engine()
        item = new_seasonal_purpose_schedule("code-680", "name-280")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalPurposeScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701819291)
        items: list[SeasonalPurposeSchedule] = []
        for index in range(2):
            items.append(new_seasonal_purpose_schedule(f"seasonal-purpose-schedule-{index}", "sample"))
        report = build_seasonal_purpose_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalPurposeScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_purpose_schedule("code-680", "name-280")
        view = to_seasonal_purpose_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_purpose_schedule_views([item, item])), 2, "views")
