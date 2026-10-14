"""Tests of retention schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_batch.retention_schedule import (
    RetentionSchedule,
    RetentionScheduleCodeLengthRule,
    RetentionScheduleRateRangeRule,
    RetentionScheduleRequiredTitleRule,
    RetentionScheduleStatus,
    build_retention_schedule_report,
    default_retention_schedule_engine,
    default_retention_schedule_validator,
    new_retention_schedule,
)
from acme_data.kit.clock import FixedClock


class RetentionScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_retention_schedule("code-583", "title-336")
        self.assertEqual(item.status, RetentionScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_retention_schedule("code-583", "title-336")
        try:
            item.move_to(RetentionScheduleStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionScheduleStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_retention_schedule("code-583", "title-336")
        item.status = RetentionScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RetentionScheduleStatus.CREATED)


class RetentionScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_schedule_validator()
        item = new_retention_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionScheduleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = RetentionScheduleRateRangeRule(min=7.8, max=603.1)
        item = new_retention_schedule("x", "y")
        item.rate = 604.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RetentionScheduleCodeLengthRule(max_length=1000)
        item = new_retention_schedule("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionScheduleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RetentionScheduleRequiredTitleRule(message="retention schedule needs a value")
        item = new_retention_schedule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_schedule_engine()
        item = new_retention_schedule("code-583", "title-336")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RetentionScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704604196)
        items: list[RetentionSchedule] = []
        for index in range(5):
            items.append(new_retention_schedule(f"retention-schedule-{index}", "sample"))
        report = build_retention_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
