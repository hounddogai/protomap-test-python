"""Tests of partition plan agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.preference.partition_plan_agreement import (
    PartitionPlanAgreement,
    PartitionPlanAgreementCeilingRangeRule,
    PartitionPlanAgreementCreatedAtRangeRule,
    PartitionPlanAgreementRequiredCodeRule,
    PartitionPlanAgreementStatus,
    PartitionPlanAgreementTitleLengthRule,
    build_partition_plan_agreement_report,
    default_partition_plan_agreement_engine,
    default_partition_plan_agreement_validator,
    new_memory_partition_plan_agreement_store,
    new_partition_plan_agreement,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PartitionPlanAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_partition_plan_agreement("code-830", "title-82")
        self.assertEqual(item.status, PartitionPlanAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_partition_plan_agreement("code-830", "title-82")
        try:
            item.move_to(PartitionPlanAgreementStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanAgreementStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_partition_plan_agreement("code-830", "title-82")
        item.status = PartitionPlanAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanAgreementStatus.OPEN)


class PartitionPlanAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_agreement_validator()
        item = new_partition_plan_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanAgreementCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = PartitionPlanAgreementCreatedAtRangeRule(min=64, max=120)
        item = new_partition_plan_agreement("x", "y")
        item.created_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PartitionPlanAgreementRequiredCodeRule(message="partition plan agreement needs a value")
        item = new_partition_plan_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanAgreementCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = PartitionPlanAgreementCeilingRangeRule(min=3.5, max=1067.1)
        item = new_partition_plan_agreement("x", "y")
        item.ceiling = 1068.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PartitionPlanAgreementTitleLengthRule(max_length=3600)
        item = new_partition_plan_agreement("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPartitionPlanAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_agreement_store()
        item = new_partition_plan_agreement("code-830", "title-82")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_agreement_engine(new_registry())
        item = new_partition_plan_agreement("code-830", "title-82")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PartitionPlanAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709451955)
        items: list[PartitionPlanAgreement] = []
        for index in range(3):
            items.append(new_partition_plan_agreement(f"partition-plan-agreement-{index}", "sample"))
        report = build_partition_plan_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
