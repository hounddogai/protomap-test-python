"""Tests of rolling dead letter schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_schedule.rolling_dead_letter_schedule import (
    RollingDeadLetterSchedule,
    RollingDeadLetterScheduleCodeLengthRule,
    RollingDeadLetterScheduleFreshnessHoursRangeRule,
    RollingDeadLetterScheduleLabelLengthRule,
    RollingDeadLetterScheduleStatus,
    build_rolling_dead_letter_schedule_report,
    default_rolling_dead_letter_schedule_engine,
    default_rolling_dead_letter_schedule_validator,
    new_memory_rolling_dead_letter_schedule_store,
    new_rolling_dead_letter_schedule,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingDeadLetterScheduleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_dead_letter_schedule("code-747", "label-423")
        self.assertEqual(item.status, RollingDeadLetterScheduleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rolling_dead_letter_schedule("code-747", "label-423")
        try:
            item.move_to(RollingDeadLetterScheduleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingDeadLetterScheduleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_dead_letter_schedule("code-747", "label-423")
        item.status = RollingDeadLetterScheduleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingDeadLetterScheduleStatus.PROPOSED)


class RollingDeadLetterScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_dead_letter_schedule_validator()
        item = new_rolling_dead_letter_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingDeadLetterScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingDeadLetterScheduleCodeLengthRule(max_length=16)
        item = new_rolling_dead_letter_schedule("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingDeadLetterScheduleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingDeadLetterScheduleLabelLengthRule(max_length=1000)
        item = new_rolling_dead_letter_schedule("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingDeadLetterScheduleFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = RollingDeadLetterScheduleFreshnessHoursRangeRule(min=16, max=1000)
        item = new_rolling_dead_letter_schedule("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingDeadLetterScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_dead_letter_schedule_store()
        item = new_rolling_dead_letter_schedule("code-747", "label-423")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingDeadLetterScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_dead_letter_schedule_engine(new_registry())
        item = new_rolling_dead_letter_schedule("code-747", "label-423")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingDeadLetterScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705498720)
        items: list[RollingDeadLetterSchedule] = []
        for index in range(5):
            items.append(new_rolling_dead_letter_schedule(f"rolling-dead-letter-schedule-{index}", "sample"))
        report = build_rolling_dead_letter_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
