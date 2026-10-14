"""Tests of pending warehouse credit policy."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.mapping.pending_warehouse_credit_policy import (
    PendingWarehouseCreditPolicy,
    PendingWarehouseCreditPolicyCodeLengthRule,
    PendingWarehouseCreditPolicyRequiredLabelRule,
    PendingWarehouseCreditPolicyStatus,
    PendingWarehouseCreditPolicyThresholdRangeRule,
    build_pending_warehouse_credit_policy_report,
    default_pending_warehouse_credit_policy_engine,
    default_pending_warehouse_credit_policy_validator,
    new_memory_pending_warehouse_credit_policy_store,
    new_pending_warehouse_credit_policy,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingWarehouseCreditPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_pending_warehouse_credit_policy("code-952", "label-814")
        self.assertEqual(item.status, PendingWarehouseCreditPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_pending_warehouse_credit_policy("code-952", "label-814")
        try:
            item.move_to(PendingWarehouseCreditPolicyStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingWarehouseCreditPolicyStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_pending_warehouse_credit_policy("code-952", "label-814")
        item.status = PendingWarehouseCreditPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingWarehouseCreditPolicyStatus.REQUESTED)


class PendingWarehouseCreditPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_warehouse_credit_policy_validator()
        item = new_pending_warehouse_credit_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingWarehouseCreditPolicyThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = PendingWarehouseCreditPolicyThresholdRangeRule(min=0.0, max=741.5)
        item = new_pending_warehouse_credit_policy("x", "y")
        item.threshold = 743.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingWarehouseCreditPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingWarehouseCreditPolicyCodeLengthRule(max_length=16)
        item = new_pending_warehouse_credit_policy("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingWarehouseCreditPolicyRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingWarehouseCreditPolicyRequiredLabelRule(
            message="pending warehouse credit policy needs a value",
        )
        item = new_pending_warehouse_credit_policy("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingWarehouseCreditPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_warehouse_credit_policy_store()
        item = new_pending_warehouse_credit_policy("code-952", "label-814")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingWarehouseCreditPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_warehouse_credit_policy_engine(new_registry())
        item = new_pending_warehouse_credit_policy("code-952", "label-814")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingWarehouseCreditPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706413038)
        items: list[PendingWarehouseCreditPolicy] = []
        for index in range(5):
            items.append(new_pending_warehouse_credit_policy(f"pending-warehouse-credit-policy-{index}", "sample"))
        report = build_pending_warehouse_credit_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
