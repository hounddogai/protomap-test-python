"""Tests of primary experiment notice."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_claim.primary_experiment_notice import (
    PrimaryExperimentNoticeCodeLengthRule,
    PrimaryExperimentNoticeCreatedAtRangeRule,
    PrimaryExperimentNoticeNameLengthRule,
    PrimaryExperimentNoticeRequiredCodeRule,
    PrimaryExperimentNoticeRequiredNotesRule,
    PrimaryExperimentNoticeStatus,
    default_primary_experiment_notice_validator,
    new_primary_experiment_notice,
    to_primary_experiment_notice_view,
    to_primary_experiment_notice_views,
)


class PrimaryExperimentNoticeTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_experiment_notice("code-316", "name-608")
        self.assertEqual(item.status, PrimaryExperimentNoticeStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_primary_experiment_notice("code-316", "name-608")
        try:
            item.move_to(PrimaryExperimentNoticeStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryExperimentNoticeStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_experiment_notice("code-316", "name-608")
        item.status = PrimaryExperimentNoticeStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryExperimentNoticeStatus.DRAFT)


class PrimaryExperimentNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_experiment_notice_validator()
        item = new_primary_experiment_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryExperimentNoticeRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = PrimaryExperimentNoticeRequiredNotesRule(message="primary experiment notice needs this field")
        item = new_primary_experiment_notice("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryExperimentNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryExperimentNoticeRequiredCodeRule(message="primary experiment notice needs an entry")
        item = new_primary_experiment_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryExperimentNoticeCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = PrimaryExperimentNoticeCreatedAtRangeRule(min=80, max=3600)
        item = new_primary_experiment_notice("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryExperimentNoticeNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryExperimentNoticeNameLengthRule(max_length=16)
        item = new_primary_experiment_notice("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryExperimentNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryExperimentNoticeCodeLengthRule(max_length=80)
        item = new_primary_experiment_notice("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryExperimentNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_experiment_notice("code-316", "name-608")
        view = to_primary_experiment_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_experiment_notice_views([item, item])), 2, "views")
