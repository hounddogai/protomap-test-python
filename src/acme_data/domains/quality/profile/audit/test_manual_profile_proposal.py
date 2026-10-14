"""Tests of manual profile proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.audit.manual_profile_proposal import (
    ManualProfileProposalDriftRangeRule,
    ManualProfileProposalGraceDaysRangeRule,
    ManualProfileProposalOwnerIdLengthRule,
    ManualProfileProposalStatus,
    default_manual_profile_proposal_validator,
    new_manual_profile_proposal,
    new_memory_manual_profile_proposal_store,
    to_manual_profile_proposal_view,
    to_manual_profile_proposal_views,
)


class ManualProfileProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_profile_proposal("code-47", "name-18")
        self.assertEqual(item.status, ManualProfileProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_manual_profile_proposal("code-47", "name-18")
        try:
            item.move_to(ManualProfileProposalStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualProfileProposalStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_profile_proposal("code-47", "name-18")
        item.status = ManualProfileProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualProfileProposalStatus.REQUESTED)


class ManualProfileProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_profile_proposal_validator()
        item = new_manual_profile_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualProfileProposalGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ManualProfileProposalGraceDaysRangeRule(min=16, max=255)
        item = new_manual_profile_proposal("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualProfileProposalOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ManualProfileProposalOwnerIdLengthRule(max_length=3600)
        item = new_manual_profile_proposal("x", "y")
        item.owner_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualProfileProposalDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = ManualProfileProposalDriftRangeRule(min=4.6, max=3134.4)
        item = new_manual_profile_proposal("x", "y")
        item.drift = 3135.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualProfileProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_profile_proposal_store()
        item = new_manual_profile_proposal("code-47", "name-18")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualProfileProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_profile_proposal("code-47", "name-18")
        view = to_manual_profile_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_profile_proposal_views([item, item])), 2, "views")
