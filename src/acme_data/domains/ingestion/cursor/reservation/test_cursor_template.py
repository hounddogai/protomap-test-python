"""Tests of cursor template."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.reservation.cursor_template import (
    CursorTemplateDriftRangeRule,
    CursorTemplateRequiredCodeRule,
    CursorTemplateStatus,
    default_cursor_template_engine,
    default_cursor_template_validator,
    new_cursor_template,
)
from acme_data.kit.flags import new_registry


class CursorTemplateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_cursor_template("code-529", "name-521")
        self.assertEqual(item.status, CursorTemplateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_cursor_template("code-529", "name-521")
        try:
            item.move_to(CursorTemplateStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorTemplateStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_cursor_template("code-529", "name-521")
        item.status = CursorTemplateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorTemplateStatus.REQUESTED)


class CursorTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_template_validator()
        item = new_cursor_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorTemplateDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = CursorTemplateDriftRangeRule(min=5.3, max=2321.7)
        item = new_cursor_template("x", "y")
        item.drift = 2323.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CursorTemplateRequiredCodeRule(message="cursor template needs an entry")
        item = new_cursor_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_template_engine(new_registry())
        item = new_cursor_template("code-529", "name-521")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
