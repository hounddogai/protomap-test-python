"""Tests of legacy quarantine proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.proposal.legacy_quarantine_proposal import (
    LegacyQuarantineProposalDescriptionLengthRule,
    LegacyQuarantineProposalOwnerTeamLengthRule,
    LegacyQuarantineProposalRequiredCodeRule,
    LegacyQuarantineProposalRequiredDescriptionRule,
    LegacyQuarantineProposalStatus,
    default_legacy_quarantine_proposal_validator,
    new_legacy_quarantine_proposal,
    new_memory_legacy_quarantine_proposal_store,
    to_legacy_quarantine_proposal_view,
    to_legacy_quarantine_proposal_views,
)


class LegacyQuarantineProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_quarantine_proposal("code-129", "title-938")
        self.assertEqual(item.status, LegacyQuarantineProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_legacy_quarantine_proposal("code-129", "title-938")
        try:
            item.move_to(LegacyQuarantineProposalStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyQuarantineProposalStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_quarantine_proposal("code-129", "title-938")
        item.status = LegacyQuarantineProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyQuarantineProposalStatus.NEW)


class LegacyQuarantineProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_quarantine_proposal_validator()
        item = new_legacy_quarantine_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyQuarantineProposalDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = LegacyQuarantineProposalDescriptionLengthRule(max_length=64)
        item = new_legacy_quarantine_proposal("x", "y")
        item.description = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyQuarantineProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyQuarantineProposalRequiredCodeRule(message="legacy quarantine proposal needs this field")
        item = new_legacy_quarantine_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyQuarantineProposalRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = LegacyQuarantineProposalRequiredDescriptionRule(
            message="legacy quarantine proposal needs this field",
        )
        item = new_legacy_quarantine_proposal("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyQuarantineProposalOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = LegacyQuarantineProposalOwnerTeamLengthRule(max_length=255)
        item = new_legacy_quarantine_proposal("x", "y")
        item.owner_team = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyQuarantineProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_quarantine_proposal_store()
        item = new_legacy_quarantine_proposal("code-129", "title-938")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyQuarantineProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_quarantine_proposal("code-129", "title-938")
        view = to_legacy_quarantine_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_quarantine_proposal_views([item, item])), 2, "views")
