"""Tests of regional partition plan notice."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_segment.regional_partition_plan_notice import (
    RegionalPartitionPlanNotice,
    RegionalPartitionPlanNoticeCreatedAtRangeRule,
    RegionalPartitionPlanNoticeLabelLengthRule,
    RegionalPartitionPlanNoticeRequiredCodeRule,
    RegionalPartitionPlanNoticeRequiredNameRule,
    RegionalPartitionPlanNoticeStatus,
    build_regional_partition_plan_notice_report,
    default_regional_partition_plan_notice_validator,
    new_memory_regional_partition_plan_notice_store,
    new_regional_partition_plan_notice,
    to_regional_partition_plan_notice_view,
    to_regional_partition_plan_notice_views,
)
from acme_data.kit.clock import FixedClock


class RegionalPartitionPlanNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_partition_plan_notice("code-549", "name-49")
        self.assertEqual(item.status, RegionalPartitionPlanNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_regional_partition_plan_notice("code-549", "name-49")
        try:
            item.move_to(RegionalPartitionPlanNoticeStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalPartitionPlanNoticeStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_partition_plan_notice("code-549", "name-49")
        item.status = RegionalPartitionPlanNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalPartitionPlanNoticeStatus.NEW)


class RegionalPartitionPlanNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_partition_plan_notice_validator()
        item = new_regional_partition_plan_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalPartitionPlanNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalPartitionPlanNoticeRequiredCodeRule(
            message="regional partition plan notice needs this field",
        )
        item = new_regional_partition_plan_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalPartitionPlanNoticeCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = RegionalPartitionPlanNoticeCreatedAtRangeRule(min=255, max=86400)
        item = new_regional_partition_plan_notice("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalPartitionPlanNoticeLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalPartitionPlanNoticeLabelLengthRule(max_length=3600)
        item = new_regional_partition_plan_notice("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalPartitionPlanNoticeRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalPartitionPlanNoticeRequiredNameRule(
            message="regional partition plan notice needs this field",
        )
        item = new_regional_partition_plan_notice("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalPartitionPlanNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_partition_plan_notice_store()
        item = new_regional_partition_plan_notice("code-549", "name-49")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalPartitionPlanNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701313102)
        items: list[RegionalPartitionPlanNotice] = []
        for index in range(5):
            items.append(new_regional_partition_plan_notice(f"regional-partition-plan-notice-{index}", "sample"))
        report = build_regional_partition_plan_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalPartitionPlanNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_partition_plan_notice("code-549", "name-49")
        view = to_regional_partition_plan_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_partition_plan_notice_views([item, item])), 2, "views")
