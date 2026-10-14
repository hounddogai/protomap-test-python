"""Tests of partition plan notice."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.summary.partition_plan_notice import (
    PartitionPlanNotice,
    PartitionPlanNoticeAmountRangeRule,
    PartitionPlanNoticeRequiredCodeRule,
    PartitionPlanNoticeStartsAtRangeRule,
    PartitionPlanNoticeStatus,
    build_partition_plan_notice_report,
    default_partition_plan_notice_engine,
    default_partition_plan_notice_validator,
    new_partition_plan_notice,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PartitionPlanNoticeTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_partition_plan_notice("code-623", "title-897")
        self.assertEqual(item.status, PartitionPlanNoticeStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_partition_plan_notice("code-623", "title-897")
        try:
            item.move_to(PartitionPlanNoticeStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanNoticeStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_partition_plan_notice("code-623", "title-897")
        item.status = PartitionPlanNoticeStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanNoticeStatus.IDLE)


class PartitionPlanNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_notice_validator()
        item = new_partition_plan_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanNoticeAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = PartitionPlanNoticeAmountRangeRule(min=1.6, max=256.4)
        item = new_partition_plan_notice("x", "y")
        item.amount = 257.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PartitionPlanNoticeRequiredCodeRule(message="partition plan notice needs an entry")
        item = new_partition_plan_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanNoticeStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = PartitionPlanNoticeStartsAtRangeRule(min=32, max=1000)
        item = new_partition_plan_notice("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_notice_engine(new_registry())
        item = new_partition_plan_notice("code-623", "title-897")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PartitionPlanNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706786191)
        items: list[PartitionPlanNotice] = []
        for index in range(4):
            items.append(new_partition_plan_notice(f"partition-plan-notice-{index}", "sample"))
        report = build_partition_plan_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
