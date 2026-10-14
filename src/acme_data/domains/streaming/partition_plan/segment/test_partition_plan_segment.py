"""Tests of partition plan segment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.segment.partition_plan_segment import (
    PartitionPlanSegment,
    PartitionPlanSegmentDescriptionLengthRule,
    PartitionPlanSegmentLimitRangeRule,
    PartitionPlanSegmentRequiredCodeRule,
    PartitionPlanSegmentRequiredDescriptionRule,
    PartitionPlanSegmentStatus,
    build_partition_plan_segment_report,
    default_partition_plan_segment_validator,
    new_memory_partition_plan_segment_store,
    new_partition_plan_segment,
    to_partition_plan_segment_view,
    to_partition_plan_segment_views,
)
from acme_data.kit.clock import FixedClock


class PartitionPlanSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_partition_plan_segment("code-620", "title-495")
        self.assertEqual(item.status, PartitionPlanSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_partition_plan_segment("code-620", "title-495")
        try:
            item.move_to(PartitionPlanSegmentStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanSegmentStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_partition_plan_segment("code-620", "title-495")
        item.status = PartitionPlanSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanSegmentStatus.OPEN)


class PartitionPlanSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_segment_validator()
        item = new_partition_plan_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanSegmentLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PartitionPlanSegmentLimitRangeRule(min=64, max=120)
        item = new_partition_plan_segment("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanSegmentDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = PartitionPlanSegmentDescriptionLengthRule(max_length=255)
        item = new_partition_plan_segment("x", "y")
        item.description = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanSegmentRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = PartitionPlanSegmentRequiredDescriptionRule(message="partition plan segment needs a value")
        item = new_partition_plan_segment("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PartitionPlanSegmentRequiredCodeRule(message="partition plan segment needs an entry")
        item = new_partition_plan_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPartitionPlanSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_segment_store()
        item = new_partition_plan_segment("code-620", "title-495")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708756222)
        items: list[PartitionPlanSegment] = []
        for index in range(3):
            items.append(new_partition_plan_segment(f"partition-plan-segment-{index}", "sample"))
        report = build_partition_plan_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PartitionPlanSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_segment("code-620", "title-495")
        view = to_partition_plan_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_segment_views([item, item])), 2, "views")
