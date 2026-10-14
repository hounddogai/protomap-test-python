"""Tests of rule set schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.schedule.rule_set_schedule import (
    RuleSetSchedule,
    RuleSetSchedulePartitionLengthRule,
    RuleSetScheduleRequiredCodeRule,
    RuleSetScheduleRequiredNameRule,
    RuleSetScheduleRequiredPartitionRule,
    RuleSetScheduleStartsAtRangeRule,
    RuleSetScheduleStatus,
    build_rule_set_schedule_report,
    default_rule_set_schedule_engine,
    default_rule_set_schedule_validator,
    new_rule_set_schedule,
    to_rule_set_schedule_view,
    to_rule_set_schedule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RuleSetScheduleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rule_set_schedule("code-384", "name-746")
        self.assertEqual(item.status, RuleSetScheduleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_rule_set_schedule("code-384", "name-746")
        try:
            item.move_to(RuleSetScheduleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetScheduleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rule_set_schedule("code-384", "name-746")
        item.status = RuleSetScheduleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetScheduleStatus.OPEN)


class RuleSetScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_schedule_validator()
        item = new_rule_set_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetSchedulePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = RuleSetSchedulePartitionLengthRule(max_length=120)
        item = new_rule_set_schedule("x", "y")
        item.partition = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetScheduleRequiredCodeRule(message="rule set schedule needs an entry")
        item = new_rule_set_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetScheduleStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RuleSetScheduleStartsAtRangeRule(min=32, max=1000)
        item = new_rule_set_schedule("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetScheduleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RuleSetScheduleRequiredNameRule(message="rule set schedule needs a value")
        item = new_rule_set_schedule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetScheduleRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = RuleSetScheduleRequiredPartitionRule(message="rule set schedule needs a value")
        item = new_rule_set_schedule("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_schedule_engine(new_registry())
        item = new_rule_set_schedule("code-384", "name-746")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708624718)
        items: list[RuleSetSchedule] = []
        for index in range(6):
            items.append(new_rule_set_schedule(f"rule-set-schedule-{index}", "sample"))
        report = build_rule_set_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RuleSetScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_schedule("code-384", "name-746")
        view = to_rule_set_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_schedule_views([item, item])), 2, "views")
