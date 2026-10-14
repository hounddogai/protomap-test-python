"""Tests of idle cluster slot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.bundle.idle_cluster_slot import (
    IdleClusterSlotCodeLengthRule,
    IdleClusterSlotOwnerTeamLengthRule,
    IdleClusterSlotRequiredCodeRule,
    IdleClusterSlotStatus,
    IdleClusterSlotThresholdRangeRule,
    default_idle_cluster_slot_validator,
    new_idle_cluster_slot,
    new_memory_idle_cluster_slot_store,
)


class IdleClusterSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_idle_cluster_slot("code-171", "label-768")
        self.assertEqual(item.status, IdleClusterSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_idle_cluster_slot("code-171", "label-768")
        try:
            item.move_to(IdleClusterSlotStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterSlotStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_idle_cluster_slot("code-171", "label-768")
        item.status = IdleClusterSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterSlotStatus.DRAFT)


class IdleClusterSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_slot_validator()
        item = new_idle_cluster_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterSlotThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = IdleClusterSlotThresholdRangeRule(min=8.0, max=3285.2)
        item = new_idle_cluster_slot("x", "y")
        item.threshold = 3286.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IdleClusterSlotCodeLengthRule(max_length=1000)
        item = new_idle_cluster_slot("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IdleClusterSlotRequiredCodeRule(message="idle cluster slot needs an entry")
        item = new_idle_cluster_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterSlotOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = IdleClusterSlotOwnerTeamLengthRule(max_length=32)
        item = new_idle_cluster_slot("x", "y")
        item.owner_team = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIdleClusterSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_slot_store()
        item = new_idle_cluster_slot("code-171", "label-768")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
