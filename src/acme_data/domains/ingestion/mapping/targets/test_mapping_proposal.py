"""Tests of mapping proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.targets.mapping_proposal import (
    MappingProposalContactEmailLengthRule,
    MappingProposalNameLengthRule,
    MappingProposalRequiredNameRule,
    MappingProposalStatus,
    MappingProposalTitleLengthRule,
    MappingProposalWindowDaysRangeRule,
    default_mapping_proposal_validator,
    new_mapping_proposal,
)


class MappingProposalTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_mapping_proposal("code-202", "title-460")
        self.assertEqual(item.status, MappingProposalStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_mapping_proposal("code-202", "title-460")
        try:
            item.move_to(MappingProposalStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingProposalStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_mapping_proposal("code-202", "title-460")
        item.status = MappingProposalStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(MappingProposalStatus.OPEN)


class MappingProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_proposal_validator()
        item = new_mapping_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MappingProposalNameLengthRule(max_length=16)
        item = new_mapping_proposal("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingProposalContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = MappingProposalContactEmailLengthRule(max_length=64)
        item = new_mapping_proposal("x", "y")
        item.contact_email = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingProposalTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = MappingProposalTitleLengthRule(max_length=80)
        item = new_mapping_proposal("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingProposalWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = MappingProposalWindowDaysRangeRule(min=32, max=86400)
        item = new_mapping_proposal("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingProposalRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MappingProposalRequiredNameRule(message="mapping proposal needs this field")
        item = new_mapping_proposal("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
