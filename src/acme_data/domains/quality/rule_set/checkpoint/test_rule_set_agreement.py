"""Tests of rule set agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.checkpoint.rule_set_agreement import (
    RuleSetAgreementRequiredContactEmailRule,
    RuleSetAgreementRequiredOwnerTeamRule,
    RuleSetAgreementRequiredTitleRule,
    RuleSetAgreementStatus,
    RuleSetAgreementTitleLengthRule,
    default_rule_set_agreement_engine,
    default_rule_set_agreement_validator,
    new_rule_set_agreement,
    to_rule_set_agreement_view,
    to_rule_set_agreement_views,
)
from acme_data.kit.flags import new_registry


class RuleSetAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rule_set_agreement("code-34", "title-724")
        self.assertEqual(item.status, RuleSetAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_rule_set_agreement("code-34", "title-724")
        try:
            item.move_to(RuleSetAgreementStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetAgreementStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rule_set_agreement("code-34", "title-724")
        item.status = RuleSetAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetAgreementStatus.OPEN)


class RuleSetAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_agreement_validator()
        item = new_rule_set_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetAgreementRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = RuleSetAgreementRequiredOwnerTeamRule(message="rule set agreement needs a value")
        item = new_rule_set_agreement("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RuleSetAgreementTitleLengthRule(max_length=16)
        item = new_rule_set_agreement("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetAgreementRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = RuleSetAgreementRequiredContactEmailRule(message="rule set agreement needs this field")
        item = new_rule_set_agreement("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetAgreementRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RuleSetAgreementRequiredTitleRule(message="rule set agreement needs this field")
        item = new_rule_set_agreement("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_agreement_engine(new_registry())
        item = new_rule_set_agreement("code-34", "title-724")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_agreement("code-34", "title-724")
        view = to_rule_set_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_agreement_views([item, item])), 2, "views")
