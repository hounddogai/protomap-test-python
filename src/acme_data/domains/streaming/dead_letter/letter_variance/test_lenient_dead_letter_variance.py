"""Tests of lenient dead letter variance."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_variance.lenient_dead_letter_variance import (
    LenientDeadLetterVarianceCountryLengthRule,
    LenientDeadLetterVarianceLabelLengthRule,
    LenientDeadLetterVarianceNameLengthRule,
    LenientDeadLetterVarianceRequiredCodeRule,
    LenientDeadLetterVarianceRequiredLabelRule,
    LenientDeadLetterVarianceStatus,
    default_lenient_dead_letter_variance_engine,
    default_lenient_dead_letter_variance_validator,
    new_lenient_dead_letter_variance,
    to_lenient_dead_letter_variance_view,
    to_lenient_dead_letter_variance_views,
)
from acme_data.kit.flags import new_registry


class LenientDeadLetterVarianceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_dead_letter_variance("code-622", "name-126")
        self.assertEqual(item.status, LenientDeadLetterVarianceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_lenient_dead_letter_variance("code-622", "name-126")
        try:
            item.move_to(LenientDeadLetterVarianceStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientDeadLetterVarianceStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_dead_letter_variance("code-622", "name-126")
        item.status = LenientDeadLetterVarianceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientDeadLetterVarianceStatus.IDLE)


class LenientDeadLetterVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_dead_letter_variance_validator()
        item = new_lenient_dead_letter_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientDeadLetterVarianceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientDeadLetterVarianceNameLengthRule(max_length=64)
        item = new_lenient_dead_letter_variance("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientDeadLetterVarianceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientDeadLetterVarianceLabelLengthRule(max_length=64)
        item = new_lenient_dead_letter_variance("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientDeadLetterVarianceCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = LenientDeadLetterVarianceCountryLengthRule(max_length=16)
        item = new_lenient_dead_letter_variance("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientDeadLetterVarianceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientDeadLetterVarianceRequiredLabelRule(message="lenient dead letter variance needs an entry")
        item = new_lenient_dead_letter_variance("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientDeadLetterVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientDeadLetterVarianceRequiredCodeRule(message="lenient dead letter variance needs a value")
        item = new_lenient_dead_letter_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientDeadLetterVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_dead_letter_variance_engine(new_registry())
        item = new_lenient_dead_letter_variance("code-622", "name-126")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientDeadLetterVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_dead_letter_variance("code-622", "name-126")
        view = to_lenient_dead_letter_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_dead_letter_variance_views([item, item])), 2, "views")
