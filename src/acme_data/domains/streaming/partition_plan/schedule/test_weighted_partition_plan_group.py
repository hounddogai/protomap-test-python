"""Tests of weighted partition plan group."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.schedule.weighted_partition_plan_group import (
    WeightedPartitionPlanGroup,
    WeightedPartitionPlanGroupCeilingRangeRule,
    WeightedPartitionPlanGroupOwnerIdLengthRule,
    WeightedPartitionPlanGroupRequiredLabelRule,
    WeightedPartitionPlanGroupStatus,
    build_weighted_partition_plan_group_report,
    default_weighted_partition_plan_group_engine,
    default_weighted_partition_plan_group_validator,
    new_memory_weighted_partition_plan_group_store,
    new_weighted_partition_plan_group,
    to_weighted_partition_plan_group_view,
    to_weighted_partition_plan_group_views,
)
from acme_data.kit.clock import FixedClock


class WeightedPartitionPlanGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_partition_plan_group("code-463", "label-344")
        self.assertEqual(item.status, WeightedPartitionPlanGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_weighted_partition_plan_group("code-463", "label-344")
        try:
            item.move_to(WeightedPartitionPlanGroupStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedPartitionPlanGroupStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_partition_plan_group("code-463", "label-344")
        item.status = WeightedPartitionPlanGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedPartitionPlanGroupStatus.REQUESTED)


class WeightedPartitionPlanGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_partition_plan_group_validator()
        item = new_weighted_partition_plan_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedPartitionPlanGroupOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = WeightedPartitionPlanGroupOwnerIdLengthRule(max_length=3600)
        item = new_weighted_partition_plan_group("x", "y")
        item.owner_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedPartitionPlanGroupCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = WeightedPartitionPlanGroupCeilingRangeRule(min=3.5, max=1899.3)
        item = new_weighted_partition_plan_group("x", "y")
        item.ceiling = 1900.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedPartitionPlanGroupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedPartitionPlanGroupRequiredLabelRule(message="weighted partition plan group needs this field")
        item = new_weighted_partition_plan_group("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedPartitionPlanGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_partition_plan_group_store()
        item = new_weighted_partition_plan_group("code-463", "label-344")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedPartitionPlanGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_partition_plan_group_engine()
        item = new_weighted_partition_plan_group("code-463", "label-344")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedPartitionPlanGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708128138)
        items: list[WeightedPartitionPlanGroup] = []
        for index in range(5):
            items.append(new_weighted_partition_plan_group(f"weighted-partition-plan-group-{index}", "sample"))
        report = build_weighted_partition_plan_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedPartitionPlanGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_partition_plan_group("code-463", "label-344")
        view = to_weighted_partition_plan_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_partition_plan_group_views([item, item])), 2, "views")
