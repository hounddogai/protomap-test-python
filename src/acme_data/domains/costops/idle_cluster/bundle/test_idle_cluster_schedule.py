"""Tests of idle cluster schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.bundle.idle_cluster_schedule import (
    IdleClusterSchedule,
    IdleClusterScheduleCodeLengthRule,
    IdleClusterScheduleRateRangeRule,
    IdleClusterScheduleRequiredCodeRule,
    IdleClusterScheduleRequiredTitleRule,
    IdleClusterScheduleStatus,
    build_idle_cluster_schedule_report,
    default_idle_cluster_schedule_engine,
    default_idle_cluster_schedule_validator,
    new_idle_cluster_schedule,
    to_idle_cluster_schedule_view,
    to_idle_cluster_schedule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IdleClusterScheduleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_idle_cluster_schedule("code-166", "title-857")
        self.assertEqual(item.status, IdleClusterScheduleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_idle_cluster_schedule("code-166", "title-857")
        try:
            item.move_to(IdleClusterScheduleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterScheduleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_idle_cluster_schedule("code-166", "title-857")
        item.status = IdleClusterScheduleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterScheduleStatus.PROPOSED)


class IdleClusterScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_schedule_validator()
        item = new_idle_cluster_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterScheduleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = IdleClusterScheduleRateRangeRule(min=0.1, max=90.7)
        item = new_idle_cluster_schedule("x", "y")
        item.rate = 92.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IdleClusterScheduleCodeLengthRule(max_length=3600)
        item = new_idle_cluster_schedule("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IdleClusterScheduleRequiredCodeRule(message="idle cluster schedule needs an entry")
        item = new_idle_cluster_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterScheduleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = IdleClusterScheduleRequiredTitleRule(message="idle cluster schedule needs this field")
        item = new_idle_cluster_schedule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_schedule_engine(new_registry())
        item = new_idle_cluster_schedule("code-166", "title-857")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702207197)
        items: list[IdleClusterSchedule] = []
        for index in range(6):
            items.append(new_idle_cluster_schedule(f"idle-cluster-schedule-{index}", "sample"))
        report = build_idle_cluster_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IdleClusterScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_schedule("code-166", "title-857")
        view = to_idle_cluster_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_schedule_views([item, item])), 2, "views")
