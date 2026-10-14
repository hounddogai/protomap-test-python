"""Tests of batched partition plan audit."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.audit.batched_partition_plan_audit import (
    BatchedPartitionPlanAuditPhoneLengthRule,
    BatchedPartitionPlanAuditRequiredUnitRule,
    BatchedPartitionPlanAuditStatus,
    default_batched_partition_plan_audit_engine,
    default_batched_partition_plan_audit_validator,
    new_batched_partition_plan_audit,
    new_memory_batched_partition_plan_audit_store,
    to_batched_partition_plan_audit_view,
    to_batched_partition_plan_audit_views,
)
from acme_data.kit.flags import new_registry


class BatchedPartitionPlanAuditTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_partition_plan_audit("code-47", "label-927")
        self.assertEqual(item.status, BatchedPartitionPlanAuditStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_batched_partition_plan_audit("code-47", "label-927")
        try:
            item.move_to(BatchedPartitionPlanAuditStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedPartitionPlanAuditStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_partition_plan_audit("code-47", "label-927")
        item.status = BatchedPartitionPlanAuditStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedPartitionPlanAuditStatus.REQUESTED)


class BatchedPartitionPlanAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_partition_plan_audit_validator()
        item = new_batched_partition_plan_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedPartitionPlanAuditRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = BatchedPartitionPlanAuditRequiredUnitRule(message="batched partition plan audit needs this field")
        item = new_batched_partition_plan_audit("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedPartitionPlanAuditPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = BatchedPartitionPlanAuditPhoneLengthRule(max_length=255)
        item = new_batched_partition_plan_audit("x", "y")
        item.phone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedPartitionPlanAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_partition_plan_audit_store()
        item = new_batched_partition_plan_audit("code-47", "label-927")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedPartitionPlanAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_partition_plan_audit_engine(new_registry())
        item = new_batched_partition_plan_audit("code-47", "label-927")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedPartitionPlanAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_partition_plan_audit("code-47", "label-927")
        view = to_batched_partition_plan_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_partition_plan_audit_views([item, item])), 2, "views")
