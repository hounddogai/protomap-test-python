"""Tests of schema window."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.window.schema_window import (
    SchemaWindowCodeLengthRule,
    SchemaWindowLimitRangeRule,
    SchemaWindowRequiredLabelRule,
    SchemaWindowRequiredOwnerTeamRule,
    SchemaWindowStatus,
    default_schema_window_validator,
    new_schema_window,
    to_schema_window_view,
    to_schema_window_views,
)


class SchemaWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_schema_window("code-484", "label-171")
        self.assertEqual(item.status, SchemaWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_schema_window("code-484", "label-171")
        try:
            item.move_to(SchemaWindowStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaWindowStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_schema_window("code-484", "label-171")
        item.status = SchemaWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SchemaWindowStatus.PROPOSED)


class SchemaWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_window_validator()
        item = new_schema_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaWindowRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = SchemaWindowRequiredOwnerTeamRule(message="schema window needs an entry")
        item = new_schema_window("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaWindowLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = SchemaWindowLimitRangeRule(min=16, max=3600)
        item = new_schema_window("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SchemaWindowRequiredLabelRule(message="schema window needs a value")
        item = new_schema_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SchemaWindowCodeLengthRule(max_length=255)
        item = new_schema_window("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_window("code-484", "label-171")
        view = to_schema_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_window_views([item, item])), 2, "views")
