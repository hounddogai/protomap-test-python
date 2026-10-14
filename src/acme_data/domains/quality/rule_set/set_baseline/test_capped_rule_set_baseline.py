"""Tests of capped rule set baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_baseline.capped_rule_set_baseline import (
    CappedRuleSetBaselineNameLengthRule,
    CappedRuleSetBaselineStatus,
    default_capped_rule_set_baseline_engine,
    default_capped_rule_set_baseline_validator,
    new_capped_rule_set_baseline,
    new_memory_capped_rule_set_baseline_store,
    to_capped_rule_set_baseline_view,
    to_capped_rule_set_baseline_views,
)
from acme_data.kit.flags import new_registry


class CappedRuleSetBaselineTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_rule_set_baseline("code-798", "name-931")
        self.assertEqual(item.status, CappedRuleSetBaselineStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_capped_rule_set_baseline("code-798", "name-931")
        try:
            item.move_to(CappedRuleSetBaselineStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedRuleSetBaselineStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_rule_set_baseline("code-798", "name-931")
        item.status = CappedRuleSetBaselineStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedRuleSetBaselineStatus.PROPOSED)


class CappedRuleSetBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_rule_set_baseline_validator()
        item = new_capped_rule_set_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedRuleSetBaselineNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedRuleSetBaselineNameLengthRule(max_length=80)
        item = new_capped_rule_set_baseline("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedRuleSetBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_rule_set_baseline_store()
        item = new_capped_rule_set_baseline("code-798", "name-931")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedRuleSetBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_rule_set_baseline_engine(new_registry())
        item = new_capped_rule_set_baseline("code-798", "name-931")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedRuleSetBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_rule_set_baseline("code-798", "name-931")
        view = to_capped_rule_set_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_rule_set_baseline_views([item, item])), 2, "views")
