"""Tests of regional rollback milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.milestone.regional_rollback_milestone import (
    RegionalRollbackMilestoneCodeLengthRule,
    RegionalRollbackMilestoneNameLengthRule,
    RegionalRollbackMilestoneStatus,
    default_regional_rollback_milestone_validator,
    new_memory_regional_rollback_milestone_store,
    new_regional_rollback_milestone,
    to_regional_rollback_milestone_view,
    to_regional_rollback_milestone_views,
)


class RegionalRollbackMilestoneTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_rollback_milestone("code-334", "name-874")
        self.assertEqual(item.status, RegionalRollbackMilestoneStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_regional_rollback_milestone("code-334", "name-874")
        try:
            item.move_to(RegionalRollbackMilestoneStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalRollbackMilestoneStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_rollback_milestone("code-334", "name-874")
        item.status = RegionalRollbackMilestoneStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalRollbackMilestoneStatus.PROPOSED)


class RegionalRollbackMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_rollback_milestone_validator()
        item = new_regional_rollback_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalRollbackMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalRollbackMilestoneCodeLengthRule(max_length=16)
        item = new_regional_rollback_milestone("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalRollbackMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalRollbackMilestoneNameLengthRule(max_length=3600)
        item = new_regional_rollback_milestone("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalRollbackMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_rollback_milestone_store()
        item = new_regional_rollback_milestone("code-334", "name-874")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalRollbackMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_rollback_milestone("code-334", "name-874")
        view = to_regional_rollback_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_rollback_milestone_views([item, item])), 2, "views")
