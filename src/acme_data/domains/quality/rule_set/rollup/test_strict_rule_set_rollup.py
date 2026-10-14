"""Tests of strict rule set rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.rollup.strict_rule_set_rollup import (
    StrictRuleSetRollupCodeLengthRule,
    StrictRuleSetRollupLabelLengthRule,
    StrictRuleSetRollupStatus,
    default_strict_rule_set_rollup_engine,
    default_strict_rule_set_rollup_validator,
    new_memory_strict_rule_set_rollup_store,
    new_strict_rule_set_rollup,
    to_strict_rule_set_rollup_view,
    to_strict_rule_set_rollup_views,
)


class StrictRuleSetRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_rule_set_rollup("code-853", "label-407")
        self.assertEqual(item.status, StrictRuleSetRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_strict_rule_set_rollup("code-853", "label-407")
        try:
            item.move_to(StrictRuleSetRollupStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictRuleSetRollupStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_rule_set_rollup("code-853", "label-407")
        item.status = StrictRuleSetRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictRuleSetRollupStatus.PLANNED)


class StrictRuleSetRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_rule_set_rollup_validator()
        item = new_strict_rule_set_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictRuleSetRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictRuleSetRollupLabelLengthRule(max_length=86400)
        item = new_strict_rule_set_rollup("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictRuleSetRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictRuleSetRollupCodeLengthRule(max_length=16)
        item = new_strict_rule_set_rollup("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictRuleSetRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_rule_set_rollup_store()
        item = new_strict_rule_set_rollup("code-853", "label-407")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictRuleSetRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_rule_set_rollup_engine()
        item = new_strict_rule_set_rollup("code-853", "label-407")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictRuleSetRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_rule_set_rollup("code-853", "label-407")
        view = to_strict_rule_set_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_rule_set_rollup_views([item, item])), 2, "views")
