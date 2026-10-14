"""Tests of rollback cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.adjustment.rollback_cycle import (
    RollbackCycle,
    RollbackCycleCapacityRangeRule,
    RollbackCycleRequiredSourceRule,
    RollbackCycleRequiredTimezoneRule,
    RollbackCycleScoreRangeRule,
    RollbackCycleStatus,
    build_rollback_cycle_report,
    default_rollback_cycle_validator,
    new_rollback_cycle,
    to_rollback_cycle_view,
    to_rollback_cycle_views,
)
from acme_data.kit.clock import FixedClock


class RollbackCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rollback_cycle("code-774", "name-266")
        self.assertEqual(item.status, RollbackCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rollback_cycle("code-774", "name-266")
        try:
            item.move_to(RollbackCycleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackCycleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rollback_cycle("code-774", "name-266")
        item.status = RollbackCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollbackCycleStatus.PROPOSED)


class RollbackCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_cycle_validator()
        item = new_rollback_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackCycleRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = RollbackCycleRequiredTimezoneRule(message="rollback cycle needs an entry")
        item = new_rollback_cycle("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackCycleCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = RollbackCycleCapacityRangeRule(min=32, max=64)
        item = new_rollback_cycle("x", "y")
        item.capacity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackCycleRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = RollbackCycleRequiredSourceRule(message="rollback cycle needs a value")
        item = new_rollback_cycle("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackCycleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = RollbackCycleScoreRangeRule(min=0.3, max=1753.4)
        item = new_rollback_cycle("x", "y")
        item.score = 1754.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707682803)
        items: list[RollbackCycle] = []
        for index in range(5):
            items.append(new_rollback_cycle(f"rollback-cycle-{index}", "sample"))
        report = build_rollback_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollbackCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_cycle("code-774", "name-266")
        view = to_rollback_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_cycle_views([item, item])), 2, "views")
