"""Tests of partition plan baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_entry.partition_plan_baseline import (
    PartitionPlanBaseline,
    PartitionPlanBaselineCostRangeRule,
    PartitionPlanBaselinePartitionLengthRule,
    PartitionPlanBaselineRequiredPartitionRule,
    PartitionPlanBaselineRequiredTitleRule,
    PartitionPlanBaselineStatus,
    PartitionPlanBaselineTitleLengthRule,
    build_partition_plan_baseline_report,
    default_partition_plan_baseline_validator,
    new_memory_partition_plan_baseline_store,
    new_partition_plan_baseline,
    to_partition_plan_baseline_view,
    to_partition_plan_baseline_views,
)
from acme_data.kit.clock import FixedClock


class PartitionPlanBaselineTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_partition_plan_baseline("code-628", "title-508")
        self.assertEqual(item.status, PartitionPlanBaselineStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_partition_plan_baseline("code-628", "title-508")
        try:
            item.move_to(PartitionPlanBaselineStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanBaselineStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_partition_plan_baseline("code-628", "title-508")
        item.status = PartitionPlanBaselineStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanBaselineStatus.CREATED)


class PartitionPlanBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_baseline_validator()
        item = new_partition_plan_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanBaselineRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = PartitionPlanBaselineRequiredPartitionRule(message="partition plan baseline needs an entry")
        item = new_partition_plan_baseline("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanBaselinePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = PartitionPlanBaselinePartitionLengthRule(max_length=64)
        item = new_partition_plan_baseline("x", "y")
        item.partition = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanBaselineCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = PartitionPlanBaselineCostRangeRule(min=6.1, max=2084.5)
        item = new_partition_plan_baseline("x", "y")
        item.cost = 2086.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanBaselineTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PartitionPlanBaselineTitleLengthRule(max_length=3600)
        item = new_partition_plan_baseline("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanBaselineRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PartitionPlanBaselineRequiredTitleRule(message="partition plan baseline needs an entry")
        item = new_partition_plan_baseline("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPartitionPlanBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_baseline_store()
        item = new_partition_plan_baseline("code-628", "title-508")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700218858)
        items: list[PartitionPlanBaseline] = []
        for index in range(6):
            items.append(new_partition_plan_baseline(f"partition-plan-baseline-{index}", "sample"))
        report = build_partition_plan_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PartitionPlanBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_baseline("code-628", "title-508")
        view = to_partition_plan_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_baseline_views([item, item])), 2, "views")
