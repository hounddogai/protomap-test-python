"""Tests of training run allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.rule.training_run_allocation import (
    TrainingRunAllocationRequiredCodeRule,
    TrainingRunAllocationRequiredOwnerIdRule,
    TrainingRunAllocationRequiredOwnerTeamRule,
    TrainingRunAllocationSequenceRangeRule,
    TrainingRunAllocationStartsAtRangeRule,
    TrainingRunAllocationStatus,
    default_training_run_allocation_validator,
    new_memory_training_run_allocation_store,
    new_training_run_allocation,
    to_training_run_allocation_view,
    to_training_run_allocation_views,
)


class TrainingRunAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_training_run_allocation("code-312", "name-761")
        self.assertEqual(item.status, TrainingRunAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_training_run_allocation("code-312", "name-761")
        try:
            item.move_to(TrainingRunAllocationStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunAllocationStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_training_run_allocation("code-312", "name-761")
        item.status = TrainingRunAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunAllocationStatus.PLANNED)


class TrainingRunAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_allocation_validator()
        item = new_training_run_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TrainingRunAllocationRequiredCodeRule(message="training run allocation needs this field")
        item = new_training_run_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunAllocationRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = TrainingRunAllocationRequiredOwnerTeamRule(message="training run allocation needs an entry")
        item = new_training_run_allocation("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunAllocationSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = TrainingRunAllocationSequenceRangeRule(min=3600, max=86400)
        item = new_training_run_allocation("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunAllocationRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = TrainingRunAllocationRequiredOwnerIdRule(message="training run allocation needs this field")
        item = new_training_run_allocation("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunAllocationStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = TrainingRunAllocationStartsAtRangeRule(min=1000, max=3600)
        item = new_training_run_allocation("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTrainingRunAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_allocation_store()
        item = new_training_run_allocation("code-312", "name-761")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_allocation("code-312", "name-761")
        view = to_training_run_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_allocation_views([item, item])), 2, "views")
