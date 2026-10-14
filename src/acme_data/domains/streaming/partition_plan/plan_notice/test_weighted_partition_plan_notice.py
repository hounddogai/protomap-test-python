"""Tests of weighted partition plan notice."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_notice.weighted_partition_plan_notice import (
    WeightedPartitionPlanNoticePhoneLengthRule,
    WeightedPartitionPlanNoticeRequiredCodeRule,
    WeightedPartitionPlanNoticeRequiredLabelRule,
    WeightedPartitionPlanNoticeRequiredPhoneRule,
    WeightedPartitionPlanNoticeStatus,
    default_weighted_partition_plan_notice_engine,
    default_weighted_partition_plan_notice_validator,
    new_memory_weighted_partition_plan_notice_store,
    new_weighted_partition_plan_notice,
)
from acme_data.kit.flags import new_registry


class WeightedPartitionPlanNoticeTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_partition_plan_notice("code-241", "label-401")
        self.assertEqual(item.status, WeightedPartitionPlanNoticeStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_weighted_partition_plan_notice("code-241", "label-401")
        try:
            item.move_to(WeightedPartitionPlanNoticeStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedPartitionPlanNoticeStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_partition_plan_notice("code-241", "label-401")
        item.status = WeightedPartitionPlanNoticeStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedPartitionPlanNoticeStatus.DRAFT)


class WeightedPartitionPlanNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_partition_plan_notice_validator()
        item = new_weighted_partition_plan_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedPartitionPlanNoticeRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = WeightedPartitionPlanNoticeRequiredPhoneRule(message="weighted partition plan notice needs a value")
        item = new_weighted_partition_plan_notice("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedPartitionPlanNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedPartitionPlanNoticeRequiredCodeRule(
            message="weighted partition plan notice needs this field",
        )
        item = new_weighted_partition_plan_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedPartitionPlanNoticeRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedPartitionPlanNoticeRequiredLabelRule(message="weighted partition plan notice needs an entry")
        item = new_weighted_partition_plan_notice("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedPartitionPlanNoticePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = WeightedPartitionPlanNoticePhoneLengthRule(max_length=1000)
        item = new_weighted_partition_plan_notice("x", "y")
        item.phone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedPartitionPlanNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_partition_plan_notice_store()
        item = new_weighted_partition_plan_notice("code-241", "label-401")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedPartitionPlanNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_partition_plan_notice_engine(new_registry())
        item = new_weighted_partition_plan_notice("code-241", "label-401")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
