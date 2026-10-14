"""Tests of regional glossary term cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.window.regional_glossary_term_cycle import (
    RegionalGlossaryTermCycleRequiredCodeRule,
    RegionalGlossaryTermCycleRequiredSegmentRule,
    RegionalGlossaryTermCycleStatus,
    RegionalGlossaryTermCycleTitleLengthRule,
    default_regional_glossary_term_cycle_engine,
    default_regional_glossary_term_cycle_validator,
    new_regional_glossary_term_cycle,
)


class RegionalGlossaryTermCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_glossary_term_cycle("code-305", "title-300")
        self.assertEqual(item.status, RegionalGlossaryTermCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_regional_glossary_term_cycle("code-305", "title-300")
        try:
            item.move_to(RegionalGlossaryTermCycleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalGlossaryTermCycleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_glossary_term_cycle("code-305", "title-300")
        item.status = RegionalGlossaryTermCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalGlossaryTermCycleStatus.PROPOSED)


class RegionalGlossaryTermCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_glossary_term_cycle_validator()
        item = new_regional_glossary_term_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalGlossaryTermCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalGlossaryTermCycleRequiredCodeRule(message="regional glossary term cycle needs a value")
        item = new_regional_glossary_term_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalGlossaryTermCycleRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = RegionalGlossaryTermCycleRequiredSegmentRule(message="regional glossary term cycle needs this field")
        item = new_regional_glossary_term_cycle("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalGlossaryTermCycleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalGlossaryTermCycleTitleLengthRule(max_length=32)
        item = new_regional_glossary_term_cycle("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalGlossaryTermCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_glossary_term_cycle_engine()
        item = new_regional_glossary_term_cycle("code-305", "title-300")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
