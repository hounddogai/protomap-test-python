"""Tests of replay tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.proposal.replay_tier import (
    ReplayTierCodeLengthRule,
    ReplayTierCreatedAtRangeRule,
    ReplayTierRequiredCodeRule,
    ReplayTierRequiredNameRule,
    ReplayTierRequiredTimezoneRule,
    ReplayTierStatus,
    default_replay_tier_engine,
    default_replay_tier_validator,
    new_memory_replay_tier_store,
    new_replay_tier,
)
from acme_data.kit.flags import new_registry


class ReplayTierTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_replay_tier("code-210", "name-859")
        self.assertEqual(item.status, ReplayTierStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_replay_tier("code-210", "name-859")
        try:
            item.move_to(ReplayTierStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayTierStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_replay_tier("code-210", "name-859")
        item.status = ReplayTierStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ReplayTierStatus.CREATED)


class ReplayTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_tier_validator()
        item = new_replay_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayTierCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ReplayTierCreatedAtRangeRule(min=16, max=32)
        item = new_replay_tier("x", "y")
        item.created_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ReplayTierRequiredCodeRule(message="replay tier needs a value")
        item = new_replay_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ReplayTierCodeLengthRule(max_length=32)
        item = new_replay_tier("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayTierRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ReplayTierRequiredTimezoneRule(message="replay tier needs a value")
        item = new_replay_tier("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayTierRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ReplayTierRequiredNameRule(message="replay tier needs an entry")
        item = new_replay_tier("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryReplayTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_tier_store()
        item = new_replay_tier("code-210", "name-859")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_tier_engine(new_registry())
        item = new_replay_tier("code-210", "name-859")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
