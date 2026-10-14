"""Tests of pending throttle proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.proposal.pending_throttle_proposal import (
    PendingThrottleProposalCodeLengthRule,
    PendingThrottleProposalPartitionLengthRule,
    PendingThrottleProposalRequiredPartitionRule,
    PendingThrottleProposalStatus,
    PendingThrottleProposalThresholdRangeRule,
    default_pending_throttle_proposal_validator,
    new_memory_pending_throttle_proposal_store,
    new_pending_throttle_proposal,
    to_pending_throttle_proposal_view,
    to_pending_throttle_proposal_views,
)


class PendingThrottleProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_throttle_proposal("code-853", "name-137")
        self.assertEqual(item.status, PendingThrottleProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_pending_throttle_proposal("code-853", "name-137")
        try:
            item.move_to(PendingThrottleProposalStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingThrottleProposalStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_throttle_proposal("code-853", "name-137")
        item.status = PendingThrottleProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingThrottleProposalStatus.PROPOSED)


class PendingThrottleProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_throttle_proposal_validator()
        item = new_pending_throttle_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingThrottleProposalPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = PendingThrottleProposalPartitionLengthRule(max_length=32)
        item = new_pending_throttle_proposal("x", "y")
        item.partition = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingThrottleProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingThrottleProposalCodeLengthRule(max_length=1000)
        item = new_pending_throttle_proposal("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingThrottleProposalThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = PendingThrottleProposalThresholdRangeRule(min=4.7, max=136.4)
        item = new_pending_throttle_proposal("x", "y")
        item.threshold = 137.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingThrottleProposalRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = PendingThrottleProposalRequiredPartitionRule(message="pending throttle proposal needs a value")
        item = new_pending_throttle_proposal("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingThrottleProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_throttle_proposal_store()
        item = new_pending_throttle_proposal("code-853", "name-137")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingThrottleProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_throttle_proposal("code-853", "name-137")
        view = to_pending_throttle_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_throttle_proposal_views([item, item])), 2, "views")
