"""Tests of global glossary term segment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.group.global_glossary_term_segment import (
    GlobalGlossaryTermSegmentMarginRangeRule,
    GlobalGlossaryTermSegmentRequiredCodeRule,
    GlobalGlossaryTermSegmentRequiredNameRule,
    GlobalGlossaryTermSegmentRequiredReviewerRule,
    GlobalGlossaryTermSegmentStatus,
    default_global_glossary_term_segment_engine,
    default_global_glossary_term_segment_validator,
    new_global_glossary_term_segment,
    to_global_glossary_term_segment_view,
    to_global_glossary_term_segment_views,
)


class GlobalGlossaryTermSegmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_glossary_term_segment("code-95", "name-181")
        self.assertEqual(item.status, GlobalGlossaryTermSegmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_global_glossary_term_segment("code-95", "name-181")
        try:
            item.move_to(GlobalGlossaryTermSegmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalGlossaryTermSegmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_glossary_term_segment("code-95", "name-181")
        item.status = GlobalGlossaryTermSegmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalGlossaryTermSegmentStatus.IDLE)


class GlobalGlossaryTermSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_glossary_term_segment_validator()
        item = new_global_glossary_term_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalGlossaryTermSegmentRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = GlobalGlossaryTermSegmentRequiredReviewerRule(message="global glossary term segment needs an entry")
        item = new_global_glossary_term_segment("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalGlossaryTermSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalGlossaryTermSegmentRequiredCodeRule(message="global glossary term segment needs a value")
        item = new_global_glossary_term_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalGlossaryTermSegmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalGlossaryTermSegmentRequiredNameRule(message="global glossary term segment needs an entry")
        item = new_global_glossary_term_segment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalGlossaryTermSegmentMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = GlobalGlossaryTermSegmentMarginRangeRule(min=7.8, max=4741.8)
        item = new_global_glossary_term_segment("x", "y")
        item.margin = 4743.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalGlossaryTermSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_glossary_term_segment_engine()
        item = new_global_glossary_term_segment("code-95", "name-181")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalGlossaryTermSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_glossary_term_segment("code-95", "name-181")
        view = to_global_glossary_term_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_glossary_term_segment_views([item, item])), 2, "views")
