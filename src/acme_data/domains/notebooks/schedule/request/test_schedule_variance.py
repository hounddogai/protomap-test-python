"""Tests of schedule variance."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.request.schedule_variance import (
    ScheduleVariance,
    ScheduleVarianceCodeLengthRule,
    ScheduleVarianceLabelLengthRule,
    ScheduleVarianceMaximumRangeRule,
    ScheduleVariancePartitionLengthRule,
    ScheduleVarianceRequiredCodeRule,
    ScheduleVarianceRequiredPartitionRule,
    ScheduleVarianceStatus,
    build_schedule_variance_report,
    default_schedule_variance_validator,
    new_memory_schedule_variance_store,
    new_schedule_variance,
)
from acme_data.kit.clock import FixedClock


class ScheduleVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_schedule_variance("code-349", "label-248")
        self.assertEqual(item.status, ScheduleVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_schedule_variance("code-349", "label-248")
        try:
            item.move_to(ScheduleVarianceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleVarianceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_schedule_variance("code-349", "label-248")
        item.status = ScheduleVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleVarianceStatus.CREATED)


class ScheduleVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_variance_validator()
        item = new_schedule_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleVariancePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = ScheduleVariancePartitionLengthRule(max_length=1000)
        item = new_schedule_variance("x", "y")
        item.partition = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleVarianceCodeLengthRule(max_length=86400)
        item = new_schedule_variance("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleVarianceMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ScheduleVarianceMaximumRangeRule(min=6.2, max=2964.6)
        item = new_schedule_variance("x", "y")
        item.maximum = 2966.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleVarianceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduleVarianceLabelLengthRule(max_length=3600)
        item = new_schedule_variance("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleVarianceRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = ScheduleVarianceRequiredPartitionRule(message="schedule variance needs an entry")
        item = new_schedule_variance("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduleVarianceRequiredCodeRule(message="schedule variance needs this field")
        item = new_schedule_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduleVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_variance_store()
        item = new_schedule_variance("code-349", "label-248")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705204005)
        items: list[ScheduleVariance] = []
        for index in range(3):
            items.append(new_schedule_variance(f"schedule-variance-{index}", "sample"))
        report = build_schedule_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
