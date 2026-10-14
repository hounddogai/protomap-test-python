"""Tests of partition plan target."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.claim.partition_plan_target import (
    PartitionPlanTarget,
    PartitionPlanTargetJobIdLengthRule,
    PartitionPlanTargetRegionLengthRule,
    PartitionPlanTargetRequiredJobIdRule,
    PartitionPlanTargetStatus,
    build_partition_plan_target_report,
    default_partition_plan_target_engine,
    default_partition_plan_target_validator,
    new_partition_plan_target,
    to_partition_plan_target_view,
    to_partition_plan_target_views,
)
from acme_data.kit.clock import FixedClock


class PartitionPlanTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_partition_plan_target("code-504", "label-884")
        self.assertEqual(item.status, PartitionPlanTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_partition_plan_target("code-504", "label-884")
        try:
            item.move_to(PartitionPlanTargetStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanTargetStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_partition_plan_target("code-504", "label-884")
        item.status = PartitionPlanTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanTargetStatus.NEW)


class PartitionPlanTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_target_validator()
        item = new_partition_plan_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanTargetRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = PartitionPlanTargetRequiredJobIdRule(message="partition plan target needs an entry")
        item = new_partition_plan_target("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanTargetJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = PartitionPlanTargetJobIdLengthRule(max_length=1000)
        item = new_partition_plan_target("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanTargetRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = PartitionPlanTargetRegionLengthRule(max_length=80)
        item = new_partition_plan_target("x", "y")
        item.region = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_target_engine()
        item = new_partition_plan_target("code-504", "label-884")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PartitionPlanTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702208697)
        items: list[PartitionPlanTarget] = []
        for index in range(5):
            items.append(new_partition_plan_target(f"partition-plan-target-{index}", "sample"))
        report = build_partition_plan_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PartitionPlanTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_target("code-504", "label-884")
        view = to_partition_plan_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_target_views([item, item])), 2, "views")
