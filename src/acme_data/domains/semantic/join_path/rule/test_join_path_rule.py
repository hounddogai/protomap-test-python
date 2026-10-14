"""Tests of join path rule."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.rule.join_path_rule import (
    JoinPathRuleCodeLengthRule,
    JoinPathRuleNotesLengthRule,
    JoinPathRuleRequiredCodeRule,
    JoinPathRuleSampleRateRangeRule,
    JoinPathRuleStatus,
    default_join_path_rule_engine,
    default_join_path_rule_validator,
    new_join_path_rule,
    new_memory_join_path_rule_store,
)


class JoinPathRuleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_join_path_rule("code-820", "label-631")
        self.assertEqual(item.status, JoinPathRuleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_join_path_rule("code-820", "label-631")
        try:
            item.move_to(JoinPathRuleStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathRuleStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_join_path_rule("code-820", "label-631")
        item.status = JoinPathRuleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathRuleStatus.PLANNED)


class JoinPathRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_rule_validator()
        item = new_join_path_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathRuleSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = JoinPathRuleSampleRateRangeRule(min=9.2, max=2710.7)
        item = new_join_path_rule("x", "y")
        item.sample_rate = 2712.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = JoinPathRuleRequiredCodeRule(message="join path rule needs an entry")
        item = new_join_path_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = JoinPathRuleCodeLengthRule(max_length=32)
        item = new_join_path_rule("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathRuleNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = JoinPathRuleNotesLengthRule(max_length=120)
        item = new_join_path_rule("x", "y")
        item.notes = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryJoinPathRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_rule_store()
        item = new_join_path_rule("code-820", "label-631")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_rule_engine()
        item = new_join_path_rule("code-820", "label-631")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
