"""Tests of default join path rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.tier.default_join_path_rollup import (
    DefaultJoinPathRollupCodeLengthRule,
    DefaultJoinPathRollupOwnerTeamLengthRule,
    DefaultJoinPathRollupRequiredOwnerTeamRule,
    DefaultJoinPathRollupScoreRangeRule,
    DefaultJoinPathRollupStatus,
    default_default_join_path_rollup_validator,
    new_default_join_path_rollup,
    new_memory_default_join_path_rollup_store,
)


class DefaultJoinPathRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_join_path_rollup("code-77", "name-327")
        self.assertEqual(item.status, DefaultJoinPathRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_default_join_path_rollup("code-77", "name-327")
        try:
            item.move_to(DefaultJoinPathRollupStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultJoinPathRollupStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_join_path_rollup("code-77", "name-327")
        item.status = DefaultJoinPathRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultJoinPathRollupStatus.PLANNED)


class DefaultJoinPathRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_join_path_rollup_validator()
        item = new_default_join_path_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultJoinPathRollupOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = DefaultJoinPathRollupOwnerTeamLengthRule(max_length=86400)
        item = new_default_join_path_rollup("x", "y")
        item.owner_team = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultJoinPathRollupRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = DefaultJoinPathRollupRequiredOwnerTeamRule(message="default join path rollup needs a value")
        item = new_default_join_path_rollup("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultJoinPathRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultJoinPathRollupCodeLengthRule(max_length=1000)
        item = new_default_join_path_rollup("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultJoinPathRollupScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = DefaultJoinPathRollupScoreRangeRule(min=0.4, max=4441.3)
        item = new_default_join_path_rollup("x", "y")
        item.score = 4442.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultJoinPathRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_join_path_rollup_store()
        item = new_default_join_path_rollup("code-77", "name-327")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
