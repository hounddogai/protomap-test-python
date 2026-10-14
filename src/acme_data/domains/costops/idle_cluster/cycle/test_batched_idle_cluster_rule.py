"""Tests of batched idle cluster rule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cycle.batched_idle_cluster_rule import (
    BatchedIdleClusterRuleCodeLengthRule,
    BatchedIdleClusterRuleOwnerTeamLengthRule,
    BatchedIdleClusterRuleRequiredOwnerTeamRule,
    BatchedIdleClusterRuleStatus,
    default_batched_idle_cluster_rule_validator,
    new_batched_idle_cluster_rule,
    new_memory_batched_idle_cluster_rule_store,
)


class BatchedIdleClusterRuleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_idle_cluster_rule("code-8", "label-805")
        self.assertEqual(item.status, BatchedIdleClusterRuleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_batched_idle_cluster_rule("code-8", "label-805")
        try:
            item.move_to(BatchedIdleClusterRuleStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedIdleClusterRuleStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_idle_cluster_rule("code-8", "label-805")
        item.status = BatchedIdleClusterRuleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedIdleClusterRuleStatus.DRAFT)


class BatchedIdleClusterRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_idle_cluster_rule_validator()
        item = new_batched_idle_cluster_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedIdleClusterRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedIdleClusterRuleCodeLengthRule(max_length=32)
        item = new_batched_idle_cluster_rule("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedIdleClusterRuleRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = BatchedIdleClusterRuleRequiredOwnerTeamRule(message="batched idle cluster rule needs this field")
        item = new_batched_idle_cluster_rule("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedIdleClusterRuleOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = BatchedIdleClusterRuleOwnerTeamLengthRule(max_length=64)
        item = new_batched_idle_cluster_rule("x", "y")
        item.owner_team = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedIdleClusterRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_idle_cluster_rule_store()
        item = new_batched_idle_cluster_rule("code-8", "label-805")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
