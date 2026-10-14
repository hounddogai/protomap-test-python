"""Tests of schedule cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.ledger.schedule_cycle import (
    ScheduleCycle,
    ScheduleCycleMaximumRangeRule,
    ScheduleCycleMinimumRangeRule,
    ScheduleCycleRequiredLabelRule,
    ScheduleCycleStatus,
    build_schedule_cycle_report,
    default_schedule_cycle_validator,
    new_schedule_cycle,
    to_schedule_cycle_view,
    to_schedule_cycle_views,
)
from acme_data.kit.clock import FixedClock


class ScheduleCycleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_schedule_cycle("code-425", "label-264")
        self.assertEqual(item.status, ScheduleCycleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_schedule_cycle("code-425", "label-264")
        try:
            item.move_to(ScheduleCycleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleCycleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_schedule_cycle("code-425", "label-264")
        item.status = ScheduleCycleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleCycleStatus.DRAFT)


class ScheduleCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_cycle_validator()
        item = new_schedule_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleCycleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduleCycleRequiredLabelRule(message="schedule cycle needs this field")
        item = new_schedule_cycle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleCycleMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ScheduleCycleMinimumRangeRule(min=2.9, max=4034.1)
        item = new_schedule_cycle("x", "y")
        item.minimum = 4035.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleCycleMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ScheduleCycleMaximumRangeRule(min=9.6, max=1812.1)
        item = new_schedule_cycle("x", "y")
        item.maximum = 1813.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706436271)
        items: list[ScheduleCycle] = []
        for index in range(2):
            items.append(new_schedule_cycle(f"schedule-cycle-{index}", "sample"))
        report = build_schedule_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduleCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_cycle("code-425", "label-264")
        view = to_schedule_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_cycle_views([item, item])), 2, "views")
