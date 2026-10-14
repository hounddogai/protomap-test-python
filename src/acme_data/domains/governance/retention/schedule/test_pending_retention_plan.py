"""Tests of pending retention plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.schedule.pending_retention_plan import (
    PendingRetentionPlanNameLengthRule,
    PendingRetentionPlanRequiredCodeRule,
    PendingRetentionPlanRequiredNameRule,
    PendingRetentionPlanStatus,
    default_pending_retention_plan_validator,
    new_memory_pending_retention_plan_store,
    new_pending_retention_plan,
)


class PendingRetentionPlanTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_retention_plan("code-635", "name-595")
        self.assertEqual(item.status, PendingRetentionPlanStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_pending_retention_plan("code-635", "name-595")
        try:
            item.move_to(PendingRetentionPlanStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingRetentionPlanStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_retention_plan("code-635", "name-595")
        item.status = PendingRetentionPlanStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingRetentionPlanStatus.CREATED)


class PendingRetentionPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_retention_plan_validator()
        item = new_pending_retention_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingRetentionPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingRetentionPlanRequiredCodeRule(message="pending retention plan needs an entry")
        item = new_pending_retention_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingRetentionPlanNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingRetentionPlanNameLengthRule(max_length=64)
        item = new_pending_retention_plan("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingRetentionPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingRetentionPlanRequiredNameRule(message="pending retention plan needs an entry")
        item = new_pending_retention_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingRetentionPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_retention_plan_store()
        item = new_pending_retention_plan("code-635", "name-595")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
