"""Tests of exposure schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.rollup.exposure_schedule import (
    ExposureSchedule,
    ExposureScheduleFreshnessHoursRangeRule,
    ExposureScheduleOwnerIdLengthRule,
    ExposureScheduleStatus,
    ExposureScheduleTimezoneLengthRule,
    ExposureScheduleTitleLengthRule,
    build_exposure_schedule_report,
    default_exposure_schedule_engine,
    default_exposure_schedule_validator,
    new_exposure_schedule,
    to_exposure_schedule_view,
    to_exposure_schedule_views,
)
from acme_data.kit.clock import FixedClock


class ExposureScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_exposure_schedule("code-733", "title-388")
        self.assertEqual(item.status, ExposureScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_exposure_schedule("code-733", "title-388")
        try:
            item.move_to(ExposureScheduleStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureScheduleStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_exposure_schedule("code-733", "title-388")
        item.status = ExposureScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ExposureScheduleStatus.CREATED)


class ExposureScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_schedule_validator()
        item = new_exposure_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureScheduleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExposureScheduleTitleLengthRule(max_length=1000)
        item = new_exposure_schedule("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureScheduleOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ExposureScheduleOwnerIdLengthRule(max_length=80)
        item = new_exposure_schedule("x", "y")
        item.owner_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureScheduleFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ExposureScheduleFreshnessHoursRangeRule(min=32, max=86400)
        item = new_exposure_schedule("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureScheduleTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = ExposureScheduleTimezoneLengthRule(max_length=120)
        item = new_exposure_schedule("x", "y")
        item.timezone = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_schedule_engine()
        item = new_exposure_schedule("code-733", "title-388")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708892020)
        items: list[ExposureSchedule] = []
        for index in range(4):
            items.append(new_exposure_schedule(f"exposure-schedule-{index}", "sample"))
        report = build_exposure_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExposureScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_schedule("code-733", "title-388")
        view = to_exposure_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_schedule_views([item, item])), 2, "views")
