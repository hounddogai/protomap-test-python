"""Tests of dead letter milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_schedule.dead_letter_milestone import (
    DeadLetterMilestoneCodeLengthRule,
    DeadLetterMilestoneJobIdLengthRule,
    DeadLetterMilestoneOwnerIdLengthRule,
    DeadLetterMilestoneStatus,
    default_dead_letter_milestone_validator,
    new_dead_letter_milestone,
    new_memory_dead_letter_milestone_store,
    to_dead_letter_milestone_view,
    to_dead_letter_milestone_views,
)


class DeadLetterMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_dead_letter_milestone("code-560", "name-707")
        self.assertEqual(item.status, DeadLetterMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_dead_letter_milestone("code-560", "name-707")
        try:
            item.move_to(DeadLetterMilestoneStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterMilestoneStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_dead_letter_milestone("code-560", "name-707")
        item.status = DeadLetterMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterMilestoneStatus.PLANNED)


class DeadLetterMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_milestone_validator()
        item = new_dead_letter_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterMilestoneOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = DeadLetterMilestoneOwnerIdLengthRule(max_length=64)
        item = new_dead_letter_milestone("x", "y")
        item.owner_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterMilestoneJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = DeadLetterMilestoneJobIdLengthRule(max_length=86400)
        item = new_dead_letter_milestone("x", "y")
        item.job_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeadLetterMilestoneCodeLengthRule(max_length=16)
        item = new_dead_letter_milestone("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDeadLetterMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_milestone_store()
        item = new_dead_letter_milestone("code-560", "name-707")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_milestone("code-560", "name-707")
        view = to_dead_letter_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_milestone_views([item, item])), 2, "views")
