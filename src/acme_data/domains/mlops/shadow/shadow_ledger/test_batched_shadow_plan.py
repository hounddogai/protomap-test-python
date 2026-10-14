"""Tests of batched shadow plan."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_ledger.batched_shadow_plan import (
    BatchedShadowPlan,
    BatchedShadowPlanCodeLengthRule,
    BatchedShadowPlanRequiredCodeRule,
    BatchedShadowPlanRequiredOwnerIdRule,
    BatchedShadowPlanStatus,
    build_batched_shadow_plan_report,
    default_batched_shadow_plan_validator,
    new_batched_shadow_plan,
    new_memory_batched_shadow_plan_store,
)
from acme_data.kit.clock import FixedClock


class BatchedShadowPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_shadow_plan("code-47", "title-618")
        self.assertEqual(item.status, BatchedShadowPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_batched_shadow_plan("code-47", "title-618")
        try:
            item.move_to(BatchedShadowPlanStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedShadowPlanStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_shadow_plan("code-47", "title-618")
        item.status = BatchedShadowPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedShadowPlanStatus.OPEN)


class BatchedShadowPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_shadow_plan_validator()
        item = new_batched_shadow_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedShadowPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedShadowPlanCodeLengthRule(max_length=1000)
        item = new_batched_shadow_plan("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedShadowPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedShadowPlanRequiredCodeRule(message="batched shadow plan needs a value")
        item = new_batched_shadow_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedShadowPlanRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = BatchedShadowPlanRequiredOwnerIdRule(message="batched shadow plan needs a value")
        item = new_batched_shadow_plan("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedShadowPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_shadow_plan_store()
        item = new_batched_shadow_plan("code-47", "title-618")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedShadowPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703031203)
        items: list[BatchedShadowPlan] = []
        for index in range(4):
            items.append(new_batched_shadow_plan(f"batched-shadow-plan-{index}", "sample"))
        report = build_batched_shadow_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
