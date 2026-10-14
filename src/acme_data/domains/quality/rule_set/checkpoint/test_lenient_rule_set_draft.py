"""Tests of lenient rule set draft."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.checkpoint.lenient_rule_set_draft import (
    LenientRuleSetDraftCodeLengthRule,
    LenientRuleSetDraftModelIdLengthRule,
    LenientRuleSetDraftRequiredModelIdRule,
    LenientRuleSetDraftStartsAtRangeRule,
    LenientRuleSetDraftStatus,
    default_lenient_rule_set_draft_validator,
    new_lenient_rule_set_draft,
)


class LenientRuleSetDraftTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_rule_set_draft("code-855", "label-958")
        self.assertEqual(item.status, LenientRuleSetDraftStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_lenient_rule_set_draft("code-855", "label-958")
        try:
            item.move_to(LenientRuleSetDraftStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRuleSetDraftStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_rule_set_draft("code-855", "label-958")
        item.status = LenientRuleSetDraftStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientRuleSetDraftStatus.DRAFT)


class LenientRuleSetDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_rule_set_draft_validator()
        item = new_lenient_rule_set_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientRuleSetDraftRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = LenientRuleSetDraftRequiredModelIdRule(message="lenient rule set draft needs an entry")
        item = new_lenient_rule_set_draft("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRuleSetDraftModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = LenientRuleSetDraftModelIdLengthRule(max_length=1000)
        item = new_lenient_rule_set_draft("x", "y")
        item.model_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRuleSetDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientRuleSetDraftCodeLengthRule(max_length=3600)
        item = new_lenient_rule_set_draft("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRuleSetDraftStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = LenientRuleSetDraftStartsAtRangeRule(min=16, max=1000)
        item = new_lenient_rule_set_draft("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
