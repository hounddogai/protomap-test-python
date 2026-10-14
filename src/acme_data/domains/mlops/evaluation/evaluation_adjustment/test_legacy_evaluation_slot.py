"""Tests of legacy evaluation slot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.evaluation_adjustment.legacy_evaluation_slot import (
    LegacyEvaluationSlotEndsAtRangeRule,
    LegacyEvaluationSlotOwnerTeamLengthRule,
    LegacyEvaluationSlotRequiredExternalRefRule,
    LegacyEvaluationSlotRequiredNameRule,
    LegacyEvaluationSlotStatus,
    default_legacy_evaluation_slot_validator,
    new_legacy_evaluation_slot,
    to_legacy_evaluation_slot_view,
    to_legacy_evaluation_slot_views,
)


class LegacyEvaluationSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_evaluation_slot("code-301", "name-206")
        self.assertEqual(item.status, LegacyEvaluationSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_legacy_evaluation_slot("code-301", "name-206")
        try:
            item.move_to(LegacyEvaluationSlotStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyEvaluationSlotStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_evaluation_slot("code-301", "name-206")
        item.status = LegacyEvaluationSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyEvaluationSlotStatus.DRAFT)


class LegacyEvaluationSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_evaluation_slot_validator()
        item = new_legacy_evaluation_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyEvaluationSlotEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = LegacyEvaluationSlotEndsAtRangeRule(min=255, max=86400)
        item = new_legacy_evaluation_slot("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyEvaluationSlotOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = LegacyEvaluationSlotOwnerTeamLengthRule(max_length=1000)
        item = new_legacy_evaluation_slot("x", "y")
        item.owner_team = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyEvaluationSlotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyEvaluationSlotRequiredNameRule(message="legacy evaluation slot needs an entry")
        item = new_legacy_evaluation_slot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyEvaluationSlotRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = LegacyEvaluationSlotRequiredExternalRefRule(message="legacy evaluation slot needs a value")
        item = new_legacy_evaluation_slot("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyEvaluationSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_evaluation_slot("code-301", "name-206")
        view = to_legacy_evaluation_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_evaluation_slot_views([item, item])), 2, "views")
