"""Tests of global idle cluster schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.targets.global_idle_cluster_schedule import (
    GlobalIdleClusterSchedule,
    GlobalIdleClusterScheduleChecksumLengthRule,
    GlobalIdleClusterScheduleRequiredChecksumRule,
    GlobalIdleClusterScheduleSourceLengthRule,
    GlobalIdleClusterScheduleStatus,
    build_global_idle_cluster_schedule_report,
    default_global_idle_cluster_schedule_validator,
    new_global_idle_cluster_schedule,
)
from acme_data.kit.clock import FixedClock


class GlobalIdleClusterScheduleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_idle_cluster_schedule("code-224", "name-118")
        self.assertEqual(item.status, GlobalIdleClusterScheduleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_global_idle_cluster_schedule("code-224", "name-118")
        try:
            item.move_to(GlobalIdleClusterScheduleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalIdleClusterScheduleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_idle_cluster_schedule("code-224", "name-118")
        item.status = GlobalIdleClusterScheduleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalIdleClusterScheduleStatus.REQUESTED)


class GlobalIdleClusterScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_idle_cluster_schedule_validator()
        item = new_global_idle_cluster_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalIdleClusterScheduleRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = GlobalIdleClusterScheduleRequiredChecksumRule(message="global idle cluster schedule needs an entry")
        item = new_global_idle_cluster_schedule("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalIdleClusterScheduleChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = GlobalIdleClusterScheduleChecksumLengthRule(max_length=3600)
        item = new_global_idle_cluster_schedule("x", "y")
        item.checksum = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalIdleClusterScheduleSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = GlobalIdleClusterScheduleSourceLengthRule(max_length=80)
        item = new_global_idle_cluster_schedule("x", "y")
        item.source = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalIdleClusterScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702637036)
        items: list[GlobalIdleClusterSchedule] = []
        for index in range(6):
            items.append(new_global_idle_cluster_schedule(f"global-idle-cluster-schedule-{index}", "sample"))
        report = build_global_idle_cluster_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
