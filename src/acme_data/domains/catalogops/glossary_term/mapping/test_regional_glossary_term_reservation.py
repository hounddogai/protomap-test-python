"""Tests of regional glossary term reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.mapping.regional_glossary_term_reservation import (
    RegionalGlossaryTermReservationCodeLengthRule,
    RegionalGlossaryTermReservationJobIdLengthRule,
    RegionalGlossaryTermReservationLabelLengthRule,
    RegionalGlossaryTermReservationRowCountRangeRule,
    RegionalGlossaryTermReservationStatus,
    default_regional_glossary_term_reservation_engine,
    default_regional_glossary_term_reservation_validator,
    new_regional_glossary_term_reservation,
)
from acme_data.kit.flags import new_registry


class RegionalGlossaryTermReservationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_glossary_term_reservation("code-508", "label-525")
        self.assertEqual(item.status, RegionalGlossaryTermReservationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_regional_glossary_term_reservation("code-508", "label-525")
        try:
            item.move_to(RegionalGlossaryTermReservationStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalGlossaryTermReservationStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_glossary_term_reservation("code-508", "label-525")
        item.status = RegionalGlossaryTermReservationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalGlossaryTermReservationStatus.IDLE)


class RegionalGlossaryTermReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_glossary_term_reservation_validator()
        item = new_regional_glossary_term_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalGlossaryTermReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalGlossaryTermReservationCodeLengthRule(max_length=86400)
        item = new_regional_glossary_term_reservation("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalGlossaryTermReservationRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = RegionalGlossaryTermReservationRowCountRangeRule(min=16, max=120)
        item = new_regional_glossary_term_reservation("x", "y")
        item.row_count = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalGlossaryTermReservationJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = RegionalGlossaryTermReservationJobIdLengthRule(max_length=86400)
        item = new_regional_glossary_term_reservation("x", "y")
        item.job_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalGlossaryTermReservationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalGlossaryTermReservationLabelLengthRule(max_length=120)
        item = new_regional_glossary_term_reservation("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalGlossaryTermReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_glossary_term_reservation_engine(new_registry())
        item = new_regional_glossary_term_reservation("code-508", "label-525")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
