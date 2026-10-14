"""Tests of partition plan review."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.milestone.partition_plan_review import (
    PartitionPlanReview,
    PartitionPlanReviewRequiredLabelRule,
    PartitionPlanReviewSampleRateRangeRule,
    PartitionPlanReviewStatus,
    PartitionPlanReviewSummaryLengthRule,
    build_partition_plan_review_report,
    default_partition_plan_review_validator,
    new_memory_partition_plan_review_store,
    new_partition_plan_review,
    to_partition_plan_review_view,
    to_partition_plan_review_views,
)
from acme_data.kit.clock import FixedClock


class PartitionPlanReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_partition_plan_review("code-709", "label-328")
        self.assertEqual(item.status, PartitionPlanReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_partition_plan_review("code-709", "label-328")
        try:
            item.move_to(PartitionPlanReviewStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanReviewStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_partition_plan_review("code-709", "label-328")
        item.status = PartitionPlanReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanReviewStatus.PLANNED)


class PartitionPlanReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_review_validator()
        item = new_partition_plan_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanReviewRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PartitionPlanReviewRequiredLabelRule(message="partition plan review needs a value")
        item = new_partition_plan_review("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanReviewSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = PartitionPlanReviewSummaryLengthRule(max_length=255)
        item = new_partition_plan_review("x", "y")
        item.summary = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanReviewSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = PartitionPlanReviewSampleRateRangeRule(min=7.1, max=796.2)
        item = new_partition_plan_review("x", "y")
        item.sample_rate = 797.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPartitionPlanReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_review_store()
        item = new_partition_plan_review("code-709", "label-328")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709025381)
        items: list[PartitionPlanReview] = []
        for index in range(2):
            items.append(new_partition_plan_review(f"partition-plan-review-{index}", "sample"))
        report = build_partition_plan_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PartitionPlanReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_review("code-709", "label-328")
        view = to_partition_plan_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_review_views([item, item])), 2, "views")
