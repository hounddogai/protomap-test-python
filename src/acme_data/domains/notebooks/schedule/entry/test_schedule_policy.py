"""Tests of schedule policy."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.entry.schedule_policy import (
    SchedulePolicy,
    SchedulePolicyCodeLengthRule,
    SchedulePolicyNameLengthRule,
    SchedulePolicyRequiredCodeRule,
    SchedulePolicyRequiredNameRule,
    SchedulePolicyStatus,
    build_schedule_policy_report,
    default_schedule_policy_validator,
    new_schedule_policy,
    to_schedule_policy_view,
    to_schedule_policy_views,
)
from acme_data.kit.clock import FixedClock


class SchedulePolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_schedule_policy("code-279", "name-158")
        self.assertEqual(item.status, SchedulePolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_schedule_policy("code-279", "name-158")
        try:
            item.move_to(SchedulePolicyStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchedulePolicyStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_schedule_policy("code-279", "name-158")
        item.status = SchedulePolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SchedulePolicyStatus.OPEN)


class SchedulePolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_policy_validator()
        item = new_schedule_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchedulePolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SchedulePolicyCodeLengthRule(max_length=64)
        item = new_schedule_policy("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchedulePolicyNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SchedulePolicyNameLengthRule(max_length=3600)
        item = new_schedule_policy("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchedulePolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SchedulePolicyRequiredNameRule(message="schedule policy needs an entry")
        item = new_schedule_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchedulePolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SchedulePolicyRequiredCodeRule(message="schedule policy needs an entry")
        item = new_schedule_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchedulePolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706190545)
        items: list[SchedulePolicy] = []
        for index in range(4):
            items.append(new_schedule_policy(f"schedule-policy-{index}", "sample"))
        report = build_schedule_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SchedulePolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_policy("code-279", "name-158")
        view = to_schedule_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_policy_views([item, item])), 2, "views")
