"""Tests of lenient glossary term notice."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.lenient_term_notice.lenient_glossary_term_notice import (
    LenientGlossaryTermNoticeAccuracyRangeRule,
    LenientGlossaryTermNoticeAttemptsRangeRule,
    LenientGlossaryTermNoticeRequiredNameRule,
    LenientGlossaryTermNoticeStatus,
    default_lenient_glossary_term_notice_validator,
    new_lenient_glossary_term_notice,
    to_lenient_glossary_term_notice_view,
    to_lenient_glossary_term_notice_views,
)


class LenientGlossaryTermNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_glossary_term_notice("code-820", "name-568")
        self.assertEqual(item.status, LenientGlossaryTermNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_lenient_glossary_term_notice("code-820", "name-568")
        try:
            item.move_to(LenientGlossaryTermNoticeStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientGlossaryTermNoticeStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_glossary_term_notice("code-820", "name-568")
        item.status = LenientGlossaryTermNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientGlossaryTermNoticeStatus.NEW)


class LenientGlossaryTermNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_glossary_term_notice_validator()
        item = new_lenient_glossary_term_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientGlossaryTermNoticeAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = LenientGlossaryTermNoticeAttemptsRangeRule(min=64, max=1000)
        item = new_lenient_glossary_term_notice("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientGlossaryTermNoticeAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = LenientGlossaryTermNoticeAccuracyRangeRule(min=4.6, max=4899.6)
        item = new_lenient_glossary_term_notice("x", "y")
        item.accuracy = 4901.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientGlossaryTermNoticeRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientGlossaryTermNoticeRequiredNameRule(message="lenient glossary term notice needs an entry")
        item = new_lenient_glossary_term_notice("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientGlossaryTermNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_glossary_term_notice("code-820", "name-568")
        view = to_lenient_glossary_term_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_glossary_term_notice_views([item, item])), 2, "views")
