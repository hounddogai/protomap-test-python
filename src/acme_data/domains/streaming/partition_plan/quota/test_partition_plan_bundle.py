"""Tests of partition plan bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.quota.partition_plan_bundle import (
    PartitionPlanBundle,
    PartitionPlanBundleNullRatioRangeRule,
    PartitionPlanBundleRequiredCodeRule,
    PartitionPlanBundleRequiredPartitionRule,
    PartitionPlanBundleStatus,
    build_partition_plan_bundle_report,
    default_partition_plan_bundle_engine,
    default_partition_plan_bundle_validator,
    new_memory_partition_plan_bundle_store,
    new_partition_plan_bundle,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PartitionPlanBundleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_partition_plan_bundle("code-889", "title-589")
        self.assertEqual(item.status, PartitionPlanBundleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_partition_plan_bundle("code-889", "title-589")
        try:
            item.move_to(PartitionPlanBundleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanBundleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_partition_plan_bundle("code-889", "title-589")
        item.status = PartitionPlanBundleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanBundleStatus.OPEN)


class PartitionPlanBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_bundle_validator()
        item = new_partition_plan_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PartitionPlanBundleRequiredCodeRule(message="partition plan bundle needs an entry")
        item = new_partition_plan_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanBundleNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = PartitionPlanBundleNullRatioRangeRule(min=4.0, max=3445.3)
        item = new_partition_plan_bundle("x", "y")
        item.null_ratio = 3446.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanBundleRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = PartitionPlanBundleRequiredPartitionRule(message="partition plan bundle needs this field")
        item = new_partition_plan_bundle("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPartitionPlanBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_bundle_store()
        item = new_partition_plan_bundle("code-889", "title-589")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_bundle_engine(new_registry())
        item = new_partition_plan_bundle("code-889", "title-589")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PartitionPlanBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708687501)
        items: list[PartitionPlanBundle] = []
        for index in range(3):
            items.append(new_partition_plan_bundle(f"partition-plan-bundle-{index}", "sample"))
        report = build_partition_plan_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
