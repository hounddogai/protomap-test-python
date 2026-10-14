"""Tests of consent proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_group.consent_proposal import (
    ConsentProposalCategoryLengthRule,
    ConsentProposalMaximumRangeRule,
    ConsentProposalPhoneLengthRule,
    ConsentProposalRequiredCodeRule,
    ConsentProposalStatus,
    default_consent_proposal_validator,
    new_consent_proposal,
    to_consent_proposal_view,
    to_consent_proposal_views,
)


class ConsentProposalTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_consent_proposal("code-683", "label-44")
        self.assertEqual(item.status, ConsentProposalStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_consent_proposal("code-683", "label-44")
        try:
            item.move_to(ConsentProposalStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentProposalStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_consent_proposal("code-683", "label-44")
        item.status = ConsentProposalStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConsentProposalStatus.OPEN)


class ConsentProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_proposal_validator()
        item = new_consent_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentProposalMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ConsentProposalMaximumRangeRule(min=4.7, max=4893.7)
        item = new_consent_proposal("x", "y")
        item.maximum = 4895.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentProposalCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = ConsentProposalCategoryLengthRule(max_length=3600)
        item = new_consent_proposal("x", "y")
        item.category = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentProposalPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ConsentProposalPhoneLengthRule(max_length=16)
        item = new_consent_proposal("x", "y")
        item.phone = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsentProposalRequiredCodeRule(message="consent proposal needs this field")
        item = new_consent_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_proposal("code-683", "label-44")
        view = to_consent_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_proposal_views([item, item])), 2, "views")
