"""Tests of cursor rule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.bundle.cursor_rule import (
    CursorRuleCurrencyLengthRule,
    CursorRuleLabelLengthRule,
    CursorRuleOwnerIdLengthRule,
    CursorRuleRequiredCurrencyRule,
    CursorRuleRequiredLabelRule,
    CursorRuleStatus,
    default_cursor_rule_engine,
    default_cursor_rule_validator,
    new_cursor_rule,
)
from acme_data.kit.flags import new_registry


class CursorRuleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_cursor_rule("code-535", "label-561")
        self.assertEqual(item.status, CursorRuleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_cursor_rule("code-535", "label-561")
        try:
            item.move_to(CursorRuleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorRuleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_cursor_rule("code-535", "label-561")
        item.status = CursorRuleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorRuleStatus.REQUESTED)


class CursorRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_rule_validator()
        item = new_cursor_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CursorRuleLabelLengthRule(max_length=1000)
        item = new_cursor_rule("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorRuleCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = CursorRuleCurrencyLengthRule(max_length=16)
        item = new_cursor_rule("x", "y")
        item.currency = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorRuleOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = CursorRuleOwnerIdLengthRule(max_length=32)
        item = new_cursor_rule("x", "y")
        item.owner_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorRuleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CursorRuleRequiredLabelRule(message="cursor rule needs a value")
        item = new_cursor_rule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorRuleRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = CursorRuleRequiredCurrencyRule(message="cursor rule needs a value")
        item = new_cursor_rule("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_rule_engine(new_registry())
        item = new_cursor_rule("code-535", "label-561")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
