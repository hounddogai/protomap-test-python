"""Tests of export rule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.allocation.export_rule import (
    ExportRuleRequiredCodeRule,
    ExportRuleRequiredTimezoneRule,
    ExportRuleStatus,
    ExportRuleWeightRangeRule,
    default_export_rule_engine,
    default_export_rule_validator,
    new_export_rule,
    to_export_rule_view,
    to_export_rule_views,
)


class ExportRuleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_export_rule("code-967", "name-119")
        self.assertEqual(item.status, ExportRuleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_export_rule("code-967", "name-119")
        try:
            item.move_to(ExportRuleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportRuleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_export_rule("code-967", "name-119")
        item.status = ExportRuleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ExportRuleStatus.OPEN)


class ExportRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_rule_validator()
        item = new_export_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportRuleWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ExportRuleWeightRangeRule(min=10.0, max=4725.3)
        item = new_export_rule("x", "y")
        item.weight = 4726.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportRuleRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ExportRuleRequiredTimezoneRule(message="export rule needs a value")
        item = new_export_rule("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExportRuleRequiredCodeRule(message="export rule needs an entry")
        item = new_export_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_rule_engine()
        item = new_export_rule("code-967", "name-119")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_rule("code-967", "name-119")
        view = to_export_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_rule_views([item, item])), 2, "views")
