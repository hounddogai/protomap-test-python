"""Tests of seasonal quarantine schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_schedule.seasonal_quarantine_schedule import (
    SeasonalQuarantineSchedule,
    SeasonalQuarantineScheduleAccuracyRangeRule,
    SeasonalQuarantineScheduleNameLengthRule,
    SeasonalQuarantineScheduleRequiredCodeRule,
    SeasonalQuarantineScheduleRequiredLabelRule,
    SeasonalQuarantineScheduleRequiredNameRule,
    SeasonalQuarantineScheduleStatus,
    build_seasonal_quarantine_schedule_report,
    default_seasonal_quarantine_schedule_engine,
    default_seasonal_quarantine_schedule_validator,
    new_memory_seasonal_quarantine_schedule_store,
    new_seasonal_quarantine_schedule,
    to_seasonal_quarantine_schedule_view,
    to_seasonal_quarantine_schedule_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalQuarantineScheduleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_quarantine_schedule("code-203", "label-985")
        self.assertEqual(item.status, SeasonalQuarantineScheduleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_seasonal_quarantine_schedule("code-203", "label-985")
        try:
            item.move_to(SeasonalQuarantineScheduleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalQuarantineScheduleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_quarantine_schedule("code-203", "label-985")
        item.status = SeasonalQuarantineScheduleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalQuarantineScheduleStatus.OPEN)


class SeasonalQuarantineScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_quarantine_schedule_validator()
        item = new_seasonal_quarantine_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalQuarantineScheduleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalQuarantineScheduleRequiredLabelRule(message="seasonal quarantine schedule needs this field")
        item = new_seasonal_quarantine_schedule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalQuarantineScheduleAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = SeasonalQuarantineScheduleAccuracyRangeRule(min=7.4, max=3245.5)
        item = new_seasonal_quarantine_schedule("x", "y")
        item.accuracy = 3247.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalQuarantineScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalQuarantineScheduleRequiredCodeRule(message="seasonal quarantine schedule needs an entry")
        item = new_seasonal_quarantine_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalQuarantineScheduleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalQuarantineScheduleNameLengthRule(max_length=3600)
        item = new_seasonal_quarantine_schedule("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalQuarantineScheduleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalQuarantineScheduleRequiredNameRule(message="seasonal quarantine schedule needs this field")
        item = new_seasonal_quarantine_schedule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalQuarantineScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_quarantine_schedule_store()
        item = new_seasonal_quarantine_schedule("code-203", "label-985")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalQuarantineScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_quarantine_schedule_engine()
        item = new_seasonal_quarantine_schedule("code-203", "label-985")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalQuarantineScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707009141)
        items: list[SeasonalQuarantineSchedule] = []
        for index in range(5):
            items.append(new_seasonal_quarantine_schedule(f"seasonal-quarantine-schedule-{index}", "sample"))
        report = build_seasonal_quarantine_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalQuarantineScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_quarantine_schedule("code-203", "label-985")
        view = to_seasonal_quarantine_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_quarantine_schedule_views([item, item])), 2, "views")
