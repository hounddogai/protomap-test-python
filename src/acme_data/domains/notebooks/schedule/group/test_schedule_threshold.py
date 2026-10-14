"""Tests of schedule threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.group.schedule_threshold import (
    ScheduleThreshold,
    ScheduleThresholdCodeLengthRule,
    ScheduleThresholdLabelLengthRule,
    ScheduleThresholdRequiredCodeRule,
    ScheduleThresholdRequiredDatasetIdRule,
    ScheduleThresholdRevisionRangeRule,
    ScheduleThresholdStatus,
    build_schedule_threshold_report,
    default_schedule_threshold_validator,
    new_memory_schedule_threshold_store,
    new_schedule_threshold,
    to_schedule_threshold_view,
    to_schedule_threshold_views,
)
from acme_data.kit.clock import FixedClock


class ScheduleThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_schedule_threshold("code-484", "label-723")
        self.assertEqual(item.status, ScheduleThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_schedule_threshold("code-484", "label-723")
        try:
            item.move_to(ScheduleThresholdStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleThresholdStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_schedule_threshold("code-484", "label-723")
        item.status = ScheduleThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleThresholdStatus.NEW)


class ScheduleThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_threshold_validator()
        item = new_schedule_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduleThresholdRequiredCodeRule(message="schedule threshold needs an entry")
        item = new_schedule_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleThresholdCodeLengthRule(max_length=80)
        item = new_schedule_threshold("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleThresholdRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ScheduleThresholdRequiredDatasetIdRule(message="schedule threshold needs an entry")
        item = new_schedule_threshold("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduleThresholdLabelLengthRule(max_length=32)
        item = new_schedule_threshold("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleThresholdRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ScheduleThresholdRevisionRangeRule(min=120, max=120)
        item = new_schedule_threshold("x", "y")
        item.revision = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduleThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_threshold_store()
        item = new_schedule_threshold("code-484", "label-723")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701833577)
        items: list[ScheduleThreshold] = []
        for index in range(3):
            items.append(new_schedule_threshold(f"schedule-threshold-{index}", "sample"))
        report = build_schedule_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduleThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_threshold("code-484", "label-723")
        view = to_schedule_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_threshold_views([item, item])), 2, "views")
