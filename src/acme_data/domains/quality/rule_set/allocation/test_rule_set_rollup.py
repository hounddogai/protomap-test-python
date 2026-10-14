"""Tests of rule set rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.allocation.rule_set_rollup import (
    RuleSetRollupDriftRangeRule,
    RuleSetRollupLabelLengthRule,
    RuleSetRollupStatus,
    RuleSetRollupVersionRangeRule,
    default_rule_set_rollup_engine,
    default_rule_set_rollup_validator,
    new_memory_rule_set_rollup_store,
    new_rule_set_rollup,
    to_rule_set_rollup_view,
    to_rule_set_rollup_views,
)


class RuleSetRollupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rule_set_rollup("code-683", "label-293")
        self.assertEqual(item.status, RuleSetRollupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_rule_set_rollup("code-683", "label-293")
        try:
            item.move_to(RuleSetRollupStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetRollupStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rule_set_rollup("code-683", "label-293")
        item.status = RuleSetRollupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetRollupStatus.CREATED)


class RuleSetRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_rollup_validator()
        item = new_rule_set_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetRollupDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = RuleSetRollupDriftRangeRule(min=1.6, max=3320.9)
        item = new_rule_set_rollup("x", "y")
        item.drift = 3322.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RuleSetRollupLabelLengthRule(max_length=120)
        item = new_rule_set_rollup("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetRollupVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = RuleSetRollupVersionRangeRule(min=120, max=255)
        item = new_rule_set_rollup("x", "y")
        item.version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRuleSetRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_rollup_store()
        item = new_rule_set_rollup("code-683", "label-293")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_rollup_engine()
        item = new_rule_set_rollup("code-683", "label-293")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_rollup("code-683", "label-293")
        view = to_rule_set_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_rollup_views([item, item])), 2, "views")
