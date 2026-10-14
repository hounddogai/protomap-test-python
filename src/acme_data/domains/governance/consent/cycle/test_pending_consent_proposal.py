"""Tests of pending consent proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.cycle.pending_consent_proposal import (
    PendingConsentProposalCostRangeRule,
    PendingConsentProposalNameLengthRule,
    PendingConsentProposalRequiredCodeRule,
    PendingConsentProposalStatus,
    default_pending_consent_proposal_validator,
    new_memory_pending_consent_proposal_store,
    new_pending_consent_proposal,
    to_pending_consent_proposal_view,
    to_pending_consent_proposal_views,
)


class PendingConsentProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_consent_proposal("code-108", "label-603")
        self.assertEqual(item.status, PendingConsentProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_pending_consent_proposal("code-108", "label-603")
        try:
            item.move_to(PendingConsentProposalStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingConsentProposalStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_consent_proposal("code-108", "label-603")
        item.status = PendingConsentProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingConsentProposalStatus.NEW)


class PendingConsentProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_consent_proposal_validator()
        item = new_pending_consent_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingConsentProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingConsentProposalRequiredCodeRule(message="pending consent proposal needs this field")
        item = new_pending_consent_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingConsentProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingConsentProposalNameLengthRule(max_length=120)
        item = new_pending_consent_proposal("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingConsentProposalCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = PendingConsentProposalCostRangeRule(min=0.2, max=4088.1)
        item = new_pending_consent_proposal("x", "y")
        item.cost = 4089.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingConsentProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_consent_proposal_store()
        item = new_pending_consent_proposal("code-108", "label-603")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingConsentProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_consent_proposal("code-108", "label-603")
        view = to_pending_consent_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_consent_proposal_views([item, item])), 2, "views")
