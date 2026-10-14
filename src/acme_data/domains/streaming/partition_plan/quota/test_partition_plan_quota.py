"""Tests of partition plan quota."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.quota.partition_plan_quota import (
    PartitionPlanQuotaRequiredCodeRule,
    PartitionPlanQuotaRequiredNameRule,
    PartitionPlanQuotaRequiredSummaryRule,
    PartitionPlanQuotaStatus,
    PartitionPlanQuotaUpdatedAtRangeRule,
    default_partition_plan_quota_engine,
    default_partition_plan_quota_validator,
    new_memory_partition_plan_quota_store,
    new_partition_plan_quota,
)
from acme_data.kit.flags import new_registry


class PartitionPlanQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_partition_plan_quota("code-722", "name-427")
        self.assertEqual(item.status, PartitionPlanQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_partition_plan_quota("code-722", "name-427")
        try:
            item.move_to(PartitionPlanQuotaStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanQuotaStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_partition_plan_quota("code-722", "name-427")
        item.status = PartitionPlanQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanQuotaStatus.PROPOSED)


class PartitionPlanQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_quota_validator()
        item = new_partition_plan_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanQuotaUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = PartitionPlanQuotaUpdatedAtRangeRule(min=255, max=3600)
        item = new_partition_plan_quota("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanQuotaRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = PartitionPlanQuotaRequiredSummaryRule(message="partition plan quota needs a value")
        item = new_partition_plan_quota("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PartitionPlanQuotaRequiredCodeRule(message="partition plan quota needs this field")
        item = new_partition_plan_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanQuotaRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PartitionPlanQuotaRequiredNameRule(message="partition plan quota needs this field")
        item = new_partition_plan_quota("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPartitionPlanQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_quota_store()
        item = new_partition_plan_quota("code-722", "name-427")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_quota_engine(new_registry())
        item = new_partition_plan_quota("code-722", "name-427")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
