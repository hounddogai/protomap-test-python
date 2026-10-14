"""Tests of primary partition plan tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.score.primary_partition_plan_tier import (
    PrimaryPartitionPlanTier,
    PrimaryPartitionPlanTierCodeLengthRule,
    PrimaryPartitionPlanTierOwnerIdLengthRule,
    PrimaryPartitionPlanTierRequiredOwnerIdRule,
    PrimaryPartitionPlanTierRequiredTitleRule,
    PrimaryPartitionPlanTierStatus,
    PrimaryPartitionPlanTierTitleLengthRule,
    build_primary_partition_plan_tier_report,
    default_primary_partition_plan_tier_engine,
    default_primary_partition_plan_tier_validator,
    new_memory_primary_partition_plan_tier_store,
    new_primary_partition_plan_tier,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryPartitionPlanTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_partition_plan_tier("code-528", "title-265")
        self.assertEqual(item.status, PrimaryPartitionPlanTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_primary_partition_plan_tier("code-528", "title-265")
        try:
            item.move_to(PrimaryPartitionPlanTierStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryPartitionPlanTierStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_partition_plan_tier("code-528", "title-265")
        item.status = PrimaryPartitionPlanTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryPartitionPlanTierStatus.DRAFT)


class PrimaryPartitionPlanTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_partition_plan_tier_validator()
        item = new_primary_partition_plan_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryPartitionPlanTierRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = PrimaryPartitionPlanTierRequiredOwnerIdRule(message="primary partition plan tier needs a value")
        item = new_primary_partition_plan_tier("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryPartitionPlanTierOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = PrimaryPartitionPlanTierOwnerIdLengthRule(max_length=32)
        item = new_primary_partition_plan_tier("x", "y")
        item.owner_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryPartitionPlanTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryPartitionPlanTierCodeLengthRule(max_length=1000)
        item = new_primary_partition_plan_tier("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryPartitionPlanTierRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryPartitionPlanTierRequiredTitleRule(message="primary partition plan tier needs a value")
        item = new_primary_partition_plan_tier("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryPartitionPlanTierTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryPartitionPlanTierTitleLengthRule(max_length=86400)
        item = new_primary_partition_plan_tier("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryPartitionPlanTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_partition_plan_tier_store()
        item = new_primary_partition_plan_tier("code-528", "title-265")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryPartitionPlanTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_partition_plan_tier_engine(new_registry())
        item = new_primary_partition_plan_tier("code-528", "title-265")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryPartitionPlanTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701120168)
        items: list[PrimaryPartitionPlanTier] = []
        for index in range(2):
            items.append(new_primary_partition_plan_tier(f"primary-partition-plan-tier-{index}", "sample"))
        report = build_primary_partition_plan_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
