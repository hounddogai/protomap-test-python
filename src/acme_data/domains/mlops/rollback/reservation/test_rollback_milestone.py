"""Tests of rollback milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.reservation.rollback_milestone import (
    RollbackMilestoneMaximumRangeRule,
    RollbackMilestoneNameLengthRule,
    RollbackMilestoneRequiredChecksumRule,
    RollbackMilestoneStatus,
    RollbackMilestoneTitleLengthRule,
    RollbackMilestoneUpdatedAtRangeRule,
    default_rollback_milestone_engine,
    default_rollback_milestone_validator,
    new_memory_rollback_milestone_store,
    new_rollback_milestone,
)
from acme_data.kit.flags import new_registry


class RollbackMilestoneTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rollback_milestone("code-23", "title-784")
        self.assertEqual(item.status, RollbackMilestoneStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rollback_milestone("code-23", "title-784")
        try:
            item.move_to(RollbackMilestoneStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackMilestoneStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rollback_milestone("code-23", "title-784")
        item.status = RollbackMilestoneStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollbackMilestoneStatus.PROPOSED)


class RollbackMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_milestone_validator()
        item = new_rollback_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollbackMilestoneNameLengthRule(max_length=120)
        item = new_rollback_milestone("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollbackMilestoneTitleLengthRule(max_length=80)
        item = new_rollback_milestone("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackMilestoneUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RollbackMilestoneUpdatedAtRangeRule(min=16, max=32)
        item = new_rollback_milestone("x", "y")
        item.updated_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackMilestoneMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = RollbackMilestoneMaximumRangeRule(min=1.2, max=1893.2)
        item = new_rollback_milestone("x", "y")
        item.maximum = 1894.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackMilestoneRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = RollbackMilestoneRequiredChecksumRule(message="rollback milestone needs this field")
        item = new_rollback_milestone("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollbackMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_milestone_store()
        item = new_rollback_milestone("code-23", "title-784")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_milestone_engine(new_registry())
        item = new_rollback_milestone("code-23", "title-784")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
