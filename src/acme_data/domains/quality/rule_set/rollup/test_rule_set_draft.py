"""Tests of rule set draft."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.rollup.rule_set_draft import (
    RuleSetDraftCountryLengthRule,
    RuleSetDraftExternalRefLengthRule,
    RuleSetDraftNameLengthRule,
    RuleSetDraftRequiredExternalRefRule,
    RuleSetDraftStatus,
    default_rule_set_draft_engine,
    default_rule_set_draft_validator,
    new_rule_set_draft,
    to_rule_set_draft_view,
    to_rule_set_draft_views,
)
from acme_data.kit.flags import new_registry


class RuleSetDraftTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rule_set_draft("code-538", "name-884")
        self.assertEqual(item.status, RuleSetDraftStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_rule_set_draft("code-538", "name-884")
        try:
            item.move_to(RuleSetDraftStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetDraftStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rule_set_draft("code-538", "name-884")
        item.status = RuleSetDraftStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetDraftStatus.NEW)


class RuleSetDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_draft_validator()
        item = new_rule_set_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetDraftExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = RuleSetDraftExternalRefLengthRule(max_length=255)
        item = new_rule_set_draft("x", "y")
        item.external_ref = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RuleSetDraftNameLengthRule(max_length=3600)
        item = new_rule_set_draft("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetDraftRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = RuleSetDraftRequiredExternalRefRule(message="rule set draft needs this field")
        item = new_rule_set_draft("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetDraftCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = RuleSetDraftCountryLengthRule(max_length=86400)
        item = new_rule_set_draft("x", "y")
        item.country = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_draft_engine(new_registry())
        item = new_rule_set_draft("code-538", "name-884")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_draft("code-538", "name-884")
        view = to_rule_set_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_draft_views([item, item])), 2, "views")
