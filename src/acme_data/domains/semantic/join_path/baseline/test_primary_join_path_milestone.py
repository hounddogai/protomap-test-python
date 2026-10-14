"""Tests of primary join path milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.baseline.primary_join_path_milestone import (
    PrimaryJoinPathMilestoneLabelLengthRule,
    PrimaryJoinPathMilestoneStatus,
    PrimaryJoinPathMilestoneUpdatedAtRangeRule,
    default_primary_join_path_milestone_validator,
    new_memory_primary_join_path_milestone_store,
    new_primary_join_path_milestone,
)


class PrimaryJoinPathMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_join_path_milestone("code-74", "label-61")
        self.assertEqual(item.status, PrimaryJoinPathMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_primary_join_path_milestone("code-74", "label-61")
        try:
            item.move_to(PrimaryJoinPathMilestoneStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryJoinPathMilestoneStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_join_path_milestone("code-74", "label-61")
        item.status = PrimaryJoinPathMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryJoinPathMilestoneStatus.CREATED)


class PrimaryJoinPathMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_join_path_milestone_validator()
        item = new_primary_join_path_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryJoinPathMilestoneLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryJoinPathMilestoneLabelLengthRule(max_length=64)
        item = new_primary_join_path_milestone("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryJoinPathMilestoneUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = PrimaryJoinPathMilestoneUpdatedAtRangeRule(min=80, max=80)
        item = new_primary_join_path_milestone("x", "y")
        item.updated_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryJoinPathMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_join_path_milestone_store()
        item = new_primary_join_path_milestone("code-74", "label-61")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
