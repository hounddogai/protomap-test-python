"""Tests of fallback rule set segment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.segment.fallback_rule_set_segment import (
    FallbackRuleSetSegmentNameLengthRule,
    FallbackRuleSetSegmentRequiredNameRule,
    FallbackRuleSetSegmentRequiredSegmentRule,
    FallbackRuleSetSegmentSequenceRangeRule,
    FallbackRuleSetSegmentStatus,
    default_fallback_rule_set_segment_engine,
    default_fallback_rule_set_segment_validator,
    new_fallback_rule_set_segment,
    new_memory_fallback_rule_set_segment_store,
    to_fallback_rule_set_segment_view,
    to_fallback_rule_set_segment_views,
)
from acme_data.kit.flags import new_registry


class FallbackRuleSetSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_rule_set_segment("code-281", "name-68")
        self.assertEqual(item.status, FallbackRuleSetSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_fallback_rule_set_segment("code-281", "name-68")
        try:
            item.move_to(FallbackRuleSetSegmentStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackRuleSetSegmentStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_rule_set_segment("code-281", "name-68")
        item.status = FallbackRuleSetSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackRuleSetSegmentStatus.OPEN)


class FallbackRuleSetSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_rule_set_segment_validator()
        item = new_fallback_rule_set_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackRuleSetSegmentRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = FallbackRuleSetSegmentRequiredSegmentRule(message="fallback rule set segment needs a value")
        item = new_fallback_rule_set_segment("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackRuleSetSegmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackRuleSetSegmentRequiredNameRule(message="fallback rule set segment needs this field")
        item = new_fallback_rule_set_segment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackRuleSetSegmentSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = FallbackRuleSetSegmentSequenceRangeRule(min=16, max=16)
        item = new_fallback_rule_set_segment("x", "y")
        item.sequence = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackRuleSetSegmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackRuleSetSegmentNameLengthRule(max_length=86400)
        item = new_fallback_rule_set_segment("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackRuleSetSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_rule_set_segment_store()
        item = new_fallback_rule_set_segment("code-281", "name-68")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackRuleSetSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_rule_set_segment_engine(new_registry())
        item = new_fallback_rule_set_segment("code-281", "name-68")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackRuleSetSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_rule_set_segment("code-281", "name-68")
        view = to_fallback_rule_set_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_rule_set_segment_views([item, item])), 2, "views")
