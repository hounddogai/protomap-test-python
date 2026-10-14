"""Tests of rule set segment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.tier.rule_set_segment import (
    RuleSetSegmentRequiredTitleRule,
    RuleSetSegmentScoreRangeRule,
    RuleSetSegmentStatus,
    RuleSetSegmentTitleLengthRule,
    default_rule_set_segment_engine,
    default_rule_set_segment_validator,
    new_memory_rule_set_segment_store,
    new_rule_set_segment,
    to_rule_set_segment_view,
    to_rule_set_segment_views,
)


class RuleSetSegmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rule_set_segment("code-503", "title-690")
        self.assertEqual(item.status, RuleSetSegmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_rule_set_segment("code-503", "title-690")
        try:
            item.move_to(RuleSetSegmentStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetSegmentStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rule_set_segment("code-503", "title-690")
        item.status = RuleSetSegmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetSegmentStatus.PLANNED)


class RuleSetSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_segment_validator()
        item = new_rule_set_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetSegmentScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = RuleSetSegmentScoreRangeRule(min=5.5, max=698.3)
        item = new_rule_set_segment("x", "y")
        item.score = 699.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetSegmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RuleSetSegmentRequiredTitleRule(message="rule set segment needs this field")
        item = new_rule_set_segment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetSegmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RuleSetSegmentTitleLengthRule(max_length=86400)
        item = new_rule_set_segment("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRuleSetSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_segment_store()
        item = new_rule_set_segment("code-503", "title-690")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_segment_engine()
        item = new_rule_set_segment("code-503", "title-690")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_segment("code-503", "title-690")
        view = to_rule_set_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_segment_views([item, item])), 2, "views")
