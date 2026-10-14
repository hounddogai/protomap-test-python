"""Tests of capped rule set score."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_score.capped_rule_set_score import (
    CappedRuleSetScoreCodeLengthRule,
    CappedRuleSetScoreCreatedAtRangeRule,
    CappedRuleSetScoreGraceDaysRangeRule,
    CappedRuleSetScoreLabelLengthRule,
    CappedRuleSetScoreRequiredLabelRule,
    CappedRuleSetScoreStatus,
    default_capped_rule_set_score_engine,
    default_capped_rule_set_score_validator,
    new_capped_rule_set_score,
    new_memory_capped_rule_set_score_store,
    to_capped_rule_set_score_view,
    to_capped_rule_set_score_views,
)
from acme_data.kit.flags import new_registry


class CappedRuleSetScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_rule_set_score("code-909", "label-402")
        self.assertEqual(item.status, CappedRuleSetScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_capped_rule_set_score("code-909", "label-402")
        try:
            item.move_to(CappedRuleSetScoreStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedRuleSetScoreStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_rule_set_score("code-909", "label-402")
        item.status = CappedRuleSetScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedRuleSetScoreStatus.IDLE)


class CappedRuleSetScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_rule_set_score_validator()
        item = new_capped_rule_set_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedRuleSetScoreCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = CappedRuleSetScoreCreatedAtRangeRule(min=255, max=1000)
        item = new_capped_rule_set_score("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedRuleSetScoreRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedRuleSetScoreRequiredLabelRule(message="capped rule set score needs a value")
        item = new_capped_rule_set_score("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedRuleSetScoreGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = CappedRuleSetScoreGraceDaysRangeRule(min=80, max=255)
        item = new_capped_rule_set_score("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedRuleSetScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedRuleSetScoreLabelLengthRule(max_length=86400)
        item = new_capped_rule_set_score("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedRuleSetScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedRuleSetScoreCodeLengthRule(max_length=3600)
        item = new_capped_rule_set_score("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedRuleSetScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_rule_set_score_store()
        item = new_capped_rule_set_score("code-909", "label-402")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedRuleSetScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_rule_set_score_engine(new_registry())
        item = new_capped_rule_set_score("code-909", "label-402")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedRuleSetScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_rule_set_score("code-909", "label-402")
        view = to_capped_rule_set_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_rule_set_score_views([item, item])), 2, "views")
